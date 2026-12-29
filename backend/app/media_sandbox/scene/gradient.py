"""Gradients. The gradient functions of skia-python need numpy, which the sandbox does not have, so this
module makes its own: a strip with the colours of the gradient, drawn once, that a picture then takes its
colours from. That is as fast as Skia's own gradient and differs from it by at most two of 255 steps. The text
of the two shaders is fixed here; the data gives only numbers, and how many stops there are.

``makeShader`` always gets a matrix, even one that changes nothing: without one it looks for numpy too."""

from __future__ import annotations

import functools
import math
import struct
from collections.abc import Sequence
from typing import Final

import skia

from app.media_sandbox.scene.model import LinearGradient, RadialGradient

type Colour = tuple[float, float, float, float]

_STRIP: Final = 2048
_NEAREST: Final = skia.SamplingOptions()
_CLAMP: Final = skia.TileMode.kClamp
# Along the strip: the two stops around a place, mixed.
_STOPS: Final = """
uniform float4 colours[STOPS];
uniform float places[STOPS];
half4 main(float2 place) {
    float along = (place.x - 0.5) / LAST;
    float4 mixed = colours[0];
    for (int i = 1; i < STOPS; ++i) {
        float share = (along - places[i - 1]) / max(places[i] - places[i - 1], 0.00001);
        mixed = mix(mixed, colours[i], clamp(share, 0, 1));
    }
    return half4(half3(mixed.rgb * mixed.a), half(mixed.a));
}
"""
_AROUND: Final = """
uniform float2 middle;
uniform float radius;
uniform shader strip;
half4 main(float2 place) {
    return strip.eval(float2(min(length(place - middle) / radius, 1) * LAST + 0.5, 0.5));
}
"""


@functools.cache
def _effect(source: str) -> skia.RuntimeEffect:
    return skia.RuntimeEffect.MakeForShader(source.replace("LAST", str(_STRIP - 1)))


def _strip(places: Sequence[float], colours: Sequence[Colour]) -> skia.Image:
    numbers = [*(channel for colour in colours for channel in colour), *places]
    effect = _effect(_STOPS.replace("STOPS", str(len(places))))
    paint = skia.Paint(
        Shader=effect.makeShader(skia.Data.MakeWithCopy(struct.pack(f"<{len(numbers)}f", *numbers)))
    )
    info = skia.ImageInfo.Make(_STRIP, 1, skia.kRGBA_F16_ColorType, skia.kPremul_AlphaType)
    surface = skia.Surface.MakeRaster(info)
    surface.getCanvas().drawPaint(paint)
    return surface.makeImageSnapshot()


def gradient(value: LinearGradient | RadialGradient, colours: Sequence[Colour]) -> skia.Shader:
    """The shader of a gradient; ``colours`` are those of its stops."""
    strip = _strip([place for place, _ in value.stops], colours)
    if isinstance(value, RadialGradient):
        around = skia.RuntimeShaderBuilder(_effect(_AROUND))
        around.setUniform("middle", skia.V2(*value.at))
        around.setUniform("radius", value.r)
        around.setChild("strip", strip.makeShader(_CLAMP, _CLAMP, _NEAREST, skia.Matrix()))
        return around.makeShader(skia.Matrix())
    (x, y), (end_x, end_y) = value.from_, value.to
    matrix = skia.Matrix.Translate(x, y)
    matrix.preRotate(math.degrees(math.atan2(end_y - y, end_x - x)))
    # Two points in the same place: a very short gradient, so everything behind it has the last colour.
    matrix.preScale(max(math.hypot(end_x - x, end_y - y), 0.01) / (_STRIP - 1), 1)
    matrix.preTranslate(-0.5, 0)
    return strip.makeShader(_CLAMP, _CLAMP, _NEAREST, matrix)
