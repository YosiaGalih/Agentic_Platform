"""ASGI application factory: ``uvicorn --factory app.main:create_app``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.health import router as health_router
from app.api.v1 import api_router
from app.container import Services
from app.core.config import ConfigurationError, Settings, load_settings
from app.core.csrf import CsrfMiddleware
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.ratelimit import IpRateLimitMiddleware
from app.domains.automations.registry import check_automations
from app.domains.clients.proofs import PROOF_MAX_BYTES
from app.domains.identity.sessions import SESSION_COOKIE

DOCS_URL = "/api/docs"
OPENAPI_URL = "/api/openapi.json"


def create_app(settings: Settings | None = None, *, services: Services | None = None) -> FastAPI:
    settings = (settings or load_settings()).ensure_valid()  # fail closed on bad configuration
    if storage_problems := settings.storage_problems():  # the API cannot serve media without storage
        raise ConfigurationError(storage_problems)
    if policy_problems := check_automations():  # an automation outside its risk policy never starts
        raise ConfigurationError(policy_problems)
    configure_logging(settings.log_level, json=settings.log_json)
    services = services or Services.build(settings)
    docs = settings.docs_enabled

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        get_logger("kbt.app").info("startup", env=settings.app_env.value, docs=docs)
        nightly = asyncio.create_task(services.nightly_checks.run_forever())
        yield
        nightly.cancel()
        with suppress(asyncio.CancelledError):
            await nightly
        await services.aclose()

    app = FastAPI(
        title="KOPI BUKA TUTUP - AI Creative Office API",
        version="0.1.0",
        docs_url=DOCS_URL if docs else None,
        redoc_url=None,
        openapi_url=OPENAPI_URL if docs else None,
        swagger_ui_oauth2_redirect_url=None,
        lifespan=lifespan,
    )
    app.state.services = services
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router)

    # Added innermost first: the request passes RequestContext -> TrustedHost -> BodySizeLimit ->
    # IpRateLimit -> Csrf -> routes.
    app.add_middleware(CsrfMiddleware, allowed_origin=settings.app_origin, session_cookie_name=SESSION_COOKIE)
    app.add_middleware(
        IpRateLimitMiddleware,
        limiter=services.limiter,
        limit_per_minute=settings.rate_limit_api_per_minute_per_ip,
    )
    # A proof of payment is the one body above the general limit (docs/phase-4/DESIGN.md section 5.8).
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        overrides={
            ("POST", "/api/v1/client-document-files"): PROOF_MAX_BYTES,
            ("POST", "/api/v1/finance/expense-proofs"): PROOF_MAX_BYTES,
        },
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        RequestContextMiddleware,
        hsts=settings.app_env.is_hardened,
        docs_paths=frozenset({DOCS_URL, OPENAPI_URL}) if docs else frozenset(),
    )
    return app
