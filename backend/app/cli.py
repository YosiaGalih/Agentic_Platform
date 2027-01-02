"""Operational commands: ``python -m app.cli <command>``.

Commands print results without secret values and exit non-zero on failure.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app import login_cli, video_cli
from app.api.v1.schemas import UserInvite
from app.core.clock import SystemClock
from app.core.config import (
    ConfigurationError,
    Settings,
    load_settings,
    load_storage_init_settings,
    to_asyncpg_url,
)
from app.core.logging import configure_logging
from app.domains.agents import registry
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.audit.verify import verify_chain
from app.domains.identity import rbac_sync
from app.domains.identity.admin import USER_ADMIN_LOCK_KEY
from app.domains.identity.policy import RoleCode, ScopeType
from app.domains.kopi import inventory as kopi_inventory
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.privacy import reapply as privacy_reapply
from app.infrastructure import storage_admin
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import BusinessUnit, User, UserRole

# Users of the local development identity provider (tools/dev-idp). Local/test only.
DEV_USERS: tuple[tuple[str, str, RoleCode, str | None], ...] = (
    ("owner@kbt.test", "Owner Demo", RoleCode.OWNER, None),
    ("admin@kbt.test", "Admin Demo", RoleCode.ADMINISTRATOR, None),
    ("stock@kbt.test", "Stock Operator Demo", RoleCode.STOCK_OPERATOR, "STOCK_VIDEO"),
    ("client@kbt.test", "Client Creative Demo", RoleCode.CREATIVE_OPERATOR, "CLIENT_SERVICES"),
    ("sales@kbt.test", "Sales Demo", RoleCode.SALES_CS, "CLIENT_SERVICES"),
    ("kopi@kbt.test", "Kopi Marketing Demo", RoleCode.MARKETING_OPERATOR, "KOPI_RETAIL"),
    ("kasir@kbt.test", "Kasir Demo", RoleCode.SALES_CS, "KOPI_RETAIL"),
    ("finance@kbt.test", "Finance Demo", RoleCode.FINANCE, None),
    ("auditor@kbt.test", "Auditor Demo", RoleCode.VIEWER_AUDITOR, None),
)


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, default=_plain, sort_keys=True))


def _plain(value: object) -> str:
    """An amount without an exponent: nothing is ``0``, not ``0E-8``."""
    return f"{value.normalize():f}" if isinstance(value, Decimal) else str(value)


def _migration_dsn() -> str:
    dsn = os.environ.get("MIGRATION_DATABASE_URL")
    secrets_dir = os.environ.get("KBT_SECRETS_DIR")
    if not dsn and secrets_dir:
        path = Path(secrets_dir) / "migration_database_url"
        if path.is_file():
            dsn = path.read_text(encoding="utf-8").strip()
    if not dsn:
        raise SystemExit("MIGRATION_DATABASE_URL (or secret file migration_database_url) is required")
    return to_asyncpg_url(dsn)


def _database(settings: Settings) -> Database:
    return Database(settings.async_database_url, pool_size=2, max_overflow=0, application_name="kbt-cli")


# ---------------------------------------------------------------------- commands
async def cmd_sync_rbac() -> int:
    engine = create_async_engine(_migration_dsn(), poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            counts = await rbac_sync.sync(conn)
    finally:
        await engine.dispose()
    _print({"command": "sync-rbac", "ok": True, **counts})
    return 0


async def cmd_sync_agents() -> int:
    """Mirror the agent registry (code is the source of truth) into the database; never enables agents."""
    engine = create_async_engine(_migration_dsn(), poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            counts = await registry.sync(conn)
    except RuntimeError as exc:  # registry invariant violated: refuse to sync
        _print({"command": "sync-agents", "ok": False, "problems": str(exc)})
        return 1
    finally:
        await engine.dispose()
    _print({"command": "sync-agents", "ok": True, **counts})
    return 0


async def _create_invited_user(
    uow: UnitOfWork,
    settings: Settings,
    *,
    email: str,
    display_name: str,
    role: RoleCode,
    unit_code: str | None,
) -> uuid.UUID:
    now = SystemClock().now()
    unit_id = None
    if unit_code is not None:
        unit_id = (
            await uow.session.execute(select(BusinessUnit.id).where(BusinessUnit.code == unit_code))
        ).scalar_one()
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=display_name,
        status="INVITED",
        identity_issuer=settings.oidc_issuer,
        identity_subject=None,
        last_login_at=None,
        created_by=None,
        created_at=now,
        updated_at=now,
    )
    uow.session.add(user)
    await uow.session.flush()
    uow.session.add(
        UserRole(
            id=uuid.uuid4(),
            user_id=user.id,
            role_code=role.value,
            scope_type=(ScopeType.BUSINESS_UNIT if unit_id else ScopeType.GLOBAL).value,
            business_unit_id=unit_id,
            granted_by=None,
            granted_at=now,
        )
    )
    await uow.session.flush()
    return user.id


async def cmd_bootstrap_owner(email: str, display_name: str) -> int:
    try:  # the same validation as an invitation through the API
        invite = UserInvite.model_validate({"email": email, "display_name": display_name})
    except ValidationError as exc:
        problems = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
        _print({"command": "bootstrap-owner", "ok": False, "reason": "invalid input", "fields": problems})
        return 1
    email, display_name = invite.email, invite.display_name
    settings = load_settings().ensure_valid()
    database = _database(settings)
    writer = AuditWriter(database, settings.audit_keyring, SystemClock())
    try:
        async with database.session() as session:
            uow = UnitOfWork(session, writer)
            # Serialised with user administration, so two bootstraps cannot both create an Owner.
            await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": USER_ADMIN_LOCK_KEY})
            owners = (
                await session.execute(
                    select(func.count())
                    .select_from(UserRole)
                    .join(User, User.id == UserRole.user_id)
                    .where(
                        UserRole.role_code == RoleCode.OWNER.value,
                        UserRole.scope_type == ScopeType.GLOBAL.value,
                        User.status.in_(("ACTIVE", "INVITED")),
                    )
                )
            ).scalar_one()
            if owners:
                _print({"command": "bootstrap-owner", "ok": False, "reason": "an owner already exists"})
                return 1
            exists = (
                await session.execute(select(User.id).where(func.lower(User.email) == func.lower(email)))
            ).scalar_one_or_none()
            if exists is not None:
                _print({"command": "bootstrap-owner", "ok": False, "reason": "e-mail already registered"})
                return 1
            user_id = await _create_invited_user(
                uow, settings, email=email, display_name=display_name, role=RoleCode.OWNER, unit_code=None
            )
            uow.record(
                AuditEvent(
                    action="system.bootstrap_owner",
                    resource_type="user",
                    resource_id=str(user_id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.SYSTEM,
                )
            )
            await uow.commit()
    finally:
        await database.dispose()
    _print({"command": "bootstrap-owner", "ok": True, "user_id": user_id, "status": "INVITED"})
    return 0


async def cmd_seed_dev() -> int:
    settings = load_settings().ensure_valid()
    if not settings.app_env.allows_dev_tooling:
        _print(
            {
                "command": "seed-dev",
                "ok": False,
                "reason": "seed-dev is only allowed when APP_ENV is local/test",
            }
        )
        return 1
    database = _database(settings)
    writer = AuditWriter(database, settings.audit_keyring, SystemClock())
    created: list[str] = []
    try:
        async with database.session() as session:
            uow = UnitOfWork(session, writer)
            for email, name, role, unit_code in DEV_USERS:
                exists = (
                    await session.execute(select(User.id).where(func.lower(User.email) == email))
                ).scalar_one_or_none()
                if exists is not None:
                    continue
                user_id = await _create_invited_user(
                    uow, settings, email=email, display_name=name, role=role, unit_code=unit_code
                )
                uow.record(
                    AuditEvent(
                        action="system.seed_dev_user",
                        resource_type="user",
                        resource_id=str(user_id),
                        outcome=Outcome.SUCCESS,
                        actor_type=ActorType.SYSTEM,
                        metadata={"role": role.value, "business_unit": unit_code},
                    )
                )
                created.append(email)
            await uow.commit()
    finally:
        await database.dispose()
    _print({"command": "seed-dev", "ok": True, "created": created})
    return 0


async def cmd_audit_verify() -> int:
    settings = load_settings().ensure_valid()
    database = _database(settings)
    try:
        async with database.session() as session:
            result = await verify_chain(session, settings.audit_keyring)
    finally:
        await database.dispose()
    _print(
        {
            "command": "audit-verify",
            "ok": result.ok,
            "entries_checked": result.entries_checked,
            "first_bad_seq": result.first_bad_seq,
            "reason": result.reason,
        }
    )
    return 0 if result.ok else 2


async def cmd_kopi_verify_stock() -> int:
    """Every Kopi balance against its movements (runbook KOPI_OPERATIONS): exit 1 lists the items that
    disagree. Reads only, as the runtime role, inside the Kopi units' row-level security."""
    settings = load_settings().ensure_valid()
    database = _database(settings)
    try:
        async with database.session() as session:
            units = frozenset(
                (
                    await session.execute(select(BusinessUnit.id).where(BusinessUnit.code == KOPI_UNIT_CODE))
                ).scalars()
            )
        async with database.session(RlsContext(user_id=None, business_unit_ids=units)) as session:
            result = await kopi_inventory.verify(session)
    finally:
        await database.dispose()
    _print(
        {
            "command": "kopi-verify-stock",
            "ok": result.ok,
            "items_checked": result.items_checked,
            "mismatched_item_ids": [str(item_id) for item_id in result.mismatched_item_ids],
        }
    )
    return 0 if result.ok else 1


