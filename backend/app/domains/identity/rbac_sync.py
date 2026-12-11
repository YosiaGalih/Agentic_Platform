"""Mirror of the policy-as-code catalog into ``roles`` / ``permissions`` / ``role_permissions``.

``sync`` runs as the migrator role (the runtime role has SELECT only); ``in_sync`` is used by the
readiness probe so an out-of-date mirror is noticed.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.domains.identity.policy import PERMISSIONS, ROLES


def expected_roles() -> set[tuple[str, str, str, bool, bool, bool]]:
    return {
        (r.code.value, r.name, r.description, r.requires_mfa, r.global_only, r.privileged)
        for r in ROLES.values()
    }


def expected_permissions() -> set[tuple[str, str, str]]:
    return {(p.code.value, p.scope.value, p.description) for p in PERMISSIONS.values()}


def expected_role_permissions() -> set[tuple[str, str]]:
    return {(r.code.value, p.value) for r in ROLES.values() for p in r.permissions}


async def in_sync(session: AsyncSession) -> bool:
    roles = {
        tuple(row)
        for row in (
            await session.execute(
                text("SELECT code, name, description, requires_mfa, global_only, privileged FROM app.roles")
            )
        ).all()
    }
    permissions = {
        tuple(row)
        for row in (await session.execute(text("SELECT code, scope, description FROM app.permissions"))).all()
    }
    pairs = {
        tuple(row)
        for row in (
            await session.execute(text("SELECT role_code, permission_code FROM app.role_permissions"))
        ).all()
    }
    return (
        roles == expected_roles()
        and permissions == expected_permissions()
        and pairs == expected_role_permissions()
    )


async def sync(conn: AsyncConnection) -> dict[str, int]:
    """Upsert the catalog and delete stale rows (fails if a stale role is still granted to someone)."""
    for code, name, description, requires_mfa, global_only, privileged in sorted(expected_roles()):
        await conn.execute(
            text(
                """
                INSERT INTO app.roles (code, name, description, requires_mfa, global_only, privileged)
                VALUES (:code, :name, :description, :requires_mfa, :global_only, :privileged)
                ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description,
                    requires_mfa = EXCLUDED.requires_mfa, global_only = EXCLUDED.global_only,
                    privileged = EXCLUDED.privileged
                """
            ),
            {
                "code": code,
                "name": name,
                "description": description,
                "requires_mfa": requires_mfa,
                "global_only": global_only,
                "privileged": privileged,
            },
        )
    for code, scope, description in sorted(expected_permissions()):
        await conn.execute(
            text(
                """
                INSERT INTO app.permissions (code, scope, description) VALUES (:code, :scope, :description)
                ON CONFLICT (code) DO UPDATE SET scope = EXCLUDED.scope, description = EXCLUDED.description
                """
            ),
            {"code": code, "scope": scope, "description": description},
        )
    existing_pairs = {
        tuple(row)
        for row in (
            await conn.execute(text("SELECT role_code, permission_code FROM app.role_permissions"))
        ).all()
    }
    wanted = expected_role_permissions()
    for role_code, permission_code in sorted(existing_pairs - wanted):
        await conn.execute(
            text("DELETE FROM app.role_permissions WHERE role_code = :r AND permission_code = :p"),
            {"r": role_code, "p": permission_code},
        )
    for role_code, permission_code in sorted(wanted - existing_pairs):
        await conn.execute(
            text("INSERT INTO app.role_permissions (role_code, permission_code) VALUES (:r, :p)"),
            {"r": role_code, "p": permission_code},
        )
    role_codes = [r[0] for r in expected_roles()]
    permission_codes = [p[0] for p in expected_permissions()]
    await conn.execute(text("DELETE FROM app.roles WHERE NOT (code = ANY(:codes))"), {"codes": role_codes})
    await conn.execute(
        text("DELETE FROM app.permissions WHERE NOT (code = ANY(:codes))"), {"codes": permission_codes}
    )
    return {"roles": len(role_codes), "permissions": len(permission_codes), "role_permissions": len(wanted)}
