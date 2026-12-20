"""Marketplace rule sets: the current one per platform, and every shipped version by name, so a submission
keeps the rules it was checked against after a newer version ships."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from app.domains.stock.rules.adobe_stock import ADOBE_STOCK_2026_12_19
from app.domains.stock.rules.base import PlatformKey, RuleSet
from app.domains.stock.rules.shutterstock import SHUTTERSTOCK_2026_12_19

_SHIPPED: tuple[RuleSet, ...] = (ADOBE_STOCK_2026_12_19, SHUTTERSTOCK_2026_12_19)
_BY_VERSION: Mapping[tuple[PlatformKey, str], RuleSet] = MappingProxyType(
    {(rules.platform_key, rules.version): rules for rules in _SHIPPED}
)
RULE_SETS: Mapping[PlatformKey, RuleSet] = MappingProxyType(
    {
        PlatformKey.ADOBE_STOCK: ADOBE_STOCK_2026_12_19,
        PlatformKey.SHUTTERSTOCK: SHUTTERSTOCK_2026_12_19,
    }
)


class UnknownRuleSet(LookupError):
    pass


def rule_set(key: PlatformKey | str, version: str) -> RuleSet:
    try:
        return _BY_VERSION[(PlatformKey(key), version)]
    except (KeyError, ValueError):
        raise UnknownRuleSet(f"{key} {version}") from None


__all__ = ["RULE_SETS", "PlatformKey", "RuleSet", "UnknownRuleSet", "rule_set"]
