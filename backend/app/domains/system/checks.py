"""What is wrong with the system, in the words the Owner reads (docs/phase-10/DESIGN.md section 5).

Pure: facts in, checks out. The page, the line on Home and the notices all say what stands here. A check that
cannot be made is never ``BAIK``. ``TIDAK_DIPASANG`` is something the office chose to do without, which is no
trouble. A check that is only bad because of another one (``follows``) is shown, and nobody is told of it
separately.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final

from app.domains.clients.numbering import JAKARTA
from app.domains.insights.rules import short_date

ALIVE_FOR: Final = timedelta(minutes=3)
VIRUS_LIST_OLD: Final = timedelta(days=7)
VIRUS_LIST_TOO_OLD: Final = timedelta(days=30)
WAITS_LONG: Final = timedelta(minutes=15)
WAITS_TOO_LONG: Final = timedelta(minutes=60)
BACKUP_OLD: Final = timedelta(hours=36)
BACKUP_TOO_OLD: Final = timedelta(hours=72)
DRILL_OLD: Final = timedelta(days=10)  # a server rehearses it once a week
DRILL_TOO_OLD: Final = timedelta(days=30)
VERIFIED_FOR: Final = timedelta(hours=48)
REFUSED_WITHIN: Final = timedelta(hours=1)
REFUSED_OFTEN: Final = 20
BUDGET_NEARLY: Final = 80  # percent
GB: Final = 10**9
DISK_LOW: Final = 10 * GB  # one upload may be 2 GB, and a backup needs room beside the data
DISK_TOO_LOW: Final = 3 * GB


class Level(StrEnum):
    BAIK = "BAIK"
    PERHATIAN = "PERHATIAN"
    GAWAT = "GAWAT"
    TIDAK_DIPASANG = "TIDAK_DIPASANG"


class Group(StrEnum):
    LAYANAN = "LAYANAN"
    PEKERJAAN = "PEKERJAAN"
    DATA = "DATA"
    KEAMANAN = "KEAMANAN"


class CheckKey(StrEnum):
    AI_WORKER = "AI_WORKER"
    SCHEDULER = "SCHEDULER"
    MEDIA_WORKER = "MEDIA_WORKER"
    SCANNER = "SCANNER"
    SANDBOX = "SANDBOX"
    VIRUS_LIST = "VIRUS_LIST"
    AI_QUEUE = "AI_QUEUE"
    MEDIA_QUEUE = "MEDIA_QUEUE"
    DEAD_JOBS = "DEAD_JOBS"
    DISK = "DISK"
    BACKUP_DATABASE = "BACKUP_DATABASE"
    BACKUP_STORAGE = "BACKUP_STORAGE"
    AUDIT_CHAIN = "AUDIT_CHAIN"
    KOPI_STOCK = "KOPI_STOCK"
    AI_BUDGET = "AI_BUDGET"
    REFUSALS = "REFUSALS"
    LOGIN = "LOGIN"


@dataclass(frozen=True)
class MediaFacts:
    """What the media worker last said, which is the only one to reach the scanner and the sandbox."""

    seen_at: datetime
    scanner: bool
    sandbox: bool
    virus_list_from: datetime | None


@dataclass(frozen=True)
class QueueFacts:
    waiting: int = 0
    waiting_since: datetime | None = None
    dead: int = 0


@dataclass(frozen=True)
class RecordFacts:
    ok: bool
    finished_at: datetime
    checked: int = 0  # entries or items
    wrong: int = 0  # the first bad entry (0: entries are missing at the end), or how many items disagree


@dataclass(frozen=True)
class SystemFacts:
    now: datetime
    ai_worker_seen: datetime | None
    ai_paused: bool
    scheduler_seen: datetime | None
    media: MediaFacts | None
    ai_queue: QueueFacts
    media_queue: QueueFacts
    disk_free: int  # bytes
    backup_database: datetime | None
    backup_storage: datetime | None
    restore_drill: datetime | None
    audit_chain: RecordFacts | None
    kopi_stock: RecordFacts | None
    ai_spent: Decimal
    ai_limit: Decimal
    refusals: int
    login_simulated: bool | None  # None: whoever asks cannot know


@dataclass(frozen=True)
class Check:
    key: CheckKey
    group: Group
    title: str
    level: Level
    summary: str
    action: str | None = None
    follows: bool = False


def moment(at: datetime) -> str:
    local = at.astimezone(JAKARTA)
    return f"{short_date(local.date())} pukul {local:%H.%M} WIB"


def all_checks(facts: SystemFacts) -> tuple[Check, ...]:
    ai_worker, media = _ai_worker(facts), _media(facts)
    checks = [
        ai_worker,
        _scheduler(facts),
        *media,
        _ai_queue(facts, ai_worker),
        _queue(
            CheckKey.MEDIA_QUEUE,
            "Antrean media",
            facts.media_queue,
            facts.now,
            "Periksa Pekerja media, Pemindai virus dan Ruang olah video di atas. "
            "Kalau semuanya hidup, mungkin ada video panjang yang sedang dikerjakan.",
            any(check.level is Level.GAWAT for check in media if check.key is not CheckKey.VIRUS_LIST),
        ),
        _dead_jobs(facts),
        _disk(facts.disk_free),
        _backup(CheckKey.BACKUP_DATABASE, "Cadangan database", facts.backup_database, facts),
        _backup(CheckKey.BACKUP_STORAGE, "Cadangan file", facts.backup_storage, facts),
        _audit_chain(facts),
        _kopi_stock(facts),
        _ai_budget(facts),
        _refusals(facts),
    ]
    if facts.login_simulated is not None:
        checks.append(_login(facts.login_simulated))
    return tuple(checks)


def worst(checks: Sequence[Check]) -> Level:
    levels = {check.level for check in checks}
    return next((level for level in (Level.GAWAT, Level.PERHATIAN) if level in levels), Level.BAIK)


# ---------------------------------------------------------------------- services
def _alive(seen: datetime | None, now: datetime) -> bool:
    return seen is not None and now - seen <= ALIVE_FOR


def _since(seen: datetime | None) -> str:
    return "Belum pernah menyala." if seen is None else f"Tidak memberi tanda hidup sejak {moment(seen)}."


def _service(
    key: CheckKey, title: str, level: Level, summary: str, action: str | None = None, follows: bool = False
) -> Check:
    return Check(key, Group.LAYANAN, title, level, summary, action, follows)


def _ai_worker(facts: SystemFacts) -> Check:
    key, title, seen = CheckKey.AI_WORKER, "Pekerja AI", facts.ai_worker_seen
    if _alive(seen, facts.now):
        return _service(key, title, Level.BAIK, "Hidup.")
    if seen is None:
        return _service(
            key,
            title,
            Level.TIDAK_DIPASANG,
            "Belum pernah menyala.",
            "Agent dan Video Otomatis baru berjalan setelah layanan worker dipasang.",
        )
    if facts.ai_paused:
        return _service(
            key,
            title,
            Level.TIDAK_DIPASANG,
            f"Agent sedang dijeda, dan pekerjanya mati sejak {moment(seen)}.",
            "Nyalakan layanan worker sebelum jedanya dicabut.",
        )
    return _service(
        key,
        title,
        Level.GAWAT,
        _since(seen),
        "Nyalakan ulang layanan worker. Sampai itu, agent dan Video Otomatis tidak berjalan.",
    )


def _scheduler(facts: SystemFacts) -> Check:
    key, title = CheckKey.SCHEDULER, "Penjadwal"
    if _alive(facts.scheduler_seen, facts.now):
        return _service(key, title, Level.BAIK, "Hidup.")
    return _service(
        key,
        title,
        Level.GAWAT,
        _since(facts.scheduler_seen),
        "Nyalakan ulang layanan scheduler. Sampai itu, otomatisasi dan pemberitahuan alarm tidak berjalan.",
    )


def _media(facts: SystemFacts) -> list[Check]:
    worker, media = (CheckKey.MEDIA_WORKER, "Pekerja media"), facts.media
    scanner, sandbox = (CheckKey.SCANNER, "Pemindai virus"), (CheckKey.SANDBOX, "Ruang olah video")
    virus_list = (CheckKey.VIRUS_LIST, "Daftar virus")
    if media is None or not _alive(media.seen_at, facts.now):
        dead = _service(
            *worker,
            Level.GAWAT,
            _since(media.seen_at if media else None),
            "Nyalakan ulang layanan media-worker. Sampai itu, unggahan, render dan pemindaian menunggu.",
        )
        unknown = "Tidak diketahui, karena pekerja media mati."
        first = "Nyalakan pekerja media dulu."
        return [
            dead,
            *(_service(*name, Level.GAWAT, unknown, first, True) for name in (scanner, sandbox, virus_list)),
        ]
    return [
        _service(*worker, Level.BAIK, "Hidup."),
        _service(*scanner, Level.BAIK, "Menjawab.")
        if media.scanner
        else _service(
            *scanner,
            Level.GAWAT,
            "Tidak menjawab.",
            "Nyalakan ulang layanan clamav. Sampai itu, tidak ada unggahan yang selesai.",
        ),
        _service(*sandbox, Level.BAIK, "Menjawab.")
        if media.sandbox
        else _service(
            *sandbox,
            Level.GAWAT,
            "Tidak menjawab.",
            "Nyalakan ulang layanan media-sandbox. Sampai itu, unggahan dan render menunggu.",
        ),
        _virus_list(*virus_list, media, facts.now),
    ]


def _virus_list(key: CheckKey, title: str, media: MediaFacts, now: datetime) -> Check:
    if not media.scanner:
        return _service(
            key,
            title,
            Level.GAWAT,
            "Tidak diketahui, karena pemindai virus tidak menjawab.",
            "Nyalakan pemindai virus dulu.",
            True,
        )
    fix = "Pastikan server boleh menghubungi database.clamav.net (runbook SYSTEM_HEALTH bagian 2)."
    if media.virus_list_from is None:
        return _service(key, title, Level.PERHATIAN, "Umurnya tidak diketahui.", fix)
    age, summary = now - media.virus_list_from, f"Dibuat {moment(media.virus_list_from)}."
    if age <= VIRUS_LIST_OLD:
        return _service(key, title, Level.BAIK, summary)
    level = Level.GAWAT if age > VIRUS_LIST_TOO_OLD else Level.PERHATIAN
    return _service(key, title, level, f"Sudah {age.days} hari. {summary}", fix)


# ---------------------------------------------------------------------- work
def _ai_queue(facts: SystemFacts, worker: Check) -> Check:
    key, title, queue = CheckKey.AI_QUEUE, "Antrean AI", facts.ai_queue
    if facts.ai_paused and queue.waiting:
        summary = f"Agent sedang dijeda. {queue.waiting} pekerjaan menunggu sampai jedanya dicabut."
        return Check(key, Group.PEKERJAAN, title, Level.BAIK, summary)
    action = "Periksa Pekerja AI di atas. Kalau ia hidup, lihat lognya (runbook SYSTEM_HEALTH)."
    return _queue(key, title, queue, facts.now, action, worker.level is Level.GAWAT)


def _queue(
    key: CheckKey, title: str, queue: QueueFacts, now: datetime, action: str, behind: bool = False
) -> Check:
    """``behind``: a service above is dead, and this is what comes of it."""
    if queue.waiting_since is None:
        return Check(key, Group.PEKERJAAN, title, Level.BAIK, "Tidak ada yang menunggu.")
    summary = f"{queue.waiting} pekerjaan menunggu, yang tertua sejak {moment(queue.waiting_since)}."
    waited = now - queue.waiting_since
    if waited < WAITS_LONG:
        return Check(key, Group.PEKERJAAN, title, Level.BAIK, summary)
    level = Level.GAWAT if waited >= WAITS_TOO_LONG else Level.PERHATIAN
    return Check(key, Group.PEKERJAAN, title, level, summary, action, behind)


def _dead_jobs(facts: SystemFacts) -> Check:
    key, title = CheckKey.DEAD_JOBS, "Pekerjaan gagal total"
    ai, media = facts.ai_queue.dead, facts.media_queue.dead
    if ai + media == 0:
        return Check(key, Group.PEKERJAAN, title, Level.BAIK, "Tidak ada dalam 24 jam terakhir.")
    parts = [f"{count} {name}" for count, name in ((ai, "AI"), (media, "media")) if count]
    return Check(
        key,
        Group.PEKERJAAN,
        title,
        Level.PERHATIAN,
        f"{' dan '.join(parts)} dalam 24 jam terakhir.",
        "Buka tugas, aset atau video yang gagal dan minta ulang. Penyebabnya ada di log pekerjanya.",
    )


# ---------------------------------------------------------------------- data
def _disk(free: int) -> Check:
    key, title = CheckKey.DISK, "Ruang disk"
    summary = f"Sisa {free // 10**8 / 10:.1f} GB.".replace(".", ",", 1)
    if free >= DISK_LOW:
        return Check(key, Group.DATA, title, Level.BAIK, summary)
    return Check(
        key,
        Group.DATA,
        title,
        Level.GAWAT if free < DISK_TOO_LOW else Level.PERHATIAN,
        summary,
        "Perbesar disknya (runbook PRODUCTION); mengarsipkan aset tidak memberi ruang. Kalau penuh, tidak "
        "ada lagi yang bisa disimpan: pesanan, unggahan, maupun cadangan.",
    )


def _backup(key: CheckKey, title: str, made_at: datetime | None, facts: SystemFacts) -> Check:
    fix = (
        "Jalankan pencadangan sekarang, lalu cari tahu mengapa yang terjadwal tidak jalan "
        "(runbook BACKUP_RESTORE)."
    )
    if made_at is None:
        return Check(key, Group.DATA, title, Level.PERHATIAN, "Belum pernah dicadangkan.", fix)
    summary = f"Terakhir {moment(made_at)}."
    tried = Level.BAIK
    if key is CheckKey.BACKUP_DATABASE:
        said, tried = _drill(facts)
        summary = f"{summary} {said}"
    age = facts.now - made_at
    if age > BACKUP_OLD:
        serious = age > BACKUP_TOO_OLD or tried is Level.GAWAT
        return Check(key, Group.DATA, title, Level.GAWAT if serious else Level.PERHATIAN, summary, fix)
    if tried is not Level.BAIK:
        fix = (
            "Jalankan uji pulih, dan baca mengapa ia gagal (runbook BACKUP_RESTORE). Cadangan yang tidak "
            "bisa dipulihkan tidak menolong."
        )
        return Check(key, Group.DATA, title, tried, summary, fix)
    return Check(key, Group.DATA, title, Level.BAIK, summary)


def _drill(facts: SystemFacts) -> tuple[str, Level]:
    """When a restore was rehearsed for the last time, and what to think of it."""
    at = facts.restore_drill
    if at is None:
        return "Memulihkannya belum pernah dicoba.", Level.PERHATIAN
    age = facts.now - at
    level = Level.GAWAT if age > DRILL_TOO_OLD else Level.PERHATIAN if age > DRILL_OLD else Level.BAIK
    return f"Memulihkannya terakhir dicoba {moment(at)}.", level


def _verified(key: CheckKey, title: str, record: RecordFacts | None, now: datetime, good: str) -> Check:
    """A check of the night that found nothing wrong, or was not made for too long."""
    if record is not None and now - record.finished_at <= VERIFIED_FOR:
        return Check(key, Group.DATA, title, Level.BAIK, f"{good} Diperiksa {moment(record.finished_at)}.")
    return Check(
        key,
        Group.DATA,
        title,
        Level.PERHATIAN,
        "Belum pernah diperiksa." if record is None else f"Terakhir diperiksa {moment(record.finished_at)}.",
        "Pemeriksaannya berjalan sendiri setiap malam. Kalau besok masih begini, lihat log layanan api.",
    )


def _audit_chain(facts: SystemFacts) -> Check:
    key, title, record = CheckKey.AUDIT_CHAIN, "Catatan audit", facts.audit_chain
    if record is not None and not record.ok:
        return Check(
            key,
            Group.DATA,
            title,
            Level.GAWAT,
            (f"Catatan nomor {record.wrong} tidak cocok" if record.wrong else "Catatan yang terakhir hilang")
            + f": ada yang berubah di luar aplikasi. Diperiksa {moment(record.finished_at)}.",
            "Jangan hapus apa pun. Simpan cadangan yang ada dan ikuti runbook SYSTEM_HEALTH.",
        )
    return _verified(key, title, record, facts.now, f"{record.checked if record else 0} catatan utuh.")


def _kopi_stock(facts: SystemFacts) -> Check:
    key, title, record = CheckKey.KOPI_STOCK, "Stok Kopi", facts.kopi_stock
    if record is not None and not record.ok:
        return Check(
            key,
            Group.DATA,
            title,
            Level.GAWAT,
            f"{record.wrong} dari {record.checked} barang tidak cocok dengan catatan geraknya. "
            f"Diperiksa {moment(record.finished_at)}.",
            "Jangan betulkan dengan stock opname. Ikuti runbook KOPI_OPERATIONS (kopi-verify-stock).",
        )
    return _verified(key, title, record, facts.now, f"{record.checked if record else 0} barang cocok.")


# ---------------------------------------------------------------------- money and people
def _ai_budget(facts: SystemFacts) -> Check:
    key, title = CheckKey.AI_BUDGET, "Anggaran AI hari ini"
    summary = f"Terpakai US${facts.ai_spent:.2f} dari US${facts.ai_limit:.2f}."
    percent = facts.ai_spent * 100 / facts.ai_limit
    if percent < BUDGET_NEARLY:
        return Check(key, Group.KEAMANAN, title, Level.BAIK, summary)
    if percent < 100:
        fix = "Tunda yang tidak mendesak. Kalau habis, agent berhenti sampai besok."
        return Check(key, Group.KEAMANAN, title, Level.PERHATIAN, summary, fix)
    fix = "Agent berhenti sampai besok. Batasnya hanya diubah Owner, di pengaturan server."
    return Check(key, Group.KEAMANAN, title, Level.GAWAT, summary, fix)


def _refusals(facts: SystemFacts) -> Check:
    key, title = CheckKey.REFUSALS, "Penolakan izin"
    if facts.refusals < REFUSED_OFTEN:
        return Check(key, Group.KEAMANAN, title, Level.BAIK, "Tidak ada yang berkali-kali ditolak.")
    return Check(
        key,
        Group.KEAMANAN,
        title,
        Level.PERHATIAN,
        f"Satu orang ditolak {facts.refusals} kali dalam satu jam terakhir.",
        "Buka Audit Log dan lihat siapa. Tanyakan kepadanya; kalau bukan dia, cabut sesinya.",
    )


def _login(simulated: bool) -> Check:
    key, title = CheckKey.LOGIN, "Login"
    if not simulated:
        return Check(key, Group.KEAMANAN, title, Level.BAIK, "Memakai login sungguhan.")
    return Check(
        key,
        Group.KEAMANAN,
        title,
        Level.PERHATIAN,
        "Masih simulasi: siapa pun yang membuka alamat ini bisa masuk sebagai siapa pun.",
        "Jangan isi data sungguhan sebelum login sungguhan dipasang (runbook PRODUCTION).",
    )
