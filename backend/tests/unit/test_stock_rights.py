"""The rights gate of a stock item (docs/phase-3/DESIGN.md section 5.5), as a table of the facts it reads."""

from __future__ import annotations

import pytest
from app.domains.stock.rights import AssetRights, GateFacts, Origin, RightsBlock, gate


def _asset(source: str = "OWN", rights: str = "CONFIRMED", *, archived: bool = False) -> AssetRights:
    return AssetRights(source=source, rights_status=rights, archived=archived)


def _upload(asset: AssetRights | None) -> GateFacts:
    return GateFacts(origin=Origin.UPLOAD, asset=asset, decision=None, inputs=())


def _generated(asset: AssetRights | None) -> GateFacts:
    return GateFacts(origin=Origin.GENERATED, asset=asset, decision=None, inputs=())


def _render(
    *inputs: AssetRights | None, decision: str | None = "APPROVE", output: AssetRights | None = None
) -> GateFacts:
    return GateFacts(
        origin=Origin.RENDER,
        asset=output or _asset("RENDERED", "UNCONFIRMED"),
        decision=decision,
        inputs=tuple(inputs),
    )


@pytest.mark.parametrize("source", ["OWN", "AI_GENERATED"])
def test_an_upload_of_own_or_generated_material_with_confirmed_rights_passes(source: str) -> None:
    assert gate(_upload(_asset(source))) == []


@pytest.mark.parametrize("source", ["LICENSED", "CLIENT_PROVIDED"])
def test_licensed_and_client_material_is_never_sold_as_stock(source: str) -> None:
    assert gate(_upload(_asset(source))) == [RightsBlock.SOURCE_NOT_ALLOWED]


@pytest.mark.parametrize("rights", ["UNCONFIRMED", "REVOKED"])
def test_rights_must_be_confirmed_now(rights: str) -> None:
    assert gate(_upload(_asset(rights=rights))) == [RightsBlock.RIGHTS_NOT_CONFIRMED]


def test_a_generated_clip_is_held_to_the_rules_of_an_upload() -> None:
    assert gate(_generated(_asset("AI_GENERATED"))) == []
    assert gate(_generated(_asset("AI_GENERATED", "UNCONFIRMED"))) == [RightsBlock.RIGHTS_NOT_CONFIRMED]
    assert gate(_generated(_asset("AI_GENERATED", archived=True))) == [RightsBlock.ASSET_ARCHIVED]
    assert gate(_generated(None)) == gate(_upload(None))


def test_an_archived_asset_is_blocked() -> None:
    assert gate(_upload(_asset(archived=True))) == [RightsBlock.ASSET_ARCHIVED]


def test_every_block_that_applies_is_named_in_a_fixed_order() -> None:
    assert gate(_upload(_asset("LICENSED", "REVOKED", archived=True))) == [
        RightsBlock.SOURCE_NOT_ALLOWED,
        RightsBlock.RIGHTS_NOT_CONFIRMED,
        RightsBlock.ASSET_ARCHIVED,
    ]


def test_an_unreadable_asset_fails_closed() -> None:
    assert gate(_upload(None)) == [
        RightsBlock.SOURCE_NOT_ALLOWED,
        RightsBlock.RIGHTS_NOT_CONFIRMED,
        RightsBlock.ASSET_ARCHIVED,
    ]


def test_an_approved_render_of_cleared_inputs_passes_whatever_its_own_rights() -> None:
    assert gate(_render(_asset("OWN"), _asset("AI_GENERATED"))) == []


def test_a_render_with_one_licensed_input_is_blocked() -> None:
    assert gate(_render(_asset("OWN"), _asset("LICENSED"))) == [RightsBlock.INPUT_SOURCE_NOT_ALLOWED]


@pytest.mark.parametrize("rights", ["UNCONFIRMED", "REVOKED"])
def test_a_render_input_whose_rights_are_not_confirmed_now_is_blocked(rights: str) -> None:
    assert gate(_render(_asset("OWN"), _asset("OWN", rights))) == [RightsBlock.INPUT_RIGHTS_NOT_CONFIRMED]


@pytest.mark.parametrize("decision", ["REQUEST_CHANGES", None])
def test_a_render_needs_an_approving_last_review_decision(decision: str | None) -> None:
    assert gate(_render(_asset(), decision=decision)) == [RightsBlock.VERSION_NOT_APPROVED]


def test_a_render_without_inputs_fails_closed() -> None:
    assert gate(_render()) == [RightsBlock.INPUT_RIGHTS_NOT_CONFIRMED]


def test_a_render_with_a_final_video_that_is_not_for_sale_is_blocked() -> None:
    final = AssetRights(source="AI_GENERATED", rights_status="CONFIRMED", archived=False, for_sale=False)
    assert gate(_render(final)) == [RightsBlock.INPUT_SOURCE_NOT_ALLOWED]


def test_an_unreadable_render_input_fails_closed() -> None:
    assert gate(_render(_asset(), None)) == [
        RightsBlock.INPUT_SOURCE_NOT_ALLOWED,
        RightsBlock.INPUT_RIGHTS_NOT_CONFIRMED,
    ]


def test_an_archived_render_output_is_blocked() -> None:
    archived = _asset("RENDERED", "UNCONFIRMED", archived=True)
    assert gate(_render(_asset(), output=archived)) == [RightsBlock.ASSET_ARCHIVED]


def test_a_render_lists_every_block_in_a_fixed_order() -> None:
    archived = _asset("RENDERED", "UNCONFIRMED", archived=True)
    facts = _render(_asset("CLIENT_PROVIDED", "REVOKED"), decision="REQUEST_CHANGES", output=archived)
    assert gate(facts) == [
        RightsBlock.ASSET_ARCHIVED,
        RightsBlock.VERSION_NOT_APPROVED,
        RightsBlock.INPUT_SOURCE_NOT_ALLOWED,
        RightsBlock.INPUT_RIGHTS_NOT_CONFIRMED,
    ]
