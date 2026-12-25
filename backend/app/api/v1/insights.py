"""The Owner's recommendations over the three units: list, snooze or dismiss, and the rule settings."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.insight_schemas import (
    DismissedOut,
    DismissIn,
    RecommendationListOut,
    RecommendationOut,
    RuleIn,
    RuleListOut,
    RuleOut,
)
from app.domains.insights.catalog import RULES
from app.domains.insights.service import RuleView

router = APIRouter(prefix="/insights", tags=["insights"])


@router.get("/recommendations", response_model=RecommendationListOut)
async def recommendations(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecommendationListOut:
    """What needs a person, computed now from the units' own records."""
    found = await services.insights.list(uow, principal)
    codes = {item.business_unit_id: RULES[item.rule].unit_code for item in found.items}
    return RecommendationListOut(
        items=[
            RecommendationOut(
                rule=item.rule,
                level=item.level,
                business_unit_id=item.business_unit_id,
                business_unit_code=codes[item.business_unit_id],
                subject_id=item.subject_id,
                title=item.title,
                detail=item.detail,
                amount=None if item.amount is None else f"{item.amount:.0f}",
                age_days=item.age_days,
                link=item.link,
            )
            for item in found.items
        ],
        truncated_unit_codes=[codes[unit] for unit in found.truncated_units],
    )


@router.post("/recommendations/dismiss", response_model=DismissedOut)
async def dismiss(
    body: DismissIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DismissedOut:
    """Hide one recommendation that is shown now, for every Owner, until ``until``."""
    until = await services.insights.dismiss(
        uow, principal, rule=body.rule, subject_id=body.subject_id, kind=body.kind, reason=body.reason
    )
    await uow.commit()
    return DismissedOut(until=until)


def _rule(view: RuleView) -> RuleOut:
    return RuleOut(
        rule=view.rule,
        business_unit_code=view.unit_code,
        level=view.level,
        enabled=view.enabled,
        threshold=view.threshold,
        default=view.default,
        minimum=view.minimum,
        maximum=view.maximum,
        version=view.version,
    )


@router.get("/rules", response_model=RuleListOut)
async def rules(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> RuleListOut:
    return RuleListOut(items=[_rule(view) for view in await services.insights.rules(uow, principal)])


@router.put("/rules", response_model=RuleOut)
async def set_rule(body: RuleIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> RuleOut:
    """Switch a rule on or off, or move its threshold inside the bounds."""
    view = await services.insights.set_rule(
        uow,
        principal,
        rule=body.rule,
        enabled=body.enabled,
        threshold=body.threshold,
        expected_version=body.version,
    )
    await uow.commit()
    return _rule(view)
