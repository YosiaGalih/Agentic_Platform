"""Output profiles of a render (docs/phase-2/DESIGN.md section 6.3). Briefs, storyboards and render requests
name one; the render builder (Task 11) owns what each one means in frames and codecs."""

from __future__ import annotations

from enum import StrEnum


class RenderProfile(StrEnum):
    LANDSCAPE_1080P = "landscape_1080p"  # 1920x1080
    VERTICAL_1080P = "vertical_1080p"  # 1080x1920
    SQUARE_1080 = "square_1080"  # 1080x1080
