"""The media worker's side of the sandbox spool (``app.domains.media.spool``), with a fake sandbox that writes
the claim, the outputs and ``result.json`` into a temporary spool. The sandbox must be assumed compromised:
every test that forges a result or plants a link, a FIFO or a directory expects ``SandboxResultInvalid`` and
nothing the sandbox wrote being used."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from app.domains.media import spool as spool_module
from app.domains.media.errors import SandboxResultInvalid, SandboxUnavailable, SpoolFull
from app.domains.media.spool import (
    HEARTBEAT_FILE,
    MAX_OUTPUT_BYTES,
    PRIVATE_DIR,
    SpoolClient,
    Workspace,
    _copy_exactly,
)
from app.media_sandbox.protocol import MAX_RESULT_FILE_BYTES, JobEnvelope, JobLayout
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES

THUMB = b"\xff\xd8\xff\xe0 a thumbnail"
PREVIEW = b"\x00\x00\x00\x18ftypmp42 a preview"
RENDERED = b"\x00\x00\x00\x18ftypisom a rendered video"
VIDEO_OUTPUTS = {"thumb.jpg": THUMB, "preview.mp4": PREVIEW}
INPUTS = {
    "VIDEO": ("original.mp4", "mov"),
    "IMAGE": ("original.png", "png_pipe"),
    "AUDIO": ("original.mp3", "mp3"),
}


@dataclass
class RecordingLog:
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def warning(self, event: str, **values: Any) -> None:
        self.events.append((event, values))

    def names(self) -> list[str]:
        return [event for event, _ in self.events]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    spool = tmp_path / "spool"
    (spool / "jobs").mkdir(parents=True)
    return spool


@pytest.fixture
def client(root: Path) -> SpoolClient:
    return SpoolClient(root, timeout_s=5.0, reserve_bytes=0, claim_timeout_s=2.0, poll_s=0.01)


@pytest.fixture
def workspace(client: SpoolClient) -> Workspace:
    return client.open_workspace()


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> RecordingLog:
    recorder = RecordingLog()
    monkeypatch.setattr(spool_module, "log", recorder)
    return recorder


def assert_refused(raised: pytest.ExceptionInfo[SandboxResultInvalid], fragment: str) -> None:
    assert raised.value.code == "SANDBOX_RESULT_INVALID"
    assert fragment in raised.value.detail


def layout_of(root: Path, workspace: Workspace) -> JobLayout:
    return JobLayout.of(root, workspace.job_id)


def mode_of(path: Path) -> int:
    return stat.S_IMODE(os.stat(path, follow_symlinks=False).st_mode)


def envelope_for(workspace: Workspace, kind: str = "VIDEO") -> JobEnvelope:
    name, demuxer = INPUTS[kind]
    steps: list[dict[str, Any]] = [
        {"op": "probe", "input": name, "demuxer": demuxer, "expected_kind": kind},
        {"op": "decode", "input": name, "demuxer": demuxer, "kind": kind, "timeout_s": 60},
    ]
    if kind != "AUDIO":
        steps.append({"op": "derivatives", "input": name, "demuxer": demuxer, "kind": kind})
    document = {"version": 1, "job_id": str(workspace.job_id), "steps": steps, "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))


def result_for(
    envelope: JobEnvelope, outputs: Mapping[str, bytes] | None = None, **changes: Any
) -> dict[str, Any]:
    """A result that follows the protocol: every step ran and the derivatives step reports ``outputs``."""
    produced = [{"name": name, "size": len(data)} for name, data in (outputs or {}).items()]
    steps: list[dict[str, Any]] = [
        {
            "op": step.op,
            "ok": True,
            "code": "OK",
            "report": {},
            "outputs": produced if step.op == "derivatives" else [],
        }
        for step in envelope.steps
    ]
    document: dict[str, Any] = {
        "version": 1,
        "job_id": str(envelope.job_id),
        "code": "OK",
        "steps": steps,
        "tool_versions": {"ffmpeg": "9.1"},
    }
    document.update(changes)
    return document


@dataclass
class FakeSandbox:
    """Writes what the real sandbox writes, where it writes it."""

    layout: JobLayout

    def claim(self) -> None:
        self.layout.claim_file.touch()

    def output(self, name: str, data: bytes) -> Path:
        path = self.layout.output(name)
        path.write_bytes(data)
        return path

    def result(self, document: dict[str, Any] | bytes) -> None:
        data = document if isinstance(document, bytes) else json.dumps(document).encode()
        temporary = self.layout.directory / ".result.json.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, self.layout.result_file)

    def rewrite(self, name: str, data: bytes) -> None:
        """Change an output in place (same inode), as a sandbox could after its result."""
        with open(self.layout.output(name), "r+b") as handle:
            handle.write(data)

    def sparse_output(self, name: str, size: int) -> None:
        with open(self.layout.output(name), "wb") as handle:
            handle.truncate(size)

    def finish(self, document: dict[str, Any] | bytes, outputs: Mapping[str, bytes] | None = None) -> None:
        self.claim()
        for name, data in (outputs or {}).items():
            self.output(name, data)
        self.result(document)


@pytest.fixture
def sandbox(root: Path, workspace: Workspace) -> FakeSandbox:
    return FakeSandbox(layout_of(root, workspace))


# ------------------------------------------------------------------------------------------ workspaces
def test_a_workspace_has_the_documented_modes(root: Path, workspace: Workspace) -> None:
    layout = layout_of(root, workspace)
    assert mode_of(layout.directory) == 0o3770
    assert mode_of(layout.input_dir) == 0o2750
    assert mode_of(layout.output_dir) == 0o3770
    assert mode_of(layout.directory / PRIVATE_DIR) == 0o700


def test_the_modes_do_not_depend_on_the_umask(client: SpoolClient, root: Path) -> None:
    previous = os.umask(0o077)
    try:
        workspace = client.open_workspace()
    finally:
        os.umask(previous)
    layout = layout_of(root, workspace)
    assert mode_of(layout.directory) == 0o3770
    assert mode_of(layout.output_dir) == 0o3770
    with workspace.create_input("original.mp4") as handle:
        handle.write(b"x")
    assert mode_of(layout.input("original.mp4")) == 0o640


def test_an_input_is_written_and_read_through_its_own_handle(root: Path, workspace: Workspace) -> None:
    handle = workspace.create_input("original.mp4")
    handle.write(b"movie bytes")
    handle.flush()
    handle.seek(0)
    assert handle.read() == b"movie bytes"
    assert layout_of(root, workspace).input("original.mp4").read_bytes() == b"movie bytes"
    assert mode_of(layout_of(root, workspace).input("original.mp4")) == 0o640


def test_an_input_is_never_written_through_a_planted_link(
    root: Path, workspace: Workspace, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere"
    target.write_bytes(b"keep me")
    layout_of(root, workspace).input("original.mp4").symlink_to(target)
    with pytest.raises(FileExistsError):
        workspace.create_input("original.mp4")
    assert target.read_bytes() == b"keep me"


def test_without_a_jobs_directory_the_spool_is_unavailable(client: SpoolClient, root: Path) -> None:
    (root / "jobs").rmdir()
    with pytest.raises(SandboxUnavailable) as raised:
        client.open_workspace()
    assert raised.value.code == "SPOOL_UNAVAILABLE"


def test_a_jobs_directory_replaced_by_a_link_is_not_followed(
    client: SpoolClient, root: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / "jobs").rmdir()
    (root / "jobs").symlink_to(elsewhere)
    with pytest.raises(SandboxUnavailable):
        client.open_workspace()
    assert list(elsewhere.iterdir()) == []


# ------------------------------------------------------------------------------------ space and health
def test_ensure_space_refuses_what_the_spool_cannot_hold(root: Path) -> None:
    client = SpoolClient(root, timeout_s=5.0, reserve_bytes=0)
    client.ensure_space(1)
    with pytest.raises(SpoolFull) as raised:
        client.ensure_space(2**62)
    assert raised.value.code == "SPOOL_FULL"


def test_ensure_space_keeps_the_reserve_free(root: Path) -> None:
    free = os.statvfs(root).f_bavail * os.statvfs(root).f_frsize
    with pytest.raises(SpoolFull):
        SpoolClient(root, timeout_s=5.0, reserve_bytes=free).ensure_space(1)


def test_ensure_space_without_a_spool_is_unavailable(tmp_path: Path) -> None:
    with pytest.raises(SandboxUnavailable) as raised:
        SpoolClient(tmp_path / "missing", timeout_s=5.0).ensure_space(1)
    assert raised.value.code == "SPOOL_UNAVAILABLE"


def test_the_sandbox_is_alive_while_its_heartbeat_is_fresh(client: SpoolClient, root: Path) -> None:
    heartbeat = root / HEARTBEAT_FILE
    assert not client.sandbox_alive()
    heartbeat.touch()
    assert client.sandbox_alive()
    stale = time.time() - 60
    os.utime(heartbeat, (stale, stale))
    assert not client.sandbox_alive()


def test_a_heartbeat_that_is_not_a_regular_file_does_not_count(
    client: SpoolClient, root: Path, tmp_path: Path
) -> None:
    fresh = tmp_path / "fresh"
    fresh.touch()
    (root / HEARTBEAT_FILE).symlink_to(fresh)
    assert not client.sandbox_alive()
    (root / HEARTBEAT_FILE).unlink()
    (root / HEARTBEAT_FILE).mkdir()
    assert not client.sandbox_alive()


SPOOL_MODE = 0o3770  # the documented layout
OLD_SPOOL_MODE = 0o2770  # Task 4's layout, without the sticky bit
OPEN_TO_OTHERS_MODE = 0o3775


def _lay_out(root: Path, mode: int) -> None:
    os.chmod(root, mode)
    os.chmod(root / "jobs", mode)


def test_the_documented_spool_layout_has_no_permission_problem(client: SpoolClient, root: Path) -> None:
    _lay_out(root, SPOOL_MODE)
    assert client.permission_problems() == ()


def test_a_spool_from_before_the_sticky_layout_is_reported(client: SpoolClient, root: Path) -> None:
    """A volume made with the earlier mode 2770 keeps it: the sandbox could rename what the worker made."""
    _lay_out(root, OLD_SPOOL_MODE)
    assert client.permission_problems() == ("SPOOL_NOT_STICKY_SETGID", "SPOOL_JOBS_NOT_STICKY_SETGID")


def test_a_spool_open_to_others_is_reported(client: SpoolClient, root: Path) -> None:
    _lay_out(root, SPOOL_MODE)
    os.chmod(root / "jobs", OPEN_TO_OTHERS_MODE)
    assert client.permission_problems() == ("SPOOL_JOBS_OPEN_TO_OTHERS",)


def test_a_missing_or_linked_jobs_directory_is_reported(
    client: SpoolClient, root: Path, tmp_path: Path
) -> None:
    _lay_out(root, SPOOL_MODE)
    (root / "jobs").rmdir()
    assert client.permission_problems() == ("SPOOL_JOBS_MISSING",)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=SPOOL_MODE)
    (root / "jobs").symlink_to(elsewhere)
    assert client.permission_problems() == ("SPOOL_JOBS_NOT_A_DIRECTORY",)


@pytest.mark.skipif(os.geteuid() != 0, reason="giving the directory to another user needs root")
def test_a_jobs_directory_owned_by_the_sandbox_is_reported(client: SpoolClient, root: Path) -> None:
    _lay_out(root, SPOOL_MODE)
    os.chown(root / "jobs", 10100, 10100)
    assert client.permission_problems() == ("SPOOL_JOBS_OWNER",)


def test_a_missing_spool_is_reported(tmp_path: Path) -> None:
    client = SpoolClient(tmp_path / "missing", timeout_s=5.0)
    assert client.permission_problems() == ("SPOOL_MISSING", "SPOOL_JOBS_MISSING")


# --------------------------------------------------------------------------------------- running a job
async def test_a_run_returns_the_result_and_private_copies_of_the_outputs(
    client: SpoolClient, root: Path, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace)
    sandbox.finish(result_for(envelope, VIDEO_OUTPUTS), VIDEO_OUTPUTS)

    run = await client.run(workspace, envelope, wait_s=5)

    assert run.result.code == "OK"
    assert [step.op for step in run.result.steps] == ["probe", "decode", "derivatives"]
    assert set(run.outputs) == {"thumb.jpg", "preview.mp4"}
    for name, data in VIDEO_OUTPUTS.items():
        copy = run.outputs[name]
        assert copy.size == len(data)
        assert copy.handle.tell() == 0
        assert copy.handle.read() == data
    layout = layout_of(root, workspace)
    assert os.listdir(layout.directory / PRIVATE_DIR) == []  # the copies have no name the sandbox could reach
    assert JobEnvelope.model_validate_json(layout.job_file.read_bytes()) == envelope
    assert mode_of(layout.job_file) == 0o640
    assert not (layout.directory / ".job.json.tmp").exists()


async def test_the_copies_keep_what_was_validated_when_the_sandbox_rewrites_its_outputs(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace)
    sandbox.finish(result_for(envelope, VIDEO_OUTPUTS), VIDEO_OUTPUTS)
    run = await client.run(workspace, envelope, wait_s=5)

    sandbox.rewrite("thumb.jpg", b"<script>")
    assert run.outputs["thumb.jpg"].handle.read() == THUMB


async def test_the_worker_waits_for_a_sandbox_that_claims_the_job_later(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace, "IMAGE")
    outputs = {"thumb.jpg": THUMB}

    async def sandbox_side() -> None:
        for _ in range(500):  # the real sandbox polls the spool too
            if sandbox.layout.job_file.exists():
                break
            await asyncio.sleep(0.01)
        sandbox.claim()
        await asyncio.sleep(0.05)
        sandbox.output("thumb.jpg", THUMB)
        sandbox.result(result_for(envelope, outputs))

    worker, _ = await asyncio.gather(client.run(workspace, envelope, wait_s=5), sandbox_side())
    assert worker.outputs["thumb.jpg"].handle.read() == THUMB


async def test_audio_has_no_derivatives(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace, "AUDIO")
    sandbox.finish(result_for(envelope))
    run = await client.run(workspace, envelope, wait_s=5)
    assert [step.op for step in run.result.steps] == ["probe", "decode"]
    assert run.outputs == {}


async def test_a_job_that_did_not_run_has_no_steps_and_no_outputs(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace)
    sandbox.finish(result_for(envelope, code="INPUT_MISSING", steps=[]))
    run = await client.run(workspace, envelope, wait_s=5)
    assert run.result.code == "INPUT_MISSING"
    assert run.outputs == {}


async def test_a_failed_derivatives_step_reports_no_outputs(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace)
    document = result_for(envelope)
    document["steps"][2].update(ok=False, code="THUMBNAIL_FAILED")
    sandbox.finish(document)
    run = await client.run(workspace, envelope, wait_s=5)
    assert run.result.steps[2].code == "THUMBNAIL_FAILED"
    assert run.outputs == {}


def render_envelope(workspace: Workspace) -> JobEnvelope:
    """A render of one still: the job the media worker hands the sandbox for a storyboard."""
    step = {
        "op": "render",
        "profile": "square_1080",
        "inputs": [
            {
                "name": "input-1.png",
                "kind": "IMAGE",
                "demuxer": "png_pipe",
                "display_width": 64,
                "display_height": 48,
                "has_audio": False,
            }
        ],
        "scenes": [
            {
                "input": "input-1.png",
                "start_ms": 0,
                "length_ms": 1000,
                "fit": "FIT",
                "keep_audio": False,
                "audio_volume_pct": 0,
                "transition": "CUT",
                "transition_ms": 0,
            }
        ],
        "timeout_s": 120,
    }
    document = {"version": 1, "job_id": str(workspace.job_id), "steps": [step], "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))


def render_result(envelope: JobEnvelope, outputs: Mapping[str, bytes], **changes: Any) -> dict[str, Any]:
    document = result_for(envelope)
    document["steps"][0].update(
        report={"frames": 30, "segments": 1},
        outputs=[{"name": name, "size": len(data)} for name, data in outputs.items()],
        **changes,
    )
    return document


async def test_a_render_reports_its_video_alone_and_the_worker_keeps_a_private_copy(
    client: SpoolClient, root: Path, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = render_envelope(workspace)
    outputs = {"render.mp4": RENDERED}
    sandbox.finish(render_result(envelope, outputs), outputs)

    run = await client.run(workspace, envelope, wait_s=5)

    assert set(run.outputs) == {"render.mp4"}
    assert run.outputs["render.mp4"].handle.read() == RENDERED
    sandbox.rewrite("render.mp4", b"<script>")
    run.outputs["render.mp4"].handle.seek(0)
    assert run.outputs["render.mp4"].handle.read() == RENDERED
    assert os.listdir(layout_of(root, workspace).directory / PRIVATE_DIR) == []


@pytest.mark.parametrize(
    ("outputs", "changes"),
    [
        pytest.param({"render.mp4": RENDERED, "thumb.jpg": THUMB}, {}, id="more than the video"),
        pytest.param({"preview.mp4": RENDERED}, {}, id="another name"),
        pytest.param({}, {}, id="no video"),
        pytest.param({"render.mp4": RENDERED}, {"ok": False, "code": "RENDER_FAILED"}, id="a failed render"),
    ],
)
async def test_a_render_with_other_outputs_is_refused(
    client: SpoolClient,
    workspace: Workspace,
    sandbox: FakeSandbox,
    outputs: dict[str, bytes],
    changes: dict[str, Any],
) -> None:
    envelope = render_envelope(workspace)
    sandbox.finish(render_result(envelope, outputs, **changes), outputs)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert_refused(raised, "the render step reports unexpected outputs")


@pytest.mark.parametrize(
    ("step", "name"),
    [
        ({"op": "scene_stills", "input": "scene.json", "timeout_s": 300}, "stills.jpg"),
        (
            {"op": "scene_video", "input": "scene.json", "profile": "vertical_1080p", "timeout_s": 900},
            "render.mp4",
        ),
    ],
)
async def test_a_scene_step_reports_its_one_file(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, step: dict[str, Any], name: str
) -> None:
    document = {"version": 1, "job_id": str(workspace.job_id), "steps": [step], "limits": {}}
    envelope = JobEnvelope.model_validate_json(json.dumps(document))
    result = result_for(envelope)
    result["steps"][0].update(report={}, outputs=[{"name": name, "size": len(RENDERED)}])
    sandbox.finish(result, {name: RENDERED})

    run = await client.run(workspace, envelope, wait_s=5)

    assert run.outputs[name].handle.read() == RENDERED
    assert MAX_OUTPUT_BYTES["stills.jpg"] == 1024 * 1024


async def test_a_render_above_its_cap_is_refused_before_it_is_copied(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = render_envelope(workspace)
    size = MAX_OUTPUT_BYTES["render.mp4"] + 1
    assert MAX_OUTPUT_BYTES["render.mp4"] == OUTPUT_LIMIT_BYTES  # the sandbox's -fs, 1 GiB
    sandbox.claim()
    sandbox.sparse_output("render.mp4", size)
    document = render_result(envelope, {"render.mp4": b""})
    document["steps"][0]["outputs"][0]["size"] = size
    sandbox.result(document)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert_refused(raised, "render.mp4")


async def test_an_envelope_of_another_workspace_is_refused(
    client: SpoolClient, workspace: Workspace, root: Path
) -> None:
    other = client.open_workspace()
    with pytest.raises(ValueError, match="another workspace"):
        await client.run(workspace, envelope_for(other), wait_s=5)
    assert not layout_of(root, workspace).job_file.exists()


async def test_a_sandbox_that_never_claims_the_job_is_not_running(root: Path, workspace: Workspace) -> None:
    client = SpoolClient(root, timeout_s=5.0, claim_timeout_s=0.05, poll_s=0.01)
    with pytest.raises(SandboxUnavailable) as raised:
        await client.run(workspace, envelope_for(workspace), wait_s=5)
    assert raised.value.code == "SANDBOX_NOT_RUNNING"


async def test_a_claimed_job_without_a_result_times_out(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    sandbox.claim()
    started = time.monotonic()
    with pytest.raises(SandboxUnavailable) as raised:
        await client.run(workspace, envelope_for(workspace), wait_s=0.1)
    assert raised.value.code == "SANDBOX_TIMEOUT"
    assert time.monotonic() - started < 2


async def test_the_wait_never_exceeds_the_client_timeout(root: Path, workspace: Workspace) -> None:
    client = SpoolClient(root, timeout_s=0.1, poll_s=0.01)
    FakeSandbox(layout_of(root, workspace)).claim()
    started = time.monotonic()
    with pytest.raises(SandboxUnavailable, match="SANDBOX_TIMEOUT"):
        await client.run(workspace, envelope_for(workspace), wait_s=3600)
    assert time.monotonic() - started < 2


async def test_a_planted_temporary_job_file_makes_the_spool_unavailable(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    (sandbox.layout.directory / ".job.json.tmp").write_bytes(b"{}")
    with pytest.raises(SandboxUnavailable) as raised:
        await client.run(workspace, envelope_for(workspace), wait_s=5)
    assert raised.value.code == "SPOOL_UNAVAILABLE"


# -------------------------------------------------------------------------------------- forged results
def _wrong_job(document: dict[str, Any]) -> None:
    document["job_id"] = str(uuid.uuid4())


def _steps_on_a_failed_job(document: dict[str, Any]) -> None:
    document["code"] = "JOB_INVALID"


def _missing_step(document: dict[str, Any]) -> None:
    document["steps"].pop(1)


def _reordered_steps(document: dict[str, Any]) -> None:
    document["steps"].reverse()


def _extra_output(document: dict[str, Any]) -> None:
    document["steps"][2]["outputs"].append({"name": "extra.jpg", "size": 3})


def _duplicate_output(document: dict[str, Any]) -> None:
    document["steps"][2]["outputs"] = [{"name": "thumb.jpg", "size": len(THUMB)}] * 2 + [
        {"name": "preview.mp4", "size": len(PREVIEW)}
    ]


def _missing_preview(document: dict[str, Any]) -> None:
    document["steps"][2]["outputs"] = [{"name": "thumb.jpg", "size": len(THUMB)}]


def _output_on_a_probe(document: dict[str, Any]) -> None:
    document["steps"][0]["outputs"] = [{"name": "thumb.jpg", "size": len(THUMB)}]


def _outputs_of_a_failed_step(document: dict[str, Any]) -> None:
    document["steps"][2].update(ok=False, code="PREVIEW_FAILED")


def _code_with_spaces(document: dict[str, Any]) -> None:
    document["steps"][0]["code"] = "OK BUT NOT"


def _passed_with_a_refusal(document: dict[str, Any]) -> None:
    document["steps"][1].update(ok=True, code="TOO_LONG")


def _failed_with_ok(document: dict[str, Any]) -> None:
    document["steps"][1].update(ok=False, code="OK")


def _five_gib_output(document: dict[str, Any]) -> None:
    document["steps"][2]["outputs"][1]["size"] = 5 * 1024**3


def _unknown_field(document: dict[str, Any]) -> None:
    document["command"] = "ffmpeg -i /etc/passwd"


def _another_version(document: dict[str, Any]) -> None:
    document["version"] = 2


def _path_as_a_name(document: dict[str, Any]) -> None:
    document["steps"][2]["outputs"][0]["name"] = "../in/original.mp4"


@pytest.mark.parametrize(
    "forge",
    [
        _wrong_job,
        _steps_on_a_failed_job,
        _missing_step,
        _reordered_steps,
        _extra_output,
        _duplicate_output,
        _missing_preview,
        _output_on_a_probe,
        _outputs_of_a_failed_step,
        _code_with_spaces,
        _passed_with_a_refusal,
        _failed_with_ok,
        _five_gib_output,
        _unknown_field,
        _another_version,
        _path_as_a_name,
    ],
)
async def test_a_forged_result_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, forge: Any
) -> None:
    envelope = envelope_for(workspace)
    document = result_for(envelope, VIDEO_OUTPUTS)
    forge(document)
    sandbox.finish(document, VIDEO_OUTPUTS)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert raised.value.code == "SANDBOX_RESULT_INVALID"
    assert workspace.files == []  # nothing was copied


@pytest.mark.parametrize(
    "data",
    [b"", b"not json", b"[]", b"{" + b" " * MAX_RESULT_FILE_BYTES + b"}"],
    ids=["empty", "text", "list", "large"],
)
async def test_a_result_file_that_is_not_a_result_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, data: bytes
) -> None:
    sandbox.finish(data)
    with pytest.raises(SandboxResultInvalid):
        await client.run(workspace, envelope_for(workspace), wait_s=5)


# --------------------------------------------------------------------------------------- planted files
async def test_a_result_file_that_is_a_link_is_not_followed(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, tmp_path: Path
) -> None:
    envelope = envelope_for(workspace, "AUDIO")
    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps(result_for(envelope)))
    sandbox.claim()
    sandbox.layout.result_file.symlink_to(valid)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert_refused(raised, "regular file")


@pytest.mark.parametrize("kind", ["fifo", "directory"])
async def test_a_result_file_that_is_not_a_regular_file_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, kind: str
) -> None:
    sandbox.claim()
    if kind == "fifo":
        os.mkfifo(sandbox.layout.result_file)  # opened without blocking: no writer can stall the worker
    else:
        sandbox.layout.result_file.mkdir()
    with pytest.raises(SandboxResultInvalid) as raised:
        await asyncio.wait_for(client.run(workspace, envelope_for(workspace, "AUDIO"), wait_s=5), timeout=5)
    assert_refused(raised, "regular file")


def _plant_link(sandbox: FakeSandbox, tmp_path: Path) -> None:
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(THUMB)
    sandbox.layout.output("thumb.jpg").unlink()
    sandbox.layout.output("thumb.jpg").symlink_to(outside)


def _plant_hard_link(sandbox: FakeSandbox, tmp_path: Path) -> None:
    os.link(sandbox.layout.output("thumb.jpg"), tmp_path / "second-name")


def _plant_fifo(sandbox: FakeSandbox, tmp_path: Path) -> None:
    sandbox.layout.output("thumb.jpg").unlink()
    os.mkfifo(sandbox.layout.output("thumb.jpg"))


def _plant_directory(sandbox: FakeSandbox, tmp_path: Path) -> None:
    sandbox.layout.output("thumb.jpg").unlink()
    sandbox.layout.output("thumb.jpg").mkdir()


def _remove_output(sandbox: FakeSandbox, tmp_path: Path) -> None:
    sandbox.layout.output("thumb.jpg").unlink()


def _grow_output(sandbox: FakeSandbox, tmp_path: Path) -> None:
    with open(sandbox.layout.output("thumb.jpg"), "ab") as handle:
        handle.write(b"more")


@pytest.mark.parametrize(
    "plant", [_plant_link, _plant_hard_link, _plant_fifo, _plant_directory, _remove_output, _grow_output]
)
async def test_an_output_that_is_not_the_declared_regular_file_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox, tmp_path: Path, plant: Any
) -> None:
    envelope = envelope_for(workspace)
    sandbox.finish(result_for(envelope, VIDEO_OUTPUTS), VIDEO_OUTPUTS)
    plant(sandbox, tmp_path)
    with pytest.raises(SandboxResultInvalid) as raised:
        await asyncio.wait_for(client.run(workspace, envelope, wait_s=5), timeout=5)
    assert_refused(raised, "thumb.jpg")


async def test_an_empty_output_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace, "IMAGE")
    outputs = {"thumb.jpg": b""}
    sandbox.finish(result_for(envelope, outputs), outputs)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert_refused(raised, "thumb.jpg")


async def test_an_output_above_its_cap_is_refused(
    client: SpoolClient, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace, "IMAGE")
    size = MAX_OUTPUT_BYTES["thumb.jpg"] + 1
    sandbox.claim()
    sandbox.sparse_output("thumb.jpg", size)  # sparse: the cap is checked before a byte is copied
    document = result_for(envelope, {"thumb.jpg": b""})
    document["steps"][2]["outputs"][0]["size"] = size
    sandbox.result(document)
    with pytest.raises(SandboxResultInvalid) as raised:
        await client.run(workspace, envelope, wait_s=5)
    assert_refused(raised, "thumb.jpg")


def test_a_copy_takes_exactly_the_declared_bytes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"0123456789 and what was appended later")
    fd = os.open(source, os.O_RDONLY)
    try:
        with open(tmp_path / "copy", "w+b") as target:
            _copy_exactly(fd, target, 10)
            assert target.tell() == 0
            assert target.read() == b"0123456789"
    finally:
        os.close(fd)


def test_a_copy_of_a_file_that_shrank_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"short")
    fd = os.open(source, os.O_RDONLY)
    try:
        with open(tmp_path / "copy", "w+b") as target, pytest.raises(SandboxResultInvalid) as raised:
            _copy_exactly(fd, target, 10)
        assert_refused(raised, "shrank")
    finally:
        os.close(fd)


# ----------------------------------------------------------------------------------------- cleaning up
async def test_remove_deletes_the_workspace_and_closes_its_files(
    client: SpoolClient, root: Path, workspace: Workspace, sandbox: FakeSandbox
) -> None:
    envelope = envelope_for(workspace)
    workspace.create_input("original.mp4").write(b"movie")
    sandbox.finish(result_for(envelope, VIDEO_OUTPUTS), VIDEO_OUTPUTS)
    run = await client.run(workspace, envelope, wait_s=5)
    handles = [copy.handle for copy in run.outputs.values()]

    client.remove(workspace)

    assert not layout_of(root, workspace).directory.exists()
    assert all(handle.closed for handle in handles)
    assert workspace.files == []


def test_remove_does_not_follow_links_the_sandbox_planted(
    client: SpoolClient, root: Path, workspace: Workspace, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_bytes(b"keep")
    layout = layout_of(root, workspace)
    (layout.output_dir / "link").symlink_to(outside)
    layout.claim_file.symlink_to(outside)

    client.remove(workspace)

    assert (outside / "precious").read_bytes() == b"keep"
    assert not layout.directory.exists()


def test_remove_leaves_a_directory_that_replaced_the_workspace(
    client: SpoolClient, root: Path, workspace: Workspace, recorded: RecordingLog
) -> None:
    layout = layout_of(root, workspace)
    moved = root / "jobs" / "moved"
    layout.directory.rename(moved)
    layout.directory.mkdir()
    (layout.directory / "marker").write_bytes(b"not the worker's")

    client.remove(workspace)

    assert (layout.directory / "marker").read_bytes() == b"not the worker's"
    assert list(moved.iterdir()) == []  # the original was emptied through its descriptor
    assert "spool_workspace_replaced" in recorded.names()


def test_remove_after_the_workspace_vanished_only_logs(
    client: SpoolClient, root: Path, workspace: Workspace, recorded: RecordingLog
) -> None:
    layout = layout_of(root, workspace)
    for directory in (layout.input_dir, layout.output_dir, layout.directory / PRIVATE_DIR, layout.directory):
        directory.rmdir()
    client.remove(workspace)
    assert "spool_cleanup_incomplete" in recorded.names()


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then), follow_symlinks=False)


def test_wipe_stale_removes_only_old_job_directories_of_this_worker(
    client: SpoolClient, root: Path, tmp_path: Path
) -> None:
    jobs = root / "jobs"
    old = jobs / str(uuid.uuid4())
    (old / "out").mkdir(parents=True)
    fresh = jobs / str(uuid.uuid4())
    fresh.mkdir()
    not_a_job = jobs / "lost+found"
    not_a_job.mkdir()
    a_file = jobs / str(uuid.uuid4())
    a_file.write_bytes(b"")
    target = tmp_path / "target"
    target.mkdir()
    a_link = jobs / str(uuid.uuid4())
    a_link.symlink_to(target)
    for path in (old, not_a_job, a_file, a_link):
        _age(path, 7200)

    assert client.wipe_stale(older_than_s=3600) == 1

    assert not old.exists()
    assert fresh.exists()
    assert not_a_job.exists()
    assert a_file.exists()
    assert a_link.is_symlink()
    assert target.exists()


@pytest.mark.skipif(os.geteuid() != 0, reason="giving a directory to another user needs root")
def test_wipe_stale_leaves_directories_of_other_users(client: SpoolClient, root: Path) -> None:
    theirs = root / "jobs" / str(uuid.uuid4())
    theirs.mkdir()
    os.chown(theirs, 54321, 54321)
    _age(theirs, 7200)
    assert client.wipe_stale(older_than_s=0) == 0
    assert theirs.exists()


def test_wipe_stale_at_start_removes_every_job_of_this_worker(client: SpoolClient, root: Path) -> None:
    for _ in range(3):
        (root / "jobs" / str(uuid.uuid4())).mkdir()
    assert client.wipe_stale(older_than_s=0) == 3
    assert list((root / "jobs").iterdir()) == []


def test_wipe_stale_without_a_jobs_directory_removes_nothing(tmp_path: Path) -> None:
    assert SpoolClient(tmp_path, timeout_s=5.0).wipe_stale(older_than_s=0) == 0
