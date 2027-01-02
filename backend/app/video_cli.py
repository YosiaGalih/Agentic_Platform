"""Automatic video from a terminal: ``python -m app.cli video ...`` (docs/phase-7/DESIGN.md section 17, M1).

The same service, permissions, limits and audit as the screens that come later; only the person is named
instead of signed in. A terminal knows no second factor, so nobody acts as Owner or Administrator here (their
roles need one): a Stock Operator is who this is for. Every command that got as far as a person leaves
``system.acted_as_user`` in the audit log, with the same request id as what the person then did.

A script is read from a file or from standard input, so it is in no list of commands, and is never printed."""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Services
from app.core.config import Settings
from app.core.errors import AppError
from app.core.request_context import request_id_var
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal, SessionInfo, effective_grants
from app.domains.identity.sessions import active_business_unit_ids, load_grants
from app.domains.stock.units import STOCK_UNIT_CODE
from app.domains.video import limits
from app.domains.video.projects import FORMATS, NewRevision, NewVideo
from app.domains.video.status import VersionStatus
from app.infrastructure.models import BusinessUnit, User, VideoVersion
from app.media_sandbox.scene.model import MAX_VIDEO_SECONDS, MIN_VIDEO_SECONDS

# Longer files are not read: they are refused for their length whatever follows.
_MAX_SCRIPT_BYTES: Final = limits.MAX_SCRIPT * 8

type Report = dict[str, object]
type Act = Callable[[Services, UnitOfWork, Principal, argparse.Namespace], Awaitable[Report]]


