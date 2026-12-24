"""Retry delays for background jobs (agent and media queues): exponential backoff with jitter."""

from __future__ import annotations

import random

BACKOFF_CAP_SECONDS = 60.0


def backoff_seconds(attempt: int, *, rng: random.Random | None = None) -> float:
    """``min(60, 2**attempt) * U(0.5, 1.5)`` seconds: jitter spreads retries of jobs that failed together."""
    base = min(BACKOFF_CAP_SECONDS, float(2 ** max(0, attempt)))
    return base * (rng or random).uniform(0.5, 1.5)
