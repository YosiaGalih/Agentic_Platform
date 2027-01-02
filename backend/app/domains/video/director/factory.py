"""Which director a worker uses, and with which model."""

from __future__ import annotations

from app.core.config import BaseAppSettings, ConfigurationError, WorkerSettings
from app.domains.agents.pricing import SCRIPTED_DIRECTOR_MODEL_ID
from app.domains.video.director.base import Director
from app.domains.video.director.claude import ClaudeDirector
from app.domains.video.director.requests import Ask
from app.domains.video.director.scripted import ScriptedDirector


def build_director(settings: WorkerSettings) -> Director:
    if settings.agent_provider == "anthropic":
        if settings.anthropic_api_key is None:  # also rejected by settings validation
            raise ConfigurationError(["ANTHROPIC_API_KEY is required"])
        return ClaudeDirector(settings.anthropic_api_key.get_secret_value())
    return ScriptedDirector()


def engine_for(provider: str, settings: BaseAppSettings) -> Ask:
    """Model, effort and time limit of the calls of ``provider``."""
    simulated = provider == ScriptedDirector.name
    return Ask(
        model=SCRIPTED_DIRECTOR_MODEL_ID if simulated else settings.video_model_id,
        effort=settings.video_effort,
        timeout_seconds=settings.video_request_timeout_seconds,
    )
