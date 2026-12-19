"""Creative Studio rules that need no database: briefs validated in the domain whoever wrote them (the API,
and from Task 10 an agent's tool arguments, which are model output), and the ``assets.read`` check of the
selection, which no current role can fail (every role with ``creative.read`` also has ``assets.read``)."""

from __future__ import annotations

import unicodedata
import uuid
from typing import Any

import pytest
from app.core.errors import PermissionDenied, ValidationFailed
from app.domains.creative.briefs import BriefContent, validate_brief
from app.domains.creative.projects import ProjectService
from app.domains.identity.policy import Permission
from app.infrastructure.models import CreativeProject

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


def _content(**changes: Any) -> BriefContent:
    values: dict[str, Any] = {
        "objective": "Memperkenalkan kedai baru.",
        "audience": "Pekerja kantor",
        "key_messages": ("Kopi lokal",),
        "target_duration_seconds": 30,
        "profile": "landscape_1080p",
        "style_notes": None,
    }
    values.update(changes)
    return BriefContent(**values)


def _errors(content: BriefContent) -> list[tuple[str, str]]:
    with pytest.raises(ValidationFailed) as error:
        validate_brief(content)
    return [(e.field, e.code) for e in error.value.field_errors or []]


def test_a_valid_brief_comes_back_trimmed_and_composed() -> None:
    decomposed = unicodedata.normalize("NFD", "Kafé")
    cleaned = validate_brief(
        _content(
            objective="  Tujuan\r\nbaris dua  ",
            audience=f" {decomposed} ",
            key_messages=("  Satu ", decomposed),
            style_notes="   ",
        )
    )

    assert cleaned == _content(
        objective="Tujuan\nbaris dua", audience="Kafé", key_messages=("Satu", "Kafé"), style_notes=None
    )


def test_every_problem_is_reported_at_once() -> None:
    content = _content(
        objective="  ",
        audience="dua\nbaris",
        key_messages=("ok",) * 6,
        target_duration_seconds=181,
        profile="landscape_4k",
        style_notes="x" * 1001,
    )

    assert _errors(content) == [
        ("objective", "too_short"),
        ("audience", "control_characters"),
        ("key_messages", "too_long"),
        ("target_duration_seconds", "out_of_range"),
        ("profile", "unsupported"),
        ("style_notes", "too_long"),
    ]


def test_each_key_message_is_one_short_line() -> None:
    content = _content(key_messages=("ok", "x" * 201, "Kopi " + BIDI + "lokal", "  ", "a\tb"))

    assert _errors(content) == [
        ("key_messages.1", "too_long"),
        ("key_messages.2", "bidi_control_characters"),
        ("key_messages.3", "too_short"),
        ("key_messages.4", "control_characters"),
    ]
    assert _errors(_content(key_messages=())) == [("key_messages", "too_short")]


@pytest.mark.parametrize(
    ("seconds", "accepted"), [(4, False), (5, True), (180, True), (181, False), (True, False)]
)
def test_the_target_duration_is_five_to_one_hundred_eighty_seconds(seconds: int, accepted: bool) -> None:
    if accepted:
        assert validate_brief(_content(target_duration_seconds=seconds)).target_duration_seconds == seconds
    else:
        assert _errors(_content(target_duration_seconds=seconds)) == [
            ("target_duration_seconds", "out_of_range")
        ]


# ---------------------------------------------------------------------- selection needs assets.read
class _Principal:
    """Reads and edits creative work in one unit, but has no ``assets.read``."""

    user_id = uuid.uuid4()

    def __init__(self, unit: uuid.UUID) -> None:
        self.unit = unit
        self.permissions = {Permission.CREATIVE_READ, Permission.CREATIVE_EDIT}

    def business_units_with(self, permission: Permission) -> frozenset[uuid.UUID]:
        return frozenset({self.unit}) if permission in self.permissions else frozenset()

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool:
        return permission in self.permissions and business_unit_id == self.unit


class _Authorizer:
    def __init__(self) -> None:
        self.denied: list[tuple[str, Permission]] = []

    async def units_for(
        self, principal: _Principal, permission: Permission, requested: uuid.UUID | None, *, action: str
    ) -> frozenset[uuid.UUID]:
        return principal.business_units_with(permission)

    async def deny(
        self, principal: _Principal, *, action: str, permission: Permission, error: Exception, **_: Any
    ) -> Exception:
        self.denied.append((action, permission))
        return error


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value


class _Session:
    """Answers the project lookup; nothing else may reach the database."""

    def __init__(self, project: CreativeProject) -> None:
        self.project = project
        self.statements = 0

    async def execute(self, statement: object) -> _Result:
        self.statements += 1
        return _Result(self.project)


class _Uow:
    def __init__(self, session: _Session) -> None:
        self.session = session


@pytest.mark.parametrize(
    ("method", "action"),
    [("list_assets", "creative.project.asset.list"), ("select_asset", "creative.project.asset.select")],
)
async def test_the_selection_needs_assets_read_in_the_projects_unit(method: str, action: str) -> None:
    unit = uuid.uuid4()
    project = CreativeProject(id=uuid.uuid4(), business_unit_id=unit, status="DRAFT")
    authorizer, session = _Authorizer(), _Session(project)
    unused: Any = None
    service = ProjectService(authorizer=authorizer, clock=unused, asset_library=unused)  # type: ignore[arg-type]
    args = (project.id, uuid.uuid4()) if method == "select_asset" else (project.id,)

    with pytest.raises(PermissionDenied):
        await getattr(service, method)(_Uow(session), _Principal(unit), *args)

    assert authorizer.denied == [(action, Permission.ASSETS_READ)]
    assert session.statements == 1  # the project lookup, and nothing after the denial
