"""What the scheduler tells people, in their words, and whom (docs/phase-6/DESIGN.md section 5.4).

A trial tells only whoever switched it on. An active automation tells the Owners and those who may see the
work it is about. A suspension, a consent about to end and the budget are for every Owner. No text holds a
figure of the business: it links to the page that shows it to those who may see it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.notifications import NotificationKind, notify
from app.domains.automations.registry import AutomationSpec
from app.domains.automations.stages import CONSENT_LASTS, Stage
from app.domains.automations.states import Reason
from app.domains.clients.numbering import JAKARTA
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.policy import RoleCode
from app.domains.identity.principal import Actor
from app.domains.identity.sessions import active_business_unit_ids, load_grants_of_active_users
from app.domains.insights.catalog import COMPANY
from app.domains.insights.rules import short_date
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE

AUTOMATIONS_LINK = "/agents/automations"
_DAYS = CONSENT_LASTS.days
_UNIT_NAMES: Mapping[str, str] = MappingProxyType(
    {
        STOCK_UNIT_CODE: "Stock video",
        CLIENT_UNIT_CODE: "Layanan klien",
        KOPI_UNIT_CODE: "Kopi",
        COMPANY: "Bersama",
    }
)
_WHY_SUSPENDED: Mapping[Reason, str] = MappingProxyType(
    {
        Reason.ACTIVATOR_NOT_AUTHORIZED: "Orang yang menyalakannya tidak lagi punya izin yang dibutuhkan.",
        Reason.APPROVAL_EXPIRED: f"Izin {_DAYS} hari sudah habis.",
        Reason.EVALUATION_REQUIRED: "Model AI yang dipakai sekarang belum lulus evaluasi.",
        Reason.POLICY_VIOLATION: "Model mengusulkan sesuatu di luar yang diizinkan. Usulan itu ditolak.",
        Reason.REPEATED_FAILURES: "Tiga kali berturut-turut gagal.",
        Reason.LOW_USE: "Kurang dari 30 % dari 10 draf terakhir yang dinilai dipakai.",
    }
)


@dataclass(frozen=True)
class Notice:
    kind: NotificationKind
    title: str
    body: str
    link_path: str


def day_closed(stage: Stage, day: date) -> Notice:
    return _result(
        stage,
        f"Ringkasan Kopi {short_date(day)} siap",
        "Hari itu sudah ditutup. Buka laporannya untuk membaca dan menyalin ringkasan.",
        f"/kopi/reports/{day.isoformat()}",
    )


def ideas_ready(stage: Stage, drafts: int, task_id: uuid.UUID) -> Notice:
    return _result(
        stage,
        f"{drafts} ide stock menunggu dinilai",
        "Tandai setiap ide sebagai dipakai atau tidak dipakai.",
        f"/tasks/{task_id}",
    )


def _result(stage: Stage, title: str, body: str, link_path: str) -> Notice:
    return Notice(NotificationKind.AUTOMATION_RESULT, in_stage(stage, title), body, link_path)


def in_stage(stage: Stage, title: str) -> str:
    return f"Uji coba: {title}" if stage is Stage.TRIAL else title


def morning(stage: Stage, counts: Mapping[str, int], truncated: Sequence[str]) -> Notice:
    """``counts`` by unit code; a unit in ``truncated`` has more than were counted."""

    def number(count: int, more: bool) -> str:
        return f"{count}+" if more else str(count)

    parts = [
        f"{name} {number(counts[code], code in truncated)}"
        for code, name in _UNIT_NAMES.items()
        if counts.get(code)
    ]
    total = number(sum(counts.values()), bool(truncated))
    return Notice(
        NotificationKind.INSIGHTS_DAILY,
        in_stage(stage, f"{total} rekomendasi pagi ini"),
        " · ".join(parts),
        "/insights",
    )


def suspended(spec: AutomationSpec, reason: Reason) -> Notice:
    then = (
        "Perpanjang izinnya untuk melanjutkan di tahap yang sama."
        if reason is Reason.APPROVAL_EXPIRED
        else "Menyalakannya lagi dimulai dari uji coba."
    )
    return Notice(
        NotificationKind.AUTOMATION_SUSPENDED,
        f"Otomatisasi ditangguhkan: {spec.name}",
        f"{_WHY_SUSPENDED[reason]} {then}",
        AUTOMATIONS_LINK,
    )


def consent_ends(spec: AutomationSpec, valid_until: datetime) -> Notice:
    return Notice(
        NotificationKind.AUTOMATION_SUSPENDED,
        f"Izin otomatisasi hampir habis: {spec.name}",
        f"Berlaku sampai {short_date(valid_until.astimezone(JAKARTA).date())}. Tanpa perpanjangan, "
        "otomatisasi ini ditangguhkan.",
        AUTOMATIONS_LINK,
    )


def budget_nearly_spent(spent: Decimal, limit: Decimal, percent: int) -> Notice:
    return Notice(
        NotificationKind.BUDGET_WARNING,
        f"Biaya AI hari ini sudah melewati {percent} % budget",
        f"Terpakai US${spent:.2f} dari US${limit:.2f}. Bila habis, agent berhenti sampai besok.",
        "/agents",
    )


# ---------------------------------------------------------------------- whom
async def owners(session: AsyncSession) -> list[uuid.UUID]:
    return [actor.user_id for actor in await _people(session) if _is_owner(actor)]


async def audience(
    session: AsyncSession, spec: AutomationSpec, stage: Stage, *, activator: uuid.UUID, unit_id: uuid.UUID
) -> list[uuid.UUID]:
    if stage is Stage.TRIAL:
        return [activator]
    return [
        actor.user_id
        for actor in await _people(session)
        if _is_owner(actor)
        or (spec.audience is not None and actor.can_in_business_unit(spec.audience, unit_id))
    ]


async def _people(session: AsyncSession) -> list[Actor]:
    units = await active_business_unit_ids(session)
    return [
        Actor(user_id, grants, units)
        for user_id, grants in (await load_grants_of_active_users(session)).items()
    ]


def _is_owner(actor: Actor) -> bool:
    return actor.holds_global_role(RoleCode.OWNER)


async def tell(
    session: AsyncSession,
    notice: Notice,
    recipients: Sequence[uuid.UUID],
    *,
    unit_id: uuid.UUID,
    now: datetime,
) -> None:
    await notify(
        session,
        business_unit_id=unit_id,
        recipients=recipients,
        kind=notice.kind,
        title=notice.title,
        body=notice.body,
        link_path=notice.link_path,
        now=now,
    )