async def cmd_privacy_reapply(path: Path) -> int:
    """Erase again whom a restored backup brought back (runbook BACKUP_RESTORE): exit 1 names, by id, those
    it could not erase."""
    settings = load_settings().ensure_valid()
    try:
        with path.open(encoding="utf-8") as listed:
            lines = privacy_reapply.read_lines(listed)
    except (OSError, ValueError) as error:
        reason = "the list cannot be read" if isinstance(error, OSError) else str(error)
        _print({"command": "privacy-reapply", "ok": False, "reason": reason})
        return 1
    database = _database(settings)
    clock = SystemClock()
    try:
        result = await privacy_reapply.reapply(
            database, AuditWriter(database, settings.audit_keyring, clock), clock, lines
        )
    finally:
        await database.dispose()
    _print(
        {
            "command": "privacy-reapply",
            "ok": not result.failed,
            "erased": result.erased,
            "already_erased": result.already,
            "not_in_this_database": result.unknown,
            "failed_ids": list(result.failed),
        }
    )
    return 1 if result.failed else 0


def build_openapi_document() -> dict[str, Any]:
    """The OpenAPI document of ``/api/v1``, built with inert settings (no connections are opened)."""
    from app.main import create_app  # local import: building the app is only needed here

    settings = Settings(
        app_env="test",
        database_url="postgresql://openapi:openapi@127.0.0.1:1/openapi",
        redis_url="redis://127.0.0.1:1/0",
        oidc_issuer="http://localhost:9000",
        oidc_client_id="openapi-export",
        oidc_client_secret="openapi-export-only",  # noqa: S106  # nosec B106
        audit_hmac_keys="export:" + "A" * 43 + "=",
        storage_endpoint_url="http://127.0.0.1:1",
        storage_credentials="openapi-export:openapi-export-only",
        enable_api_docs=True,
        log_json=False,
        log_level="WARNING",
    )
    return dict(create_app(settings).openapi())


