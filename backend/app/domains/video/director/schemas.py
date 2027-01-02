"""The answers that are flat enough for the provider to guarantee their shape. Drawings nest in themselves,
which such a schema cannot say; they are only checked by ``media_sandbox.scene``. Limits are not here either:
the provider does not support them, and ``plan`` and ``actions`` name them in words."""

from __future__ import annotations

from typing import Any, Final

_TEXT: Final = {"type": "string"}
_NUMBER: Final = {"type": "number"}
_WHOLE: Final = {"type": "integer"}
_NAMES: Final = {"type": "array", "items": _TEXT}


def _object(**properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _list(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": item}


def _or_none(item: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [item, {"type": "null"}]}


def _action(kind: str, /, **properties: Any) -> dict[str, Any]:
    return _object(action={"type": "string", "const": kind}, **properties)


PLAN_SCHEMA: Final = _object(
    title=_TEXT,
    palette=_list(_object(name=_TEXT, color=_TEXT)),
    symbols=_list(_object(id=_TEXT, description=_TEXT)),
    scenes=_list(_object(description=_TEXT, seconds=_NUMBER, uses=_NAMES)),
    omitted=_or_none(_TEXT),
)

CAPTION_SCHEMA: Final = _object(caption=_TEXT, hashtags=_NAMES)

REVIEW_SCHEMA: Final = _object(notes=_list(_object(scene=_WHOLE, note=_TEXT)))

REVISION_SCHEMA: Final = _object(
    actions=_list(
        {
            "anyOf": [
                _action("UBAH", scene=_WHOLE, description=_TEXT, change=_TEXT, uses=_NAMES),
                _action("TAMBAH", after=_WHOLE, description=_TEXT, seconds=_NUMBER, uses=_NAMES),
                _action("HAPUS", scene=_WHOLE),
                _action("PINDAH", scene=_WHOLE, after=_WHOLE),
                _action("UBAH_DURASI", scene=_WHOLE, seconds=_NUMBER),
                _action("UBAH_WARNA", name=_TEXT, color=_TEXT),
                _action(
                    "UBAH_SIMBOL",
                    symbol=_TEXT,
                    recolor=_list(_object(**{"from": _TEXT, "to": _TEXT})),
                    change=_or_none(_TEXT),
                ),
            ]
        }
    )
)
