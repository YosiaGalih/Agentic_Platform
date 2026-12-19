"""A consecutive-failure circuit breaker for background workers (CLAUDE.md: circuit breakers for jobs)."""

from __future__ import annotations

from app.core.logging import get_logger

log = get_logger("kbt.breaker")


class CircuitBreaker:
    """Stop claiming jobs for ``cooldown`` seconds after ``threshold`` consecutive transient failures, so an
    outage of a dependency delays jobs instead of burning their attempts."""

    def __init__(self, *, threshold: int = 5, cooldown_seconds: float = 60.0, name: str = "worker") -> None:
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self.name = name
        self.failures = 0
        self.open_until = 0.0

    def allow(self, now: float) -> bool:
        return now >= self.open_until

    def success(self) -> None:
        self.failures = 0

    def failure(self, now: float) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.open_until = now + self.cooldown_seconds
            self.failures = 0
            log.warning("circuit_breaker_open", breaker=self.name, cooldown_seconds=self.cooldown_seconds)
