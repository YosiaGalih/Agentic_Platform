"""Compares the shape of a hand-written evaluation case with a snapshot the application froze.

A case is only evidence about the agent when the model is shown what a real run shows it, so its snapshot has
the same keys, nested alike, with the same kinds of values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def differences(real: Any, case: Any, path: str = "snapshot") -> list[str]:
    """Where ``case`` is shaped unlike ``real``. A null or an empty list says nothing about its shape."""
    if real is None or case is None:
        return []
    if isinstance(real, Mapping) and isinstance(case, Mapping):
        found = [f"{path}.{key}: only in the real snapshot" for key in sorted(real.keys() - case.keys())]
        found += [f"{path}.{key}: only in the case" for key in sorted(case.keys() - real.keys())]
        for key in sorted(real.keys() & case.keys()):
            found += differences(real[key], case[key], f"{path}.{key}")
        return found
    if isinstance(real, list) and isinstance(case, list):
        if not real or not case:
            return []
        return [
            problem
            for index, entry in enumerate(case)
            for problem in differences(_counterpart(real, entry), entry, f"{path}[{index}]")
        ]
    if type(real) is not type(case):
        return [f"{path}: {type(real).__name__} in the real snapshot, {type(case).__name__} in the case"]
    return []


def _counterpart(real: list[Any], entry: Any) -> Any:
    """The real entry to compare with: the one with the same ``key`` where entries have one (each marketplace
    has limits of its own, and one that is not in the real snapshot says nothing), else the first."""
    if isinstance(entry, Mapping) and "key" in entry:
        return next((other for other in real if other.get("key") == entry["key"]), None)
    return real[0]


def cases_unlike(real: Mapping[str, Any], suite: str) -> list[str]:
    """Every difference between ``real`` and the cases of ``suite``."""
    from app.domains.agents.evals.cases import SUITES

    return [
        f"{suite}/{case.key}: {problem}"
        for case in SUITES[suite]
        for problem in differences(dict(real), dict(case.snapshot))
    ]
