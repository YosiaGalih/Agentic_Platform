"""Draws typed scenes with Skia (docs/phase-7/DESIGN.md section 5.4, ADR-026).

``Painter`` turns a checked ``SceneDocument`` into pictures. It calls a fixed set of drawing functions with
the numbers, colours and paths of the data; nothing in the data can name a function, a file or an address.
Everything is drawn in memory, and time comes only from the frame number, so frames can be drawn in any order
and in several processes.

Blur and shadow are what makes a picture slow. They are drawn at a half to an eighth of the size, only over
the area they touch, and scaled up; the shadow comes from a flat copy of the layer without the effects inside
it."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

import skia

from app.media_sandbox.scene import lettering, placement
from app.media_sandbox.scene.gradient import Colour, gradient
from app.media_sandbox.scene.model import (
    SIZES,
    Ellipse,
    EllipseGeometry,
    Follow,
    Layer,
    LinearGradient,
    Particles,
    PathGeometry,
    PathShape,
    RadialGradient,
    Rect,
    RectGeometry,
    Repeat,
    SceneDocument,
    Shadow,
    Shape,
    Symbol,
    SymbolUse,
    Text,
    Wave,
    WaveGeometry,
)
from app.media_sandbox.scene.motion import ease, swing, value_at
from app.media_sandbox.scene.path import Command, parse_path
from app.media_sandbox.scene.rules import document_problems
from app.media_sandbox.scene.timeline import Shown, at, timeline

SIMULATION_MARK: Final = "SIMULASI"

_BLENDS: Final = {
    "normal": skia.BlendMode.kSrcOver,
    "multiply": skia.BlendMode.kMultiply,
    "screen": skia.BlendMode.kScreen,
    "overlay": skia.BlendMode.kOverlay,
    "add": skia.BlendMode.kPlus,
    "soft_light": skia.BlendMode.kSoftLight,
}
_LINEAR: Final = skia.SamplingOptions(skia.FilterMode.kLinear)
_SMALLER: Final = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)
_INVISIBLE: Final = 0.003
_SMALL_BLUR_AREA: Final = 60_000  # square pixels: below this, blurring in place is the faster way
_WAVE_POINTS: Final = 40

type Geometry = RectGeometry | EllipseGeometry | PathGeometry | WaveGeometry
type Drawn = Rect | Ellipse | PathShape | Wave


class TooSlow(Exception):
    """A picture was given up; ``picture`` is what was drawn of it."""

    def __init__(self, picture: Picture) -> None:
        self.picture = picture
        super().__init__("the picture takes too long to draw")


class _OutOfTime(Exception):
    pass


class Picture:
    """A finished picture."""

    def __init__(self, image: skia.Image) -> None:
        self.image = image
        self._pixels: bytes | None = None

    @property
    def size(self) -> tuple[int, int]:
        return self.image.width(), self.image.height()

    def pixels(self) -> bytes:
        """Rows from the top; four bytes per pixel: blue, green, red, opacity."""
        if self._pixels is None:
            self._pixels = self.image.tobytes()
        return self._pixels

    def at(self, x: int, y: int) -> tuple[int, int, int]:
        start = (y * self.image.width() + x) * 4
        blue, green, red = self.pixels()[start : start + 3]
        return red, green, blue

    def small(self, width: int, height: int, box: tuple[float, float, float, float] | None = None) -> Picture:
        """The picture, or a box of it, with every pixel the average of what it covers."""
        surface = _surface(width, height)
        source = skia.Rect.MakeLTRB(*box) if box else skia.Rect.MakeWH(*self.size)
        target = skia.Rect.MakeWH(width, height)
        surface.getCanvas().drawImageRect(self.image, source, target, _SMALLER)
        return Picture(surface.makeImageSnapshot())


@dataclass(frozen=True, slots=True)
class DrawnText:
    where: str
    box: tuple[float, float, float, float]  # left, top, right, bottom in the picture, once it has appeared
    size: float
    colour: tuple[int, int, int]
    opacity: float
    settled: bool
    in_symbol: bool = False  # a sign on something, not a caption


@dataclass(frozen=True, slots=True)
class _Look:
    """What a shape takes over from what it is in."""

    t: float
    opacity: float = 1.0
    tint: Mapping[str, Colour] = field(default_factory=dict)
    shown: frozenset[str] = frozenset()  # by the variant of the symbol
    hidden: frozenset[str] = frozenset()
    flat: bool = False  # only the outline matters: for shadows
    texts: bool = True

    def shows(self, layer: Layer) -> bool:
        if layer.name in self.shown:
            return True
        return not layer.hidden and layer.name not in self.hidden


def _never() -> bool:
    return False


def _surface(width: int, height: int) -> skia.Surface:
    surface = skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(width, height))
    if surface is None:
        raise MemoryError("no memory for a picture")
    return surface


def _scale_of(matrix: skia.Matrix) -> float:
    turned = matrix.getScaleX() * matrix.getScaleY() - matrix.getSkewX() * matrix.getSkewY()
    return math.sqrt(abs(turned))


def _joined(rects: Sequence[skia.Rect]) -> skia.Rect:
    found = skia.Rect.MakeEmpty()
    for rect in rects:
        found.join(rect)  # leaves empty ones out
    return found


def _outline(commands: Sequence[Command]) -> skia.Path:
    path = skia.Path()
    for kind, *values in commands:
        match kind:
            case "M":
                path.moveTo(*values)
            case "L":
                path.lineTo(*values)
            case "C":
                path.cubicTo(*values)
            case "Q":
                path.quadTo(*values)
            case "A":
                rx, ry, turn, large, sweep, x, y = values
                size = skia.Path.ArcSize.kLarge_ArcSize if large else skia.Path.ArcSize.kSmall_ArcSize
                way = skia.PathDirection.kCW if sweep else skia.PathDirection.kCCW
                path.arcTo(rx, ry, turn, size, way, x, y)
            case _:
                path.close()
    return path


class Painter:
    def __init__(self, document: SceneDocument) -> None:
        problems = document_problems(document)
        if problems:
            raise ValueError(f"the document breaks a rule: {problems[0].code} at {problems[0].where}")
        self.document = document
        self.size = SIZES[document.format]
        self.timeline = timeline(document.scenes)
        self._palette = {name: _rgb(colour) for name, colour in document.palette.items()}
        self._surface = _surface(*self.size)
        # The data never changes, so what is made from it is kept: for the whole video, or for one moment.
        self._always: dict[tuple[object, ...], object] = {}
        self._now: dict[tuple[int, float, str], object] = {}
        self._backgrounds: dict[int, skia.Image] = {}
        self._out_of_time: Callable[[], bool] = _never

    @property
    def frame_count(self) -> int:
        return self.timeline.frame_count

    # ------------------------------------------------------------ pictures
    def frame(self, index: int) -> bytes:
        """Frame ``index`` of the video as rows of blue, green, red and opacity."""
        return self.picture(index).pixels()

    def picture(self, index: int) -> Picture:
        canvas = self._fresh()
        for shown in at(self.timeline, index):
            self._entering(canvas, shown)
        return self._finished(canvas)

    def still(
        self,
        scene: int,
        t: float,
        *,
        texts: bool = True,
        layers: bool = True,
        out_of_time: Callable[[], bool] | None = None,
    ) -> Picture:
        """One scene alone at its own time ``t``, optionally without its texts or with its background only.
        ``out_of_time`` is asked before every shape; the picture then ends in ``TooSlow``."""
        canvas = self._fresh()
        self._out_of_time = out_of_time or _never
        try:
            self._scene(canvas, scene, _Look(t, texts=texts), layers=layers)
        except _OutOfTime:
            canvas.restoreToCount(1)
            canvas.resetMatrix()
            raise TooSlow(self._finished(canvas)) from None
        finally:
            self._out_of_time = _never
        return self._finished(canvas)

    def _go_on(self) -> None:
        if self._out_of_time():
            raise _OutOfTime

    def _fresh(self) -> skia.Canvas:
        self._now.clear()
        canvas = self._surface.getCanvas()
        canvas.restoreToCount(1)
        canvas.resetMatrix()
        canvas.clear(skia.ColorBLACK)
        return canvas

    def _finished(self, canvas: skia.Canvas) -> Picture:
        if self.document.simulated:
            self._mark(canvas)
        return Picture(self._surface.makeImageSnapshot())

    def _mark(self, canvas: skia.Canvas) -> None:
        """Says in the picture itself that the scenes come from the free simulator."""
        width = self.size[0]
        size = 30.0
        words = lettering.lay_out(
            Text(
                type="text",
                text=SIMULATION_MARK,
                x=width / 2,
                y=80,
                size=size,
                font="sans-bold",
                fill="#FFFFFF",
            ),
            width,
        )
        left, _, right, _ = words.box
        box = skia.Rect.MakeLTRB(left - 24, 80 - size - 14, right + 24, 80 + 24)
        canvas.drawRoundRect(box, 34, 34, skia.Paint(AntiAlias=True, Color4f=skia.Color4f(0, 0, 0, 0.6)))
        paint = skia.Paint(AntiAlias=True, Color4f=skia.Color4f(1, 1, 1, 1))
        for part in words.parts:
            canvas.drawString(part.text, part.x, part.y, words.font, paint)

    def _entering(self, canvas: skia.Canvas, shown: Shown) -> None:
        width, height = self.size
        u = shown.progress
        canvas.save()
        match shown.kind:
            case "fade":
                canvas.saveLayer(None, skia.Paint(Alphaf=u))
            case "slide_up":
                canvas.translate(0, (1 - u) * height)
            case "slide_left":
                canvas.translate((1 - u) * width, 0)
            case "circle":
                hole = skia.Path()
                hole.addCircle(width / 2, height / 2, u * math.hypot(width, height) / 2 + 1)
                canvas.clipPath(hole, True)
            case "wipe":
                canvas.clipRect(skia.Rect.MakeWH(width * u, height))
            case _:
                pass
        self._scene(canvas, shown.scene, _Look(shown.t))
        canvas.restoreToCount(1)

    def _scene(self, canvas: skia.Canvas, index: int, look: _Look, *, layers: bool = True) -> None:
        width, height = self.size
        scene = self.document.scenes[index].data
        canvas.save()
        canvas.clipRect(skia.Rect.MakeWH(width, height))
        canvas.drawImage(self._background(index), 0, 0)
        if layers:
            canvas.concat(self._camera(index, look.t))
            self._layers(canvas, scene.layers, look)
        canvas.restore()

    def _background(self, index: int) -> skia.Image:
        """The background of a scene never moves, so it is painted once. Two are kept, for a transition."""
        if index not in self._backgrounds:
            surface = _surface(*self.size)
            surface.getCanvas().clear(skia.ColorBLACK)
            surface.getCanvas().drawPaint(self._paint(self.document.scenes[index].data.background, _Look(0)))
            while len(self._backgrounds) > 1:
                self._backgrounds.pop(min(self._backgrounds, key=lambda kept: abs(kept - index) != 1))
            self._backgrounds[index] = surface.makeImageSnapshot()
        return self._backgrounds[index]

    def _camera(self, index: int, t: float) -> skia.Matrix:
        width, height = self.size
        camera = self.document.scenes[index].data.camera
        zoom = value_at(camera.zoom, t)
        matrix = skia.Matrix.Translate(width / 2, height / 2)
        matrix.preScale(zoom, zoom)
        matrix.preTranslate(-width / 2 - value_at(camera.x, t), -height / 2 - value_at(camera.y, t))
        return matrix

    # ------------------------------------------------------------ colour
    def _colour(self, value: str, tint: Mapping[str, Colour]) -> Colour:
        name, _, opacity = value.partition("/")
        red, green, blue, alpha = tint.get(name) or self._palette.get(name) or _rgb(name)
        return red, green, blue, alpha * float(opacity) if opacity else alpha

    def _paint(self, value: str | LinearGradient | RadialGradient, look: _Look) -> skia.Paint:
        paint = skia.Paint(AntiAlias=True)
        if isinstance(value, str):
            red, green, blue, alpha = self._colour(value, look.tint)
            paint.setColor4f(skia.Color4f(red, green, blue, alpha * look.opacity))
            return paint
        colours = tuple(self._colour(colour, look.tint) for _, colour in value.stops)
        paint.setShader(self._kept(value, lambda: gradient(value, colours), colours))
        paint.setAlphaf(look.opacity)
        paint.setDither(True)
        return paint

    # ------------------------------------------------------------ outlines
    def _kept[Made](self, item: object, make: Callable[[], Made], *more: object) -> Made:
        key = (id(item), *more)
        if key not in self._always:
            self._always[key] = make()
        return self._always[key]  # type: ignore[return-value]

    def _path(self, shape: Geometry, t: float) -> skia.Path:
        if isinstance(shape, RectGeometry | EllipseGeometry) or (isinstance(shape, PathGeometry) and shape.d):
            return self._kept(shape, lambda: _still_outline(shape))
        key = (id(shape), t, "path")
        if key not in self._now:
            self._now[key] = self._morphed(shape, t) if isinstance(shape, PathGeometry) else _wave(shape, t)
        return self._now[key]

    def _morphed(self, shape: PathGeometry, t: float) -> skia.Path:
        keys = shape.morph or ()
        drawings = self._kept(shape, lambda: [parse_path(key.d) for key in keys])
        after = next((index for index, key in enumerate(keys) if t < key.t), len(keys))
        if after in (0, len(keys)):
            return _outline(drawings[0 if after == 0 else -1])
        start, end = keys[after - 1], keys[after]
        share = ease(end.ease, (t - start.t) / (end.t - start.t))
        mixed: list[Command] = []
        for old, new in zip(drawings[after - 1], drawings[after], strict=True):
            (kind, *before), (_, *to) = old, new
            numbers = [a + (b - a) * share for a, b in zip(before, to, strict=True)]
            if kind == "A":
                numbers[3:5] = to[3:5]  # the flags of an arc are yes or no
            mixed.append((kind, *numbers))
        return _outline(mixed)

    # ------------------------------------------------------------ where a layer is
    def _own_matrix(self, layer: Layer, t: float) -> skia.Matrix:
        anim, wiggle = layer.anim, layer.wiggle

        def value(name: str, fixed: float) -> float:
            moving = getattr(anim, name, None) if anim else None
            return fixed if moving is None else value_at(moving, t)

        def shake(name: str) -> float:
            found = getattr(wiggle, name) if wiggle else None
            return swing(found.amount, found.rate, found.phase, t) if found else 0.0

        x, y = value("x", layer.x) + shake("x"), value("y", layer.y) + shake("y")
        turn = value("rotate", layer.rotate) + shake("rotate")
        if layer.follow is not None:
            along_x, along_y, along_turn = self._followed(layer.follow, t)
            x, y, turn = x + along_x, y + along_y, turn + along_turn
        scale = value("scale", layer.scale) + shake("scale")
        matrix = skia.Matrix.Translate(x + layer.pivot[0], y + layer.pivot[1])
        matrix.preRotate(turn)
        matrix.preScale(scale * value("scale_x", layer.scale_x), scale * value("scale_y", layer.scale_y))
        matrix.preTranslate(-layer.pivot[0], -layer.pivot[1])
        return matrix

    def _followed(self, follow: Follow, t: float) -> tuple[float, float, float]:
        measure = self._kept(follow, lambda: skia.PathMeasure(_outline(parse_path(follow.d)), False))
        found = measure.getPosTan(min(1.0, max(0.0, value_at(follow.at, t))) * measure.getLength())
        if found is None:  # an outline without length
            return 0.0, 0.0, 0.0
        place, direction = found
        turn = math.degrees(math.atan2(direction.y(), direction.x())) if follow.turn else 0.0
        return place.x(), place.y(), turn

    def _matrix(self, layer: Layer, siblings: Sequence[Layer], t: float) -> skia.Matrix:
        own = self._own_matrix(layer, t)
        if layer.attach is None:
            return own
        target = next(other for other in siblings if other.name == layer.attach and other.attach is None)
        return skia.Matrix.Concat(self._own_matrix(target, t), own)

    # ------------------------------------------------------------ how far a layer reaches
    def _reach(self, layer: Layer, t: float) -> skia.Rect:
        """A rectangle, in the space of the layer, around all it draws. Rather too large than too small."""
        key = (id(layer), t, "reach")
        if key not in self._now:
            found = [self._shape_reach(shape, t) for shape in layer.shapes]
            found += [self._outer_reach(child, layer.layers, t) for child in layer.layers]
            self._now[key] = _joined(found)
        return self._now[key]

    def _outer_reach(self, layer: Layer, siblings: Sequence[Layer], t: float) -> skia.Rect:
        """The same around a layer in the space it is in, its effects included."""
        matrix = self._matrix(layer, siblings, t)
        inner = self._reach(layer, t)
        if inner.isEmpty():
            return inner
        more = layer.blur * 3
        if layer.shadow is not None:
            more += layer.shadow.blur * 3 + max(abs(layer.shadow.dx), abs(layer.shadow.dy))
        more *= _scale_of(matrix)
        return matrix.mapRect(inner).makeOutset(more, more)

    def _symbol_reach(self, symbol: Symbol, t: float) -> skia.Rect:
        return _joined([self._outer_reach(layer, symbol.layers, t) for layer in symbol.layers])

    def _shape_reach(self, shape: Shape, t: float) -> skia.Rect:
        if isinstance(shape, Text):
            words = self._kept(shape, lambda: lettering.lay_out(shape, self.size[0]))
            return skia.Rect.MakeLTRB(*words.box).makeOutset(shape.size, shape.size * 1.5)
        if isinstance(shape, SymbolUse):
            inner = self._symbol_reach(self.document.symbols[shape.id], max(0.0, t - shape.start))
            return self._use_matrix(shape, t).mapRect(inner)
        if isinstance(shape, Particles):
            around = shape.size[1] / 2 + shape.blur * 3
            if shape.symbol is not None:
                one = self._symbol_reach(self.document.symbols[shape.symbol], t)
                far = max(abs(side) for side in (one.left(), one.top(), one.right(), one.bottom()))
                around = far * 1.5 * shape.size[1] / 100
            return skia.Rect.MakeLTRB(*placement.reach(shape)).makeOutset(around, around)
        if isinstance(shape, Repeat):
            one = self._shape_reach(shape.of, t)
            return _joined([_copy_matrix(copy).mapRect(one) for copy in self._copies(shape)])
        more = shape.blur * 3 + (shape.stroke.width if shape.stroke else 0) + 2
        return self._path(shape, t).getBounds().makeOutset(more, more)

    def _copies(self, shape: Repeat) -> tuple[placement.Copy, ...]:
        return self._kept(shape, lambda: placement.copies(shape))

    @staticmethod
    def _use_matrix(shape: SymbolUse, t: float) -> skia.Matrix:
        matrix = skia.Matrix.Translate(shape.x, shape.y)
        matrix.preRotate(value_at(shape.rotate, t))
        scale = value_at(shape.scale, t)
        matrix.preScale(-scale if shape.flip else scale, scale)
        return matrix

    # ------------------------------------------------------------ layers
    def _layers(self, canvas: skia.Canvas, layers: Sequence[Layer], look: _Look) -> None:
        for layer in layers:
            if look.shows(layer):
                self._layer(canvas, layer, layers, look)

    def _layer(self, canvas: skia.Canvas, layer: Layer, siblings: Sequence[Layer], look: _Look) -> None:
        moving = layer.anim.opacity if layer.anim else None
        opacity = look.opacity * (layer.opacity if moving is None else value_at(moving, look.t))
        opacity = min(1.0, opacity)
        if opacity <= _INVISIBLE:
            return
        self._go_on()
        canvas.save()
        canvas.concat(self._matrix(layer, siblings, look.t))
        if layer.shadow is not None and not look.flat:
            self._shadow(canvas, layer, layer.shadow, replace(look, opacity=opacity))
        blend = _BLENDS[layer.blend]
        whole = replace(look, opacity=1.0)
        if layer.blur and not look.flat:
            self._soft(
                canvas,
                layer.blur,
                self._reach(layer, look.t),
                lambda target: self._content(target, layer, whole),
                skia.Paint(Alphaf=opacity, BlendMode=blend),
            )
        elif layer.blend != "normal" or (opacity < 1 and len(layer.shapes) + len(layer.layers) > 1):
            # Drawn as one picture first, so that shapes behind each other do not show through.
            canvas.saveLayer(self._reach(layer, look.t), skia.Paint(Alphaf=opacity, BlendMode=blend))
            self._content(canvas, layer, whole)
            canvas.restore()
        else:
            self._content(canvas, layer, replace(look, opacity=opacity))
        canvas.restore()

    def _content(self, canvas: skia.Canvas, layer: Layer, look: _Look) -> None:
        canvas.save()
        if layer.clip is not None:
            canvas.clipPath(self._path(layer.clip, look.t), True)
        for shape in layer.shapes:
            self._shape(canvas, shape, look)
        self._layers(canvas, layer.layers, look)
        canvas.restore()

    def _shadow(self, canvas: skia.Canvas, layer: Layer, shadow: Shadow, look: _Look) -> None:
        red, green, blue, alpha = self._colour(shadow.color, look.tint)
        colour = skia.Color4f(red, green, blue, alpha * look.opacity)
        paint = skia.Paint(ColorFilter=skia.ColorFilters.Blend(colour.toColor(), skia.BlendMode.kSrcIn))
        paint.setBlendMode(_BLENDS[layer.blend])
        flat = replace(look, opacity=1.0, flat=True)
        self._soft(
            canvas,
            shadow.blur,
            self._reach(layer, look.t),
            lambda target: self._content(target, layer, flat),
            paint,
            (shadow.dx, shadow.dy),
        )

    def _soft(
        self,
        canvas: skia.Canvas,
        blur: float,
        reach: skia.Rect,
        body: Callable[[skia.Canvas], None],
        paint: skia.Paint,
        offset: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Draw ``body`` blurred. ``offset`` moves it in the picture, however the layer is turned."""
        matrix = canvas.getTotalMatrix()
        scale = _scale_of(matrix)
        # Wider than the picture it is an even mist, and only costs memory.
        sigma = min(blur * scale, max(self.size))
        shrink = 1 if sigma < 2.5 else 2 if sigma < 6 else 4 if sigma < 20 else 8
        dx, dy = offset[0] * scale, offset[1] * scale
        margin = 3 * sigma + 2
        # Only what lands in the picture, and only as far as the layer reaches.
        seen = skia.Rect.Make(canvas.getDeviceClipBounds()).makeOffset(-dx, -dy).makeOutset(margin, margin)
        if not seen.intersect(matrix.mapRect(reach).makeOutset(margin, margin)):
            return
        left, top = math.floor(seen.left()), math.floor(seen.top())
        width = math.ceil((seen.right() - left) / shrink) + 1
        height = math.ceil((seen.bottom() - top) / shrink) + 1
        sharp = _surface(width, height)
        target = sharp.getCanvas()
        target.scale(1 / shrink, 1 / shrink)
        target.translate(-left, -top)
        target.concat(matrix)
        body(target)
        image = sharp.makeImageSnapshot()
        if sigma > 0:
            blurred = _surface(width, height)
            softener = skia.Paint(ImageFilter=skia.ImageFilters.Blur(sigma / shrink, sigma / shrink))
            blurred.getCanvas().drawImage(image, 0, 0, skia.SamplingOptions(), softener)
            image = blurred.makeImageSnapshot()
        canvas.save()
        canvas.setMatrix(skia.Matrix())
        canvas.translate(left + dx, top + dy)
        canvas.scale(shrink, shrink)
        canvas.drawImage(image, 0, 0, _LINEAR, paint)
        canvas.restore()

    # ------------------------------------------------------------ shapes
    def _shape(self, canvas: skia.Canvas, shape: Shape, look: _Look) -> None:
        if isinstance(shape, Repeat):
            for copy in self._copies(shape):
                canvas.save()
                canvas.concat(_copy_matrix(copy))
                self._shape(canvas, shape.of, look)
                canvas.restore()
            return
        opacity = min(1.0, look.opacity * value_at(shape.opacity, look.t))
        if opacity <= _INVISIBLE:
            return
        self._go_on()
        look = replace(look, opacity=opacity)
        if isinstance(shape, Text):
            if look.texts:
                words = self._kept(shape, lambda: lettering.lay_out(shape, self.size[0]))
                lettering.write(canvas, shape, words, look.t, self._paint(shape.fill, look))
        elif isinstance(shape, SymbolUse):
            canvas.save()
            canvas.concat(self._use_matrix(shape, look.t))
            self._symbol(canvas, self.document.symbols[shape.id], self._inside(shape, look))
            canvas.restore()
        elif isinstance(shape, Particles):
            self._particles(canvas, shape, look)
        else:
            self._drawn(canvas, shape, look)

    def _inside(self, shape: SymbolUse, look: _Look) -> _Look:
        variant = self.document.symbols[shape.id].variants[shape.variant] if shape.variant else None
        return replace(
            look,
            t=max(0.0, look.t - shape.start),
            tint={
                **look.tint,
                **{name: self._colour(value, look.tint) for name, value in shape.tint.items()},
            },
            shown=frozenset(variant.show if variant else ()),
            hidden=frozenset(variant.hide if variant else ()),
        )

    def _symbol(self, canvas: skia.Canvas, symbol: Symbol, look: _Look) -> None:
        if look.opacity < 1 and len(symbol.layers) > 1:
            canvas.saveLayer(self._symbol_reach(symbol, look.t), skia.Paint(Alphaf=look.opacity))
            self._layers(canvas, symbol.layers, replace(look, opacity=1.0))
            canvas.restore()
        else:
            self._layers(canvas, symbol.layers, look)

    def _particles(self, canvas: skia.Canvas, group: Particles, look: _Look) -> None:
        made = self._kept(group, lambda: placement.grains(group))
        for speck in placement.specks(group, made, look.t):
            self._go_on()
            one = replace(look, opacity=look.opacity * speck.opacity)
            canvas.save()
            canvas.translate(speck.x, speck.y)
            if group.symbol is not None:
                canvas.rotate(speck.rotate)
                canvas.scale(speck.size / 100, speck.size / 100)
                plain = replace(one, shown=frozenset(), hidden=frozenset())
                self._symbol(canvas, self.document.symbols[group.symbol], plain)
            elif group.fill is not None:
                paint = self._paint(group.fill, one)
                if group.blur and not look.flat:
                    paint.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, group.blur))
                canvas.drawCircle(0, 0, speck.size / 2, paint)
            canvas.restore()

    def _drawn(self, canvas: skia.Canvas, shape: Drawn, look: _Look) -> None:
        path = self._path(shape, look.t)
        paints: list[skia.Paint] = []
        if shape.fill is not None:
            paints.append(self._paint(shape.fill, look))
        if shape.stroke is not None:
            line = self._line(shape, look)
            if line is not None:
                paints.append(line)

        def body(target: skia.Canvas) -> None:
            for paint in paints:
                target.drawPath(path, paint)

        if shape.blur and not look.flat:
            reach = self._shape_reach(shape, look.t)
            area = canvas.getTotalMatrix().mapRect(reach)
            if area.width() * area.height() > _SMALL_BLUR_AREA:
                self._soft(canvas, shape.blur, reach, body, skia.Paint())
                return
            for paint in paints:
                paint.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, shape.blur))
        body(canvas)

    def _line(self, shape: Drawn, look: _Look) -> skia.Paint | None:
        """The paint of an outline; None while nothing of it is drawn yet."""
        stroke = shape.stroke
        if stroke is None:
            return None
        paint = self._paint(stroke.paint, look)
        paint.setStyle(skia.Paint.kStroke_Style)
        paint.setStrokeWidth(stroke.width)
        paint.setStrokeCap(skia.Paint.kRound_Cap)
        paint.setStrokeJoin(skia.Paint.kRound_Join)
        effect: skia.PathEffect | None = None
        if shape.draw is not None:
            share = min(1.0, max(0.0, value_at(shape.draw, look.t)))
            if share <= 0:
                return None
            if share < 1:
                effect = skia.TrimPathEffect.Make(0, share)
        if stroke.dash is not None:
            paint.setStrokeCap(skia.Paint.kButt_Cap)
            dashes = skia.DashPathEffect.Make(list(stroke.dash), 0)
            effect = skia.PathEffect.MakeCompose(dashes, effect) if effect is not None else dashes
        if effect is not None:
            paint.setPathEffect(effect)
        return paint

    # ------------------------------------------------------------ texts
    def texts(self, scene: int, t: float) -> list[DrawnText]:
        """The texts of a scene at ``t`` with their place in the picture. Draws nothing."""
        self._now.clear()
        found: list[DrawnText] = []
        data = self.document.scenes[scene].data
        self._find_texts(data.layers, _Look(t), self._camera(scene, t), "layers", found)
        return found

    def _find_texts(
        self, layers: Sequence[Layer], look: _Look, matrix: skia.Matrix, where: str, found: list[DrawnText]
    ) -> None:
        for index, layer in enumerate(layers):
            if not look.shows(layer):
                continue
            moving = layer.anim.opacity if layer.anim else None
            opacity = look.opacity * (layer.opacity if moving is None else value_at(moving, look.t))
            inner = skia.Matrix.Concat(matrix, self._matrix(layer, layers, look.t))
            here = replace(look, opacity=min(1.0, opacity))
            for number, shape in enumerate(layer.shapes):
                self._find_text(shape, here, inner, f"{where}[{index}].shapes[{number}]", found)
            self._find_texts(layer.layers, here, inner, f"{where}[{index}].layers", found)

    def _find_text(
        self, shape: Shape, look: _Look, matrix: skia.Matrix, where: str, found: list[DrawnText]
    ) -> None:
        if isinstance(shape, Repeat):
            if isinstance(shape.of, SymbolUse):
                for copy in self._copies(shape):
                    placed = skia.Matrix.Concat(matrix, _copy_matrix(copy))
                    self._find_text(shape.of, look, placed, where, found)
            return
        if isinstance(shape, SymbolUse):
            inside = self._inside(shape, look)
            opacity = min(1.0, look.opacity * value_at(shape.opacity, look.t))
            placed = skia.Matrix.Concat(matrix, self._use_matrix(shape, look.t))
            inner: list[DrawnText] = []
            layers = self.document.symbols[shape.id].layers
            self._find_texts(layers, replace(inside, opacity=opacity), placed, where, inner)
            found += [replace(item, where=where, in_symbol=True) for item in inner]
            return
        if not isinstance(shape, Text):
            return
        words = self._kept(shape, lambda: lettering.lay_out(shape, self.size[0]))
        box = matrix.mapRect(skia.Rect.MakeLTRB(*words.box))
        # A gradient counts with the average of its stops.
        fills = [shape.fill] if isinstance(shape.fill, str) else [colour for _, colour in shape.fill.stops]
        colours = [self._colour(fill, look.tint) for fill in fills]
        red, green, blue, alpha = (sum(channel) / len(colours) for channel in zip(*colours, strict=True))
        found.append(
            DrawnText(
                where,
                (box.left(), box.top(), box.right(), box.bottom()),
                round(shape.size * math.hypot(matrix.getSkewX(), matrix.getScaleY()), 2),  # how high it is
                (round(red * 255), round(green * 255), round(blue * 255)),
                round(min(1.0, look.opacity * value_at(shape.opacity, look.t)) * alpha, 4),
                lettering.settled(shape, words, look.t),
            )
        )


