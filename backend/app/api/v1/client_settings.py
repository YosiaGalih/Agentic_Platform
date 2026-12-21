"""Versioned rate cards and document profiles of the Client Services unit (docs/phase-4/DESIGN.md sections
5.2, 7, 9 and 11). Activation needs a step-up (401 ``STEP_UP_REQUIRED``)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    DocumentProfileCreate,
    DocumentProfileOut,
    DocumentProfilePageOut,
    RateCardContent,
    RateCardCreate,
    RateCardItemOut,
    RateCardOut,
    RateCardPageOut,
    RateCardUpdate,
    SettingsStatusName,
    VersionedCommand,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.pricing import parse_rupiah, rupiah_text
from app.domains.clients.profile import ProfileIn, ProfileView
from app.domains.clients.rate_card import RateCardIn, RateCardItemIn, RateCardView

rate_cards = APIRouter(prefix="/client-rate-cards", tags=["clients"])
profiles = APIRouter(prefix="/client-document-profiles", tags=["clients"])


def _person(user_id: uuid.UUID | None, name: str | None) -> UserRef | None:
    return None if user_id is None else UserRef(id=user_id, display_name=name or "")


# ---------------------------------------------------------------------- rate cards
def rate_card_out(card: RateCardView) -> RateCardOut:
    return RateCardOut(
        id=card.id,
        business_unit_id=card.business_unit_id,
        version_number=card.version_number,
        status=card.status,
        max_discount_percent=card.max_discount_percent,
        default_dp_percent=card.default_dp_percent,
        items=[
            RateCardItemOut(
                id=item.id,
                position=item.position,
                code=item.code,
                kind=item.kind,
                name=item.name,
                description=item.description,
                unit_price=rupiah_text(item.unit_price),
                currency_code="IDR",
                unit=item.unit,
                base_duration_s=item.base_duration_s,
                revision_allowance=item.revision_allowance,
                creates_video=item.creates_video,
            )
            for item in card.items
        ],
        created_by=UserRef(id=card.created_by_id, display_name=card.created_by_name),
        activated_by=_person(card.activated_by_id, card.activated_by_name),
        activated_at=card.activated_at,
        retired_at=card.retired_at,
        created_at=card.created_at,
        updated_at=card.updated_at,
        version=card.version,
    )


def _content(body: RateCardContent) -> RateCardIn:
    return RateCardIn(
        max_discount_percent=body.max_discount_percent,
        default_dp_percent=body.default_dp_percent,
        items=[
            RateCardItemIn(
                code=item.code,
                kind=item.kind,
                name=item.name,
                description=item.description,
                unit_price=parse_rupiah(item.unit_price),
                unit=item.unit,
                base_duration_s=item.base_duration_s,
                revision_allowance=item.revision_allowance,
                creates_video=item.creates_video,
            )
            for item in body.items
        ],
    )


@rate_cards.get("", response_model=RateCardPageOut)
async def list_rate_cards(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: SettingsStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> RateCardPageOut:
    """Newest version first. Pass ``business_unit_id`` to page one unit's versions."""
    page = await services.client_rate_cards.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return RateCardPageOut(items=[rate_card_out(card) for card in page.items], next_cursor=page.next_cursor)


@rate_cards.post("", status_code=201, response_model=RateCardOut)
async def create_rate_card(
    body: RateCardCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RateCardOut:
    """A new DRAFT version (Owner). 409 ``NOT_A_CLIENT_UNIT`` outside the Client Services unit."""
    card = await services.client_rate_cards.create_draft(
        uow, principal, body.business_unit_id, _content(body)
    )
    await uow.commit()
    return rate_card_out(card)


@rate_cards.get("/{card_id}", response_model=RateCardOut)
async def get_rate_card(
    card_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RateCardOut:
    return rate_card_out(await services.client_rate_cards.get(uow, principal, card_id))


@rate_cards.put("/{card_id}", response_model=RateCardOut)
async def replace_rate_card(
    card_id: uuid.UUID, body: RateCardUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RateCardOut:
    """Replace a DRAFT whole. 409: ``RATE_CARD_LOCKED`` once activated, ``VERSION_CONFLICT`` when stale."""
    card = await services.client_rate_cards.update_draft(
        uow, principal, card_id, expected_version=body.expected_version, content=_content(body)
    )
    await uow.commit()
    return rate_card_out(card)


@rate_cards.post("/{card_id}/activate", response_model=RateCardOut)
async def activate_rate_card(
    card_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RateCardOut:
    """Activate a DRAFT and retire the active version (Owner, step-up)."""
    card = await services.client_rate_cards.activate(
        uow, principal, card_id, expected_version=body.expected_version
    )
    await uow.commit()
    return rate_card_out(card)


# ---------------------------------------------------------------------- document profiles
def profile_out(profile: ProfileView) -> DocumentProfileOut:
    return DocumentProfileOut(
        id=profile.id,
        business_unit_id=profile.business_unit_id,
        version_number=profile.version_number,
        status=profile.status,
        business_name=profile.business_name,
        address=profile.address,
        phone=profile.phone,
        email=profile.email,
        npwp=profile.npwp,
        bank_name=profile.bank_name,
        bank_account_number=profile.bank_account_number,
        bank_account_holder=profile.bank_account_holder,
        created_by=UserRef(id=profile.created_by_id, display_name=profile.created_by_name),
        activated_by=_person(profile.activated_by_id, profile.activated_by_name),
        activated_at=profile.activated_at,
        retired_at=profile.retired_at,
        created_at=profile.created_at,
        version=profile.version,
    )


@profiles.get("", response_model=DocumentProfilePageOut)
async def list_document_profiles(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: SettingsStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> DocumentProfilePageOut:
    """Newest version first. Pass ``business_unit_id`` to page one unit's versions."""
    page = await services.client_profiles.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return DocumentProfilePageOut(items=[profile_out(p) for p in page.items], next_cursor=page.next_cursor)


@profiles.post("", status_code=201, response_model=DocumentProfileOut)
async def create_document_profile(
    body: DocumentProfileCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DocumentProfileOut:
    """A new DRAFT version (Owner); a correction is another draft. 409 ``NOT_A_CLIENT_UNIT``."""
    profile = await services.client_profiles.create_draft(
        uow,
        principal,
        body.business_unit_id,
        ProfileIn(
            business_name=body.business_name,
            address=body.address,
            phone=body.phone,
            email=body.email,
            npwp=body.npwp,
            bank_name=body.bank_name,
            bank_account_number=body.bank_account_number,
            bank_account_holder=body.bank_account_holder,
        ),
    )
    await uow.commit()
    return profile_out(profile)


@profiles.post("/{profile_id}/activate", response_model=DocumentProfileOut)
async def activate_document_profile(
    profile_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DocumentProfileOut:
    """Activate a DRAFT and retire the active version (Owner, step-up). 409 ``RATE_CARD_LOCKED`` otherwise."""
    profile = await services.client_profiles.activate(
        uow, principal, profile_id, expected_version=body.expected_version
    )
    await uow.commit()
    return profile_out(profile)