class Refused(Exception):
    """What was asked cannot be done, for a reason that is not the service's."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    formats = sorted({name for names in FORMATS.values() for name in names})

    create = _command(sub, "create", "a new video from a script")
    create.add_argument("--purpose", required=True, choices=[purpose.lower() for purpose in FORMATS])
    create.add_argument("--format", required=True, choices=formats)
    create.add_argument("--seconds", type=int, help=f"{MIN_VIDEO_SECONDS} to {MAX_VIDEO_SECONDS}")
    create.add_argument("--script-file", required=True, help="a UTF-8 text file, or - for standard input")
    _with_limit(create)

    revise = _command(sub, "revise", "a new version of a finished one", of="version")
    revise.add_argument("--text", required=True, help="what should be different")
    revise.add_argument("--scene", type=int, help="the number of the scene it is about")
    _with_limit(revise)

    _command(sub, "show", "how far a video is, what it cost and where to watch it", of="project")
    _command(sub, "cancel", "stop making a version", of="version")
    _with_limit(_command(sub, "retry", "go on with a version that stopped", of="version"))


def _command(sub: Any, name: str, what: str, *, of: str | None = None) -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = sub.add_parser(name, help=what)
    if of is not None:
        parser.add_argument("id", type=uuid.UUID, metavar=of.upper())
    parser.add_argument("--as", dest="person", required=True, metavar="EMAIL", help="whose request it is")
    return parser


def _with_limit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--limit-usd",
        type=_usd,
        metavar="USD",
        help="what this version may cost, up to the limit per video (more: the Owner, on the screen)",
    )


def _usd(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("not an amount") from exc


async def run(args: argparse.Namespace, settings: Settings) -> tuple[int, Report]:
    """The exit code and what to print."""
    command = f"video {args.action}"
    services = Services.build(settings)
    token = request_id_var.set(f"cli-{uuid.uuid4().hex}")
    try:
        report = await _acting(services, args, command)
    except Refused as exc:
        return 1, {"command": command, "ok": False, "reason": exc.reason}
    except AppError as exc:
        refusal: Report = {"command": command, "ok": False, "reason": exc.code, "message": exc.message}
        if exc.field_errors:
            refusal["fields"] = {error.field: error.code for error in exc.field_errors}
        return 1, refusal
    finally:
        request_id_var.reset(token)
        await services.aclose()
    return 0, {"command": command, "ok": True, **report}


async def _acting(services: Services, args: argparse.Namespace, command: str) -> Report:
    async with services.database.session() as session:
        person = await _person(services, session, args.person, command)
    async with services.database.session(person.rls_context()) as session:
        uow = UnitOfWork(session, services.audit)
        uow.record(_acted_as(person.user_id, command, Outcome.SUCCESS))
        report = await _ACTS[args.action](services, uow, person, args)
        await uow.commit()
        return report


async def _person(services: Services, session: AsyncSession, email: str, command: str) -> Principal:
    """The named person with what they may do without a second factor."""
    user = (
        await session.execute(select(User).where(func.lower(User.email) == email.strip().lower()))
    ).scalar_one_or_none()
    if user is None:
        raise Refused("USER_NOT_ACTIVE")
    if user.status != "ACTIVE":
        await services.audit.record_independent(
            _acted_as(user.id, command, Outcome.DENIED, reason="user_not_active")
        )
        raise Refused("USER_NOT_ACTIVE")
    now = services.clock.now()
    until = now + timedelta(minutes=5)
    return Principal(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        # Of this command only: it is in no table, and the audit log shows it beside ``system.acted_as_user``.
        session=SessionInfo(uuid.uuid4(), now, now, until, until, auth_time=now, mfa_authenticated=False),
        grants=effective_grants(await load_grants(session, user.id), mfa_authenticated=False),
        active_business_unit_ids=await active_business_unit_ids(session),
    )


def _acted_as(user_id: uuid.UUID, command: str, outcome: Outcome, *, reason: str | None = None) -> AuditEvent:
    return AuditEvent(
        action="system.acted_as_user",
        resource_type="user",
        resource_id=str(user_id),
        outcome=outcome,
        actor_type=ActorType.SYSTEM,
        reason_code=reason,
        metadata={"command": command},
    )


# ---------------------------------------------------------------- the commands
async def _create(services: Services, uow: UnitOfWork, person: Principal, args: argparse.Namespace) -> Report:
    unit = await uow.session.scalar(select(BusinessUnit.id).where(BusinessUnit.code == STOCK_UNIT_CODE))
    if unit is None:
        raise Refused("STOCK_UNIT_MISSING")
    new = NewVideo(
        business_unit_id=unit,
        script=_script(args.script_file),
        purpose=args.purpose.upper(),
        format=args.format,
        seconds=args.seconds,
    )
    started = await services.videos.create(uow, person, new, _key(), limit=args.limit_usd)
    return {"project": started.project_id, "version": started.version_id}


async def _revise(services: Services, uow: UnitOfWork, person: Principal, args: argparse.Namespace) -> Report:
    # RLS and the service decide what this person may see; the project is only looked up here.
    project = await uow.session.scalar(select(VideoVersion.project_id).where(VideoVersion.id == args.id))
    new = NewRevision(base_version_id=args.id, text=args.text, scene=args.scene)
    started = await services.videos.revise(
        uow, person, project or uuid.uuid4(), new, _key(), limit=args.limit_usd
    )
    return {"project": started.project_id, "version": started.version_id}


async def _show(services: Services, uow: UnitOfWork, person: Principal, args: argparse.Namespace) -> Report:
    detail = await services.videos.get(uow, person, args.id)
    ready = next((one for one in detail.versions if one.status == VersionStatus.READY), None)
    watch: Mapping[str, object] | None = None
    if ready is not None:
        watch = {
            "version": ready.number,
            **asdict(await services.videos.watch_url(uow, person, ready.id)),
        }
    shown = asdict(detail)
    del shown["script"]
    return {**shown, "watch": watch}


async def _cancel(services: Services, uow: UnitOfWork, person: Principal, args: argparse.Namespace) -> Report:
    await services.videos.cancel(uow, person, args.id)
    return {"version": args.id}


async def _retry(services: Services, uow: UnitOfWork, person: Principal, args: argparse.Namespace) -> Report:
    await services.videos.retry(uow, person, args.id, limit=args.limit_usd)
    return {"version": args.id}


_ACTS: Final[Mapping[str, Act]] = {
    "create": _create,
    "revise": _revise,
    "show": _show,
    "cancel": _cancel,
    "retry": _retry,
}


def _key() -> str:
    """Running a command again is a new request, as typing it again says."""
    return f"cli-{uuid.uuid4()}"


def _script(source: str) -> str:
    try:
        if source == "-":
            raw = sys.stdin.buffer.read(_MAX_SCRIPT_BYTES)
        else:
            with Path(source).open("rb") as handle:
                raw = handle.read(_MAX_SCRIPT_BYTES)
        # A file that was cut may end in the middle of a letter; its length refuses it anyway.
        text = raw.decode("utf-8-sig", errors="ignore" if len(raw) == _MAX_SCRIPT_BYTES else "strict")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused("SCRIPT_UNREADABLE") from exc
    if "\x00" in text:
        raise Refused("SCRIPT_UNREADABLE")
    return text
