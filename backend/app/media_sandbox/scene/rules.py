"""Rules that need more than one value of scene data: names that exist, how much is drawn, how deep and how
large the data is, which characters the fonts have, and that a stock video holds no text
(docs/phase-7/DESIGN.md section 5.4).

The result is a list of problems a person or the model can act on. A problem names the place and what is
wrong; it never repeats a text of the script."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from app.media_sandbox.scene.glyphs import DRAWABLE
from app.media_sandbox.scene.model import (
    Layer,
    LinearGradient,
    Particles,
    Purpose,
    RadialGradient,
    Repeat,
    SceneData,
    SceneDocument,
    Shape,
    Symbol,
    SymbolSet,
    SymbolUse,
    Text,
    canonical_json,
)

MAX_SCENE_BYTES: Final = 24 * 1024
MAX_SYMBOLS_BYTES: Final = 48 * 1024
MAX_SHAPES: Final = 400
MAX_TEXTS: Final = 8
MAX_PARTICLES: Final = 400
MAX_LAYER_LEVELS: Final = 5
MAX_SYMBOL_LEVELS: Final = 3
MAX_DRAWN: Final = 5_000
MAX_PROBLEMS: Final = 20


@dataclass(frozen=True, slots=True)
class Problem:
    code: str
    where: str
    detail: str


def problems_of(error: ValidationError) -> list[Problem]:
    """A validation error as problems: the place and the rule, without the refused value."""
    found: list[Problem] = []
    errors = error.errors(include_url=False, include_input=False)
    places = [item["loc"] for item in errors]
    for item in errors:
        # A list whose items are refused is reported as too short as well, which would send the reader astray.
        if item["type"] == "too_short" and any(
            len(place) > len(item["loc"]) and place[: len(item["loc"])] == item["loc"] for place in places
        ):
            continue
        if len(found) == MAX_PROBLEMS:
            break
        place = ""
        for part in item["loc"]:
            if isinstance(part, int):
                place += f"[{part}]"
            elif part not in _TAGS:
                place += f".{part}" if place else part
        message = item["msg"]
        if item["type"] == "union_tag_invalid":  # its message repeats the value
            message = f"the kind is one of {item['ctx']['expected_tags']}"
        found.append(Problem("SHAPE_INVALID", place[:200], message[:200]))
    return found


# What pydantic adds to a place to say which member of a union it tried.
_TAGS: Final = frozenset(
    {"number", "keys", "colour", "linear", "radial"}
    | {"rect", "ellipse", "path", "wave", "text", "symbol", "particles", "repeat"}
) - {"text", "symbol"}


# ---------------------------------------------------------------- walking
def _layers(layers: Sequence[Layer], where: str) -> Iterator[tuple[Layer, str, int]]:
    """Every layer with its place and its level."""
    pending = [(layer, f"{where}[{i}]", 1) for i, layer in reversed(list(enumerate(layers)))]
    while pending:
        layer, place, level = pending.pop()
        yield layer, place, level
        pending += [
            (child, f"{place}.layers[{i}]", level + 1) for i, child in reversed(list(enumerate(layer.layers)))
        ]


def _shapes(layer: Layer, place: str) -> Iterator[tuple[Shape, str]]:
    for index, shape in enumerate(layer.shapes):
        yield shape, f"{place}.shapes[{index}]"


def _uses(shape: Shape) -> str | None:
    """The symbol a shape draws."""
    if isinstance(shape, SymbolUse):
        return shape.id
    if isinstance(shape, Particles):
        return shape.symbol
    if isinstance(shape, Repeat) and isinstance(shape.of, SymbolUse):
        return shape.of.id
    return None


def _symbols_of(symbol: Symbol) -> set[str]:
    return {
        used
        for layer, place, _ in _layers(symbol.layers, "")
        for shape, _ in _shapes(layer, place)
        if (used := _uses(shape)) is not None
    }


def symbols_shown(scene: SceneData, symbols: Mapping[str, Symbol]) -> frozenset[str]:
    """The symbols a scene draws, those inside other symbols included."""
    pending = [
        used
        for layer, place, _ in _layers(scene.layers, "")
        for shape, _ in _shapes(layer, place)
        if (used := _uses(shape)) is not None
    ]
    shown: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in shown and name in symbols:
            shown.add(name)
            pending += _symbols_of(symbols[name])
    return frozenset(shown)


# ---------------------------------------------------------------- counting
@dataclass(frozen=True, slots=True)
class _Count:
    drawn: int = 0
    texts: int = 0


def _count(layers: Sequence[Layer], sizes: Mapping[str, _Count]) -> _Count:
    drawn = texts = 0
    for layer, place, _ in _layers(layers, ""):
        drawn += int(not layer.shapes)  # an empty layer takes its time too
        for shape, _ in _shapes(layer, place):
            used = _uses(shape)
            one = sizes.get(used, _Count(1)) if used is not None else _Count(1, int(isinstance(shape, Text)))
            copies = shape.count if isinstance(shape, Particles | Repeat) else 1
            drawn += copies * one.drawn
            texts += copies * one.texts
    return _Count(drawn, texts)


def _sizes(symbols: Mapping[str, Symbol]) -> dict[str, _Count]:
    """How much each symbol draws, symbols inside it included. Symbols in a cycle are left out."""
    sizes: dict[str, _Count] = {}
    waiting = dict(symbols)
    while waiting:
        ready = [name for name, symbol in waiting.items() if not _symbols_of(symbol) & waiting.keys()]
        if not ready:
            break
        for name in ready:
            sizes[name] = _count(waiting.pop(name).layers, sizes)
    return sizes


def drawn_shapes(scene: SceneData, symbols: Mapping[str, Symbol]) -> int:
    """How many shapes one frame of the scene draws, every copy and every symbol counted."""
    return _count(scene.layers, _sizes(symbols)).drawn


# ---------------------------------------------------------------- names, text, levels
class _Checker:
    def __init__(self, palette: Mapping[str, str], symbols: Mapping[str, Symbol], purpose: Purpose) -> None:
        self.palette = palette
        self.symbols = symbols
        self.purpose = purpose
        self.found: list[Problem] = []

    def add(self, code: str, where: str, detail: str) -> None:
        self.found.append(Problem(code, where, detail))

    def colour(self, value: str, where: str) -> None:
        name = value.split("/")[0]
        if not name.startswith("#") and name not in self.palette:
            self.add("NAME_UNKNOWN", where, f"the palette has no colour {name}")

    def paint(self, value: str | LinearGradient | RadialGradient | None, where: str) -> None:
        if value is None:
            return
        for colour in (value,) if isinstance(value, str) else dict.fromkeys(stop[1] for stop in value.stops):
            self.colour(colour, where)

    def shape(self, shape: Shape, where: str) -> None:
        if isinstance(shape, Repeat):
            self.shape(shape.of, f"{where}.of")
            return
        self.paint(getattr(shape, "fill", None), f"{where}.fill")
        stroke = getattr(shape, "stroke", None)
        if stroke is not None:
            self.paint(stroke.paint, f"{where}.stroke")
        used = _uses(shape)
        if used is not None:
            symbol = self.symbols.get(used)
            if symbol is None:
                self.add("NAME_UNKNOWN", where, f"there is no symbol {used}")
            elif isinstance(shape, SymbolUse) and shape.variant not in {None, *symbol.variants}:
                self.add("NAME_UNKNOWN", where, f"the symbol {used} has no variant {shape.variant}")
        if isinstance(shape, SymbolUse):
            for name, colour in shape.tint.items():
                self.colour(name, where)
                self.colour(colour, where)
        if isinstance(shape, Text):
            self.text(shape, where)

    def text(self, shape: Text, where: str) -> None:
        if self.purpose == "stock":
            self.add("TEXT_NOT_ALLOWED", where, "a stock video holds no text")
            return
        missing = sorted({character for character in shape.text if character not in DRAWABLE | {"\n"}})
        if missing:
            names = ", ".join(f"U+{ord(character):04X}" for character in missing[:5])
            self.add("GLYPH_MISSING", where, f"the fonts cannot draw {names}")

    def attachments(self, siblings: Sequence[Layer], where: str) -> None:
        free = {layer.name for layer in siblings if layer.name is not None and layer.attach is None}
        for index, layer in enumerate(siblings):
            if layer.attach is not None and layer.attach not in free:
                self.add(
                    "NAME_UNKNOWN",
                    f"{where}[{index}]",
                    f"attach needs a layer named {layer.attach} beside it that is not attached itself",
                )

    def layers(self, layers: Sequence[Layer], where: str) -> None:
        self.attachments(layers, where)
        deepest = shapes = particles = 0
        for layer, place, level in _layers(layers, where):
            deepest = max(deepest, level)
            self.attachments(layer.layers, f"{place}.layers")
            if layer.shadow is not None:
                self.colour(layer.shadow.color, f"{place}.shadow")
            for shape, spot in _shapes(layer, place):
                shapes += 1
                particles += shape.count if isinstance(shape, Particles) else 0
                self.shape(shape, spot)
        if deepest > MAX_LAYER_LEVELS:
            self.add("TOO_DEEP", where, f"layers nest at most {MAX_LAYER_LEVELS} levels")
        if shapes > MAX_SHAPES:
            self.add("TOO_MANY_SHAPES", where, f"{shapes} shapes, at most {MAX_SHAPES}")
        if particles > MAX_PARTICLES:
            self.add("TOO_MANY_PARTICLES", where, f"{particles} particles, at most {MAX_PARTICLES}")


def scene_problems(
    scene: SceneData, *, palette: Mapping[str, str], symbols: Mapping[str, Symbol], purpose: Purpose
) -> list[Problem]:
    """What is wrong with a scene that has the right shape. ``symbols`` are checked by ``symbol_problems``."""
    check = _Checker(palette, symbols, purpose)
    check.paint(scene.background, "background")
    check.layers(scene.layers, "layers")
    count = _count(scene.layers, _sizes(symbols))
    if count.drawn > MAX_DRAWN:
        check.add("TOO_MANY_DRAWN", "layers", f"{count.drawn} shapes per picture, at most {MAX_DRAWN}")
    if count.texts > MAX_TEXTS:
        check.add("TOO_MANY_TEXTS", "layers", f"{count.texts} texts, at most {MAX_TEXTS}")
    size = len(canonical_json(scene))
    if size > MAX_SCENE_BYTES:
        check.add("TOO_LARGE", "layers", f"{size} bytes, at most {MAX_SCENE_BYTES}")
    return check.found


def _levels(name: str, symbols: Mapping[str, Symbol], above: tuple[str, ...] = ()) -> int | None:
    """How many levels of symbols ``name`` has, itself included; None when it contains itself."""
    if name in above:
        return None
    deepest = 0
    for used in sorted(_symbols_of(symbols[name]) & symbols.keys()):
        levels = _levels(used, symbols, (*above, name))
        if levels is None:
            return None
        deepest = max(deepest, levels)
        if deepest >= MAX_SYMBOL_LEVELS:
            break
    return deepest + 1


def symbol_problems(
    symbols: Mapping[str, Symbol], *, palette: Mapping[str, str], purpose: Purpose
) -> list[Problem]:
    check = _Checker(palette, symbols, purpose)
    for name, symbol in symbols.items():
        where = f"symbols.{name}"
        check.layers(symbol.layers, f"{where}.layers")
        names = {layer.name for layer, _, _ in _layers(symbol.layers, "")}
        for variant, change in symbol.variants.items():
            for missing in dict.fromkeys(
                layer for layer in (*change.show, *change.hide) if layer not in names
            ):
                check.add("NAME_UNKNOWN", f"{where}.variants.{variant}", f"there is no layer named {missing}")
        levels = _levels(name, symbols)
        if levels is None:
            check.add("SYMBOL_CYCLE", where, "the symbol contains itself")
        elif levels > MAX_SYMBOL_LEVELS:
            check.add("TOO_DEEP", where, f"symbols nest at most {MAX_SYMBOL_LEVELS} levels")
    size = len(canonical_json(SymbolSet(symbols=dict(symbols))))
    if size > MAX_SYMBOLS_BYTES:
        check.add("TOO_LARGE", "symbols", f"{size} bytes, at most {MAX_SYMBOLS_BYTES}")
    return check.found


def document_problems(document: SceneDocument) -> list[Problem]:
    found = symbol_problems(document.symbols, palette=document.palette, purpose=document.purpose)
    for index, scene in enumerate(document.scenes):
        found += [
            Problem(problem.code, f"scenes[{index}].{problem.where}", problem.detail)
            for problem in scene_problems(
                scene.data, palette=document.palette, symbols=document.symbols, purpose=document.purpose
            )
        ]
    return found
