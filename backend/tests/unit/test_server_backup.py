"""Backups of the server package and the ways back (scripts/server-backup.sh), without Docker.

That a backup can be restored is proven by ``scripts/rehearse-server.sh``. Here are the mishaps: a server that
goes down half-way, a Docker that does not answer, a disk without room, a wrong password. None of them may
leave half an office that starts as if nothing were missing."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.server import KILLED, LOGIN, MAIL, OFFICE, ROOT, Server, new_server

PASSWORD = "sandi-cadangan-lama"
UNFINISHED = ".belum-selesai"


@pytest.fixture
def server(tmp_path: Path) -> Server:
    """A server that runs: prepared, with data."""
    made = new_server(tmp_path)
    done = made.run("siapkan", OFFICE, LOGIN, MAIL)
    assert done.returncode == 0, done.stderr
    for name in ("kbt-server_pgdata", "kbt-server_storagedata"):
        (made.state / "volumes" / name).touch()
    return made


@pytest.fixture
def empty(server: Server) -> Server:
    """A new server with the copied backup folder and nothing else."""
    (server.backups / "repo").mkdir(parents=True)
    (server.backups / "repo/config").touch()
    kept = server.state / "secrets"
    shutil.copytree(server.secrets, kept)
    (kept / "backup_password").unlink()
    (kept / "postgres_password").write_text("dari cadangan", encoding="utf-8")
    shutil.rmtree(server.secrets)
    for name in server.volumes():
        (server.state / "volumes" / name).unlink()
    server.forget()
    server.env["PASSWORD"] = PASSWORD
    return server


def everything(directory: Path) -> dict[str, bytes]:
    return {one.name: one.read_bytes() for one in directory.iterdir()}


# ---------------------------------------------------------------- bringing everything back
def test_a_restore_ends_with_the_secrets_of_the_backup(empty: Server) -> None:
    done = empty.run("pulihkan", given=PASSWORD)
    assert done.returncode == 0, done.stderr
    assert "Nyalakan kantornya" in done.stdout
    assert (empty.secrets / "postgres_password").read_text(encoding="utf-8") == "dari cadangan"
    assert (empty.secrets / "backup_password").read_text(encoding="utf-8") == PASSWORD
    assert not (empty.backups / UNFINISHED).exists()
    assert not list((empty.home / ".secrets").glob("server.*"))


@pytest.mark.parametrize(("number", "given_back"), [("0", 0), ("1234", 1)])
def test_what_was_restored_belongs_to_who_runs_the_server(
    number: str, given_back: int, empty: Server
) -> None:
    """Also where the old server was run by somebody else. Root reads everything as it is."""
    someone = empty.state / "id"
    someone.write_text(f"#!/bin/sh\necho {number}\n", encoding="utf-8")
    someone.chmod(0o755)
    done = empty.run("pulihkan", given=PASSWORD)
    assert done.returncode == 0, done.stderr
    assert len(empty.asked("--entrypoint chown", f"-R {number}:{number} /mine")) == given_back


@pytest.mark.parametrize("where", ["pg_restore", ":/data/storage --target"])
def test_a_restore_that_was_cut_off_is_never_taken_for_an_office(where: str, empty: Server) -> None:
    """The server went down half-way: nothing could be tidied up."""
    cut = empty.run("pulihkan", given=PASSWORD, STOP_AT=where)
    assert cut.returncode == KILLED
    assert "kbt-server_pgdata" in empty.volumes()
    for command in (
        ("jalankan",),
        ("cadangkan",),
        ("uji-pulih",),
        ("siapkan", OFFICE, LOGIN, MAIL),
        ("owner", MAIL, "Owner"),
    ):
        refused = empty.run(*command)
        assert refused.returncode == 1, command
        assert "scripts/server.sh pulihkan" in refused.stderr
    assert "belum selesai" in empty.run("status").stdout

    (empty.state / "containers").write_text("abc\ndef\n", encoding="utf-8")
    empty.forget()
    again = empty.run("pulihkan", given=PASSWORD)
    assert again.returncode == 0, again.stderr
    assert "terputus" in again.stdout
    assert empty.asked("rm --force", "abc", "def")
    assert empty.asked("volume rm", "kbt-server_pgdata")
    assert not (empty.backups / UNFINISHED).exists()
    assert empty.run("status").returncode == 0


def test_a_lost_connection_leaves_the_server_as_empty_as_it_was(empty: Server) -> None:
    cut = empty.run("pulihkan", given=PASSWORD, STOP_AT="pg_restore", STOP_WITH="HUP")
    assert cut.returncode != 0
    assert empty.volumes() == set()
    assert not empty.secrets.exists()
    assert not (empty.backups / UNFINISHED).exists()
    assert not list((empty.backups / "kerja").iterdir())


def test_a_wrong_password_changes_nothing(empty: Server) -> None:
    """Also not the secrets of somebody who prepared the new server first."""
    assert empty.run("siapkan", OFFICE, LOGIN, MAIL).returncode == 0
    before = everything(empty.secrets)
    done = empty.run("pulihkan", given="bukan-sandinya")
    assert done.returncode == 1
    assert "Sandinya salah" in done.stderr
    assert everything(empty.secrets) == before
    assert [one.name for one in (empty.home / ".secrets").iterdir()] == ["server"]
    assert not (empty.backups / UNFINISHED).exists()

    right = empty.run("pulihkan", given=PASSWORD)
    assert right.returncode == 0, right.stderr
    (aside,) = (empty.home / ".secrets").glob("server.lama-*")
    assert everything(aside) == before


def test_a_damaged_backup_is_not_blamed_on_the_password(empty: Server) -> None:
    done = empty.run("pulihkan", given=PASSWORD, FAIL_AT=":/data/secrets --target", FAIL_WITH="1")
    assert done.returncode == 1
    assert "Sandinya salah" not in done.stderr
    assert "tidak bisa dibaca" in done.stderr
    assert not empty.secrets.exists()


def test_a_docker_that_does_not_answer_is_not_an_empty_server(server: Server) -> None:
    (server.backups / "repo").mkdir(parents=True)
    (server.backups / "repo/config").touch()
    before = everything(server.secrets)
    done = server.run("pulihkan", given=PASSWORD, DOCKER_INFO="1")
    assert done.returncode == 1
    assert "Docker tidak menjawab" in done.stderr
    assert everything(server.secrets) == before


def test_data_is_never_written_over(server: Server) -> None:
    (server.backups / "repo").mkdir(parents=True)
    (server.backups / "repo/config").touch()
    done = server.run("pulihkan", given=PASSWORD)
    assert done.returncode == 1
    assert "sudah berisi data" in done.stderr


# ---------------------------------------------------------------- making and proving a backup
def test_a_backup_names_the_version_of_the_application(server: Server) -> None:
    version = commit(server, "pertama")
    done = server.run("cadangkan")
    assert done.returncode == 0, done.stderr
    assert (server.state / "versi").read_text(encoding="utf-8").strip() == version
    assert not list((server.backups / "kerja").iterdir())
    said = server.run("status").stdout
    assert "Cadangan terakhir: 2" in said
    assert "Uji pulih terakhir: 2" in said


def test_what_an_earlier_one_left_behind_does_not_stand_in_the_way(server: Server) -> None:
    """Its container may still work, and its lock would refuse everyone for half an hour."""
    assert server.run("cadangkan").returncode == 0
    (server.state / "containers").write_text("abc\n", encoding="utf-8")
    server.forget()
    assert server.run("cadangkan").returncode == 0
    (removed,) = server.asked("rm --force", "abc")
    unlocked = server.asked("unlock --remove-all")[0]
    assert server.asked("").index(removed) < server.asked("").index(unlocked)
    assert server.asked("").index(unlocked) < server.asked("").index(server.asked(" backup ")[0])


def test_a_lost_connection_leaves_no_readable_copy(server: Server) -> None:
    cut = server.run("cadangkan", STOP_AT=" backup ", STOP_WITH="HUP")
    assert cut.returncode != 0
    assert not list((server.backups / "kerja").iterdir())
    assert not (server.backups / "cadangan-terakhir").exists()


def test_a_trial_never_fills_the_disk(server: Server) -> None:
    """Without room for a second copy of the files every part of the backup is read instead."""
    roomy = server.run("cadangkan", NEEDED_KB="40000000", FREE_KB="45242880")
    assert roomy.returncode == 0, roomy.stderr
    assert server.asked(":/data/storage --target")
    assert not server.asked("check --read-data")

    server.forget()
    tight = server.run("uji-pulih", NEEDED_KB="40000000", FREE_KB="45242879")
    assert tight.returncode == 0, tight.stderr
    assert not server.asked(":/data/storage --target")
    assert server.asked("check --read-data")
    assert "Ruang disk" in tight.stdout
    assert "kbt-server-uji-pulih" not in server.volumes()


@pytest.mark.parametrize(
    ("restored", "live", "code", "said"),
    [
        ((), (), 0, "restored objects: 0"),
        ((), ("a",), 1, "cadangkan"),
        (("a",), ("a",), 0, "identical to the live object: 1"),
        (("a",), (), 0, "changed or deleted since the backup: 1"),
    ],
)
def test_files_are_compared_also_before_the_first_upload(
    restored: tuple[str, ...], live: tuple[str, ...], code: int, said: str, tmp_path: Path
) -> None:
    for side, names in (("restored", restored), ("live", live)):
        bucket = tmp_path / side / "kbt-media"
        bucket.mkdir(parents=True)
        os.setxattr(bucket, "user.policy", b"{}")
        for name in names:
            (bucket / name).write_bytes(b"film")
            os.setxattr(bucket / name, "user.etag", b"1")
    done = subprocess.run(  # noqa: S603 - our own program on files of this test
        [
            sys.executable,
            "-I",
            ROOT / "scripts/lib/compare-storage.py",
            tmp_path / "restored",
            tmp_path / "live",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == code, done.stdout
    assert said in done.stdout


# ---------------------------------------------------------------- a new version, and back
def git(server: Server, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - git in a directory of this test
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", *args],  # noqa: S607
        cwd=server.home,
        env={"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def commit(server: Server, said: str) -> str:
    if not (server.home / ".git").exists():
        (server.home / ".gitignore").write_text(".secrets/\nbackups/\n", encoding="utf-8")
        git(server, "init", "--quiet")
    (server.home / "isi").write_text(said, encoding="utf-8")
    git(server, "add", "-A")
    git(server, "commit", "--quiet", "-m", said)
    return git(server, "rev-parse", "HEAD")


@pytest.fixture
def updated(server: Server) -> tuple[Server, str, str]:
    """Backed up with the old version; the new one is installed."""
    old = commit(server, "lama")
    assert server.run("cadangkan").returncode == 0
    new = commit(server, "baru")
    server.forget()
    return server, old, new


def test_the_way_back_brings_the_old_version_and_its_data(updated: tuple[Server, str, str]) -> None:
    server, old, _ = updated
    done = server.run("mundur", given="MUNDUR\n")
    assert done.returncode == 0, done.stderr
    assert "01-01-2027 08.17 WIB" in done.stdout
    assert git(server, "rev-parse", "HEAD") == old
    assert not (server.backups / UNFINISHED).exists()
    asked = server.asked("")
    first = {
        word: next(number for number, line in enumerate(asked) if word in line)
        for word in (
            " stop",
            "--tag sebelum-mundur",
            "DROP DATABASE",
            "pg_restore",
            "--overwrite never",
            " up -d --no-build --remove-orphans",
        )
    }
    assert list(first.values()) == sorted(first.values()), first
    for line in server.asked("restic/restic", "latest"):
        assert "--tag harian" in line, line


@pytest.mark.parametrize("given", ["", "mundur\n", "tidak\n"])
def test_the_way_back_wants_the_word(given: str, updated: tuple[Server, str, str]) -> None:
    server, _, new = updated
    done = server.run("mundur", given=given)
    assert done.returncode == 1
    assert "tidak ada yang diubah" in done.stderr
    assert git(server, "rev-parse", "HEAD") == new
    assert not server.asked("DROP DATABASE")
    assert not server.asked(" stop")


def test_there_is_no_way_back_to_where_it_already_is(server: Server) -> None:
    commit(server, "lama")
    assert server.run("cadangkan").returncode == 0
    done = server.run("mundur", given="MUNDUR\n")
    assert done.returncode == 1
    assert "versi yang terpasang sekarang" in done.stderr


def test_the_way_back_is_gone_to_the_end(updated: tuple[Server, str, str]) -> None:
    """Cut off after the database was thrown away: nothing starts, and the same command finishes it."""
    server, old, _ = updated
    cut = server.run("mundur", given="MUNDUR\n", STOP_AT="pg_restore")
    assert cut.returncode == KILLED
    refused = server.run("jalankan")
    assert refused.returncode == 1
    assert "scripts/server.sh mundur" in refused.stderr
    assert server.run("pulihkan", given=PASSWORD).returncode == 1
    assert server.volumes() >= {"kbt-server_pgdata", "kbt-server_storagedata"}

    server.forget()
    again = server.run("mundur")
    assert again.returncode == 0, again.stderr
    assert git(server, "rev-parse", "HEAD") == old
    assert not server.asked("--tag sebelum-mundur")  # what was there is already kept
    assert server.asked("pg_restore")


def test_a_database_that_cannot_be_kept_is_not_thrown_away(updated: tuple[Server, str, str]) -> None:
    server, _, new = updated
    done = server.run("mundur", given="MUNDUR\n", FAIL_AT="pg_dump")
    assert done.returncode != 0
    assert not server.asked("DROP DATABASE")
    assert git(server, "rev-parse", "HEAD") == new
    assert not (server.backups / UNFINISHED).exists()


def test_an_update_is_backed_up_first_and_not_repeated(server: Server, tmp_path: Path) -> None:
    old = commit(server, "lama")
    git(server, "clone", "--quiet", "--bare", str(server.home), str(tmp_path / "asal"))
    git(server, "remote", "add", "origin", str(tmp_path / "asal"))
    same = server.run("perbarui")
    assert same.returncode == 0, same.stderr
    assert "sudah yang terbaru" in same.stdout
    assert not server.asked(" backup ")

    new = commit(server, "baru")
    git(server, "push", "--quiet", "origin", "main")
    git(server, "reset", "--quiet", "--hard", old)
    done = server.run("perbarui")
    assert done.returncode == 0, done.stderr
    assert git(server, "rev-parse", "HEAD") == new
    assert (server.state / "versi").read_text(encoding="utf-8").strip() == old
    asked = server.asked("")
    assert asked.index(server.asked(" backup ")[0]) < asked.index(server.asked("--remove-orphans")[0])

    # Back again, and the version that was left is not installed a second time.
    back = server.run("mundur", given="MUNDUR\n")
    assert back.returncode == 0, back.stderr
    once_more = server.run("perbarui")
    assert once_more.returncode == 1
    assert "yang tadi ditinggalkan" in once_more.stderr
    assert git(server, "rev-parse", "HEAD") == old

    better = commit_from(server, new, "lebih baik")
    fixed = server.run("perbarui")
    assert fixed.returncode == 0, fixed.stderr
    assert git(server, "rev-parse", "HEAD") == better
    assert git(server, "symbolic-ref", "--short", "HEAD") == "main"


def commit_from(server: Server, base: str, said: str) -> str:
    """A commit after ``base`` that only the place it is fetched from has."""
    here = git(server, "rev-parse", "HEAD")
    git(server, "checkout", "--quiet", "--detach", base)
    made = commit(server, said)
    git(server, "push", "--quiet", "origin", f"{made}:refs/heads/main")
    git(server, "checkout", "--quiet", "--detach", here)
    return made


def test_an_update_does_not_touch_what_somebody_changed_here(server: Server) -> None:
    commit(server, "lama")
    (server.home / "isi").write_text("diubah di server", encoding="utf-8")
    for command in ("perbarui", "mundur"):
        (server.backups / "repo").mkdir(parents=True, exist_ok=True)
        (server.backups / "repo/config").touch()
        (server.state / "versi").write_text("0" * 40, encoding="utf-8")
        done = server.run(command, given="MUNDUR\n")
        assert done.returncode == 1
        assert "diubah di server ini" in done.stderr