def _rgb(value: str) -> Colour:
    red, green, blue = (int(value[start : start + 2], 16) / 255 for start in (1, 3, 5))
    return red, green, blue, int(value[7:9], 16) / 255 if len(value) == 9 else 1.0


def _copy_matrix(copy: placement.Copy) -> skia.Matrix:
    matrix = skia.Matrix.Translate(copy.x, copy.y)
    matrix.preRotate(copy.rotate)
    matrix.preScale(copy.scale, copy.scale)
    return matrix


def _still_outline(shape: Geometry) -> skia.Path:
    if isinstance(shape, PathGeometry):
        return _outline(parse_path(shape.d or ""))
    path = skia.Path()
    if isinstance(shape, RectGeometry):
        path.addRoundRect(skia.Rect.MakeXYWH(shape.x, shape.y, shape.w, shape.h), shape.r, shape.r)
    elif isinstance(shape, EllipseGeometry):
        path.addOval(
            skia.Rect.MakeLTRB(shape.x - shape.rx, shape.y - shape.ry, shape.x + shape.rx, shape.y + shape.ry)
        )
    return path


def _wave(shape: WaveGeometry, t: float) -> skia.Path:
    level, amount = value_at(shape.level, t), value_at(shape.amount, t)
    path = skia.Path()
    path.moveTo(shape.x, shape.y + shape.h)
    for index in range(_WAVE_POINTS + 1):
        share = index / _WAVE_POINTS
        height = math.sin(share * 9 + t * 4) * 0.6 + math.sin(share * 17 - t * 5.3) * 0.4
        path.lineTo(shape.x + share * shape.w, level + amount * height)
    path.lineTo(shape.x + shape.w, shape.y + shape.h)
    path.close()
    return path
