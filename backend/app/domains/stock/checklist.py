"""The deterministic checklist (docs/phase-3/DESIGN.md section 5.4).

``evaluate`` is pure: the same clip facts, metadata and rule set give the same checklist. Each item's message
is fixed Indonesian text chosen by ``message_id`` and filled only with the check's params (numbers, booleans
and fixed slugs), so metadata text never reaches a message. ``passed`` needs a metadata version and no FAIL;
attestations do not fail it here, the submission request demands them (Task 6). A passing checklist does not
guarantee that the marketplace accepts the clip.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.domains.stock.rules.base import (
    CheckKind,
    CheckResult,
    ClipFacts,
    MetadataFacts,
    Param,
    PlatformKey,
    RuleSet,
)
from app.media_sandbox.probe import ProbeReport

if TYPE_CHECKING:
    from app.infrastructure.models import AssetVersion, StockItem

METADATA_MISSING = "METADATA_MISSING"
DISCLAIMER = "Checklist lulus tidak menjamin diterima marketplace."

MESSAGES: Mapping[str, str] = {
    METADATA_MISSING: "Belum ada versi metadata.",
    "CONTENT_FACTS.ok": "Fakta konten sudah diisi.",
    "CONTENT_FACTS.missing": (
        "Fakta konten belum lengkap: isi orang/properti teridentifikasi, dan nama alat AI bila klip "
        "dibuat AI."
    ),
    "DURATION.ok": "Durasi {min}-{max} detik.",
    "DURATION.out_of_range": "Durasi harus {min}-{max} detik.",
    "DURATION.unknown": "Durasi klip tidak diketahui.",
    "CODEC.ok": "Kodek video diterima.",
    "CODEC.unsupported": "Kodek video {codec} tidak diterima; gunakan H.264 atau ProRes.",
    "CODEC.unknown": "Kodek video tidak diketahui.",
    "RESOLUTION.ok": "Resolusi {width}x{height} diterima.",
    "RESOLUTION.out_of_range": (
        "Resolusi {width}x{height} tidak diterima: lanskap 1920x1080 sampai 4096x2304, vertikal minimal "
        "1080x1920."
    ),
    "RESOLUTION.unknown": "Resolusi klip tidak diketahui.",
    "TITLE.ok": "Judul {length}/{max} karakter.",
    "TITLE.too_long": "Judul {length} karakter; maksimal {max}.",
    "TITLE.comma": "Judul tidak boleh memuat koma.",
    "TITLE.ai_term": 'Judul tidak boleh memuat "generative AI" atau "AI generated".',
    "TITLE.prompt_parameter": "Judul tidak boleh memuat parameter prompt (kata berawalan --).",
    "TITLE.ai_tool": "Judul tidak boleh menyebut nama alat AI.",
    "KEYWORDS.ok": "{count} kata kunci.",
    "KEYWORDS.count": "{count} kata kunci; harus {min}-{max}.",
    "KEYWORDS.comma": "Kata kunci ke-{position} memuat koma.",
    "KEYWORDS.ai_term": 'Kata kunci ke-{position} memuat "generative AI" atau "AI generated".',
    "KEYWORDS.prompt_parameter": "Kata kunci ke-{position} memuat parameter prompt (kata berawalan --).",
    "KEYWORDS.ai_tool": "Kata kunci ke-{position} menyebut nama alat AI.",
    "FILENAME.ok": "Nama file paket {length} karakter.",
    "FILENAME.too_long": "Nama file paket {length} karakter; maksimal {max}.",
    "RELEASES.ok": "{count} release tercatat.",
    "RELEASES.not_needed": "Release tidak diperlukan.",
    "RELEASES.missing": "Klip memuat orang atau properti teridentifikasi: catat minimal satu nama release.",
    "RELEASES.facts_missing": "Isi dulu apakah klip memuat orang atau properti teridentifikasi.",
    "RELEASES.required": "Release untuk orang/properti di klip sudah tersedia di akun marketplace.",
    "CATEGORY.required": "Pilih kategori di portal marketplace saat upload.",
    "CATEGORY.ok": "Kategori sesuai daftar.",
    "CATEGORY.unknown": "Kategori tidak ada di daftar marketplace.",
    "CATEGORY.too_many": "Pilih satu kategori saja.",
    "NOT_UPSCALED.required": "Klip tidak di-upscale dari resolusi lebih rendah.",
    "NO_UNRELEASED_MARKS.required": "Tidak ada logo atau merek tanpa release di klip.",
    "AI_DISCLOSURE.required": (
        'Centang "Created using generative AI tools" di portal; bila ada orang atau properti, centang juga '
        '"People and Property are fictional".'
    ),
    "AI_NO_THIRD_PARTY_NAMES.required": (
        "Judul, kata kunci, dan prompt tidak menyebut seniman, orang nyata, tokoh fiksi, karya berhak cipta, "
        "lembaga pemerintah, atau IP pihak ketiga."
    ),
    "AI_QUALITY.required": (
        "Tanpa kesalahan anatomi manusia atau hewan; resolusi tidak dinaikkan sampai buram."
    ),
    "AI_TOOL_TERMS.required": "Syarat layanan alat AI mengizinkan konten dilisensikan secara komersial.",
    "TOP10_TITLE_TERMS.covered": "Semua kata judul ada di 10 kata kunci pertama.",
    "TOP10_TITLE_TERMS.not_covered": (
        "{covered} dari {total} kata judul ada di 10 kata kunci pertama; sebaiknya semuanya ada."
    ),
    "HANDLES.note": "Sisakan 1-5 detik di awal dan akhir klip.",
    "AI_NOT_ACCEPTED.ok": "Klip bukan buatan AI.",
    "AI_NOT_ACCEPTED.ai": "Shutterstock tidak menerima konten buatan AI.",
    "FILE_SIZE.ok": "Ukuran file di bawah {max_gb} GB.",
    "FILE_SIZE.too_large": "Ukuran file melebihi {max_gb} GB.",
    "DESCRIPTION.ok": "Deskripsi {length}/{max} karakter.",
    "DESCRIPTION.too_long": "Deskripsi {length} karakter; maksimal {max}.",
    "CATEGORIES.ok": "{count} kategori sesuai daftar.",
    "CATEGORIES.count": "{count} kategori; pilih {min}-{max}.",
    "CATEGORIES.duplicate": "Kategori yang sama dipilih dua kali.",
    "CATEGORIES.unknown": "Ada kategori yang tidak ada di daftar marketplace.",
    "CATEGORIES.list_unverified": "Daftar kategori marketplace ini belum terverifikasi; belum bisa diajukan.",
    "SUBMIT_WINDOW.note": "File yang di-upload harus diajukan dalam 21 hari.",
}


@dataclass(frozen=True)
class ChecklistItem:
    code: str
    kind: CheckKind
    result: CheckResult
    message_id: str
    params: Mapping[str, Param]

    @property
    def message(self) -> str:
        return MESSAGES[self.message_id].format(**self.params)


@dataclass(frozen=True)
class Checklist:
    platform_key: PlatformKey
    rule_set_version: str
    items: tuple[ChecklistItem, ...]
    passed: bool

    @property
    def attestations_required(self) -> tuple[str, ...]:
        return tuple(item.code for item in self.items if item.result is CheckResult.ATTEST_REQUIRED)


def evaluate(clip: ClipFacts, meta: MetadataFacts | None, rules: RuleSet) -> Checklist:
    items: list[ChecklistItem] = []
    for check in rules.checks:
        if not check.applies(clip):
            continue
        if check.needs_metadata and meta is None:
            result = CheckResult.INFO if check.kind is CheckKind.INFO else CheckResult.FAIL
            items.append(ChecklistItem(check.code, check.kind, result, METADATA_MISSING, {}))
            continue
        outcome = check.evaluate(clip, meta, rules)
        message_id = f"{check.code}.{outcome.reason}"
        if message_id not in MESSAGES:
            raise LookupError(f"no message for {message_id}")
        items.append(ChecklistItem(check.code, check.kind, outcome.result, message_id, dict(outcome.params)))
    passed = meta is not None and all(item.result is not CheckResult.FAIL for item in items)
    return Checklist(rules.platform_key, rules.version, tuple(items), passed)


def _probe_video(probe: Mapping[str, Any] | None) -> tuple[str | None, Decimal | None]:
    """The codec and frame rate of the version's primary video stream; unknown when the stored probe is
    missing or no longer reads as a probe report (the checklist then fails the codec, it does not crash)."""
    if not probe:
        return None, None
    details = {key: value for key, value in probe.items() if key not in ("warnings", "reasons")}
    try:
        report = ProbeReport.model_validate(details)
    except ValidationError:
        return None, None
    video = report.primary_video
    codec = None if video is None else video.codec_name
    rate = report.fps if report.fps is not None else (None if video is None else video.fps)
    fps = None if rate is None else Decimal(str(rate)).quantize(Decimal("0.001"))
    return codec, fps


def clip_facts(item: StockItem, version: AssetVersion) -> ClipFacts:
    codec, fps = _probe_video(version.probe)
    return ClipFacts(
        duration_s=version.duration_seconds,
        width=version.display_width,
        height=version.display_height,
        fps=fps,
        video_codec=codec,
        size_bytes=version.size_bytes,
        extension=version.extension,
        has_people=item.has_identifiable_people,
        has_property=item.has_identifiable_property,
        release_names=tuple(item.release_names or ()),
        ai_generated=bool(item.ai_generated),
        ai_tool=item.ai_tool,
    )
