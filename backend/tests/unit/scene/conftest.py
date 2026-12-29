from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.drawing import SKIA_FOLDER


@pytest.fixture(scope="session")
def skia_folder() -> Path:
    return SKIA_FOLDER
