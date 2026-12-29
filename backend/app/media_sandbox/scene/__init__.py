"""Typed scenes and the program that draws them (docs/phase-7/SCENE_FORMAT.md, ADR-026).

A model writes scene data; nothing it writes is ever executed. ``model``, ``path`` and ``rules`` say what the
data may hold and run in the agent worker as well as here; ``draw`` is the only module that uses Skia, and it
runs in the network-less sandbox only."""

from __future__ import annotations

from typing import Final

# Stored with every video: pictures of the same data may differ slightly between two versions of the program.
RENDERER: Final = "scene-1"