def cmd_export_openapi(output: Path) -> int:
    document = build_openapi_document()
    output.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _print(
        {
            "command": "export-openapi",
            "ok": True,
            "output": str(output),
            "paths": len(document.get("paths", {})),
        }
    )
    return 0


def cmd_check_config() -> int:
    try:
        settings = load_settings()
        settings.ensure_valid()
    except ConfigurationError as exc:
        _print({"command": "check-config", "ok": False, "problems": exc.problems})
        return 1
    except Exception as exc:  # noqa: BLE001 - e.g. a missing required secret
        _print({"command": "check-config", "ok": False, "problems": [type(exc).__name__]})
        return 1
    _print({"command": "check-config", "ok": True, "env": settings.app_env.value})
    return 0


def cmd_storage_init() -> int:
    """Create or update the storage accounts, buckets and bucket policies (storage-init one-shot)."""
    try:
        settings = load_storage_init_settings().ensure_valid()
        report = storage_admin.provision(
            endpoint_url=settings.storage_endpoint_url,
            admin_url=settings.storage_admin_url,
            region=settings.storage_region,
            root=storage_admin.StorageAccount.parse(settings.storage_root_credentials, name="root"),
            api=storage_admin.StorageAccount.parse(settings.storage_api_credentials, name="api"),
            media=storage_admin.StorageAccount.parse(settings.storage_media_credentials, name="media"),
            ca_file=settings.aws_ca_bundle,
        )
    except ConfigurationError as exc:
        _print({"command": "storage-init", "ok": False, "problems": exc.problems})
        return 1
    except ValidationError as exc:  # names the fields only: pydantic messages may quote the input
        fields = sorted({str(error["loc"][0]).upper() for error in exc.errors() if error["loc"]})
        _print(
            {"command": "storage-init", "ok": False, "problems": [f"missing or invalid: {f}" for f in fields]}
        )
        return 1
    except storage_admin.StorageProvisionError as exc:
        _print({"command": "storage-init", "ok": False, "problems": [str(exc)]})
        return 1
    except Exception as exc:  # noqa: BLE001 - e.g. a missing secret file; the message may quote input
        _print({"command": "storage-init", "ok": False, "problems": [type(exc).__name__]})
        return 1
    _print(
        {
            "command": "storage-init",
            "ok": True,
            "accounts": report.accounts,
            "buckets": report.buckets,
            "policies": list(report.policies),
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync-rbac", help="mirror the role/permission catalog into the database (migrator role)")
    sub.add_parser("sync-agents", help="mirror the agent registry into the database (migrator role)")
    boot = sub.add_parser("bootstrap-owner", help="invite the first Owner (refused if an Owner exists)")
    boot.add_argument("--email", required=True)
    boot.add_argument("--display-name", required=True)
    sub.add_parser("seed-dev", help="invite the local development users (APP_ENV local/test only)")
    sub.add_parser("audit-verify", help="verify the audit hash chain")
    sub.add_parser("kopi-verify-stock", help="check every Kopi stock balance against its movements")
    again = sub.add_parser("privacy-reapply", help="erase again whom a restored backup brought back")
    again.add_argument("--list", dest="listed", type=Path, required=True, help="kbt-<time>.erased.jsonl")
    export = sub.add_parser("export-openapi", help="write the OpenAPI document")
    export.add_argument("--output", type=Path, default=Path("../api/openapi.v1.json"))
    sub.add_parser("check-config", help="validate configuration (never prints secret values)")
    sub.add_parser("storage-init", help="create or update storage accounts, buckets and policies (root key)")
    login_cli.add_arguments(sub)
    video = sub.add_parser("video", help="automatic video: create, revise, show, cancel, retry")
    video_cli.add_arguments(video)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "sync-rbac":
        return asyncio.run(cmd_sync_rbac())
    if args.command == "sync-agents":
        return asyncio.run(cmd_sync_agents())
    if args.command == "bootstrap-owner":
        return asyncio.run(cmd_bootstrap_owner(args.email, args.display_name))
    if args.command == "seed-dev":
        return asyncio.run(cmd_seed_dev())
    if args.command == "audit-verify":
        return asyncio.run(cmd_audit_verify())
    if args.command == "kopi-verify-stock":
        return asyncio.run(cmd_kopi_verify_stock())
    if args.command == "privacy-reapply":
        return asyncio.run(cmd_privacy_reapply(args.listed))
    if args.command == "export-openapi":
        return cmd_export_openapi(args.output)
    if args.command == "check-config":
        return cmd_check_config()
    if args.command == "storage-init":
        return cmd_storage_init()
    if args.command in login_cli.COMMANDS:
        code, report = login_cli.run(args)
        _print(report)
        return code
    if args.command == "video":
        settings = load_settings().ensure_valid()
        configure_logging("WARNING", json=True)
        code, report = asyncio.run(video_cli.run(args, settings))
        _print(report)
        return code
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
