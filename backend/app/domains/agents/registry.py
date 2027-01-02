"""Agent registry as code (source of truth) and its read-only database mirror.

Only ``is_enabled`` may change at runtime (Owner/Administrator, audited). Tools, limits, model alias and
prompt version change through code review and ``python -m app.cli sync-agents`` (migrator role).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.config import BaseAppSettings
from app.domains.agents.tools import PROHIBITED_TOOL_NAMES, TOOLS


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    description: str
    version: int
    model_alias: str
    prompt_version: str
    allowed_tools: tuple[str, ...]
    max_turns: int  # maximum model calls per run (each call is reserved in the usage ledger first)
    max_tool_calls: int  # maximum proposed steps per plan
    max_runtime_seconds: int  # per active phase (planning, execution); waiting for approval excluded
    prohibited_actions: tuple[str, ...]


ORCHESTRATOR = AgentSpec(
    key="orchestrator",
    name="Orchestrator",
    description=(
        "Membaca task, menyusun rencana kerja, dan mengusulkan langkah (draft subtask, brief konten, "
        "pesan klien, draf brief dan storyboard untuk proyek video task, serta usulan "
        "ide stock dan draf metadata untuk item stock task, draf intake dan draf pesan untuk klien task, "
        "serta pratinjau HPP, draf ringkasan harian, draf kiriman media sosial, dan ide konten KOPI BUKA "
        "TUTUP). Tidak pernah mengeksekusi sendiri: kebijakan dan manusia yang memutuskan."
    ),
    # 2: the drafting tools of Phase 2 (docs/phase-2/DESIGN.md section 11);
    # 3: stock (docs/phase-3 section 10); 4: client drafts (docs/phase-4/DESIGN.md section 10);
    # 5: Kopi drafts (docs/phase-5/DESIGN.md section 10);
    # 6: what a stock idea may build on (docs/phase-6/DESIGN.md section 5.4);
    # 7: Kopi posts and ideas, and no tool that publishes (docs/phase-8/DESIGN.md section 6);
    # 8: passages of the Knowledge Base (docs/phase-9/DESIGN.md section 6)
    version=8,
    model_alias="planner",
    prompt_version="orchestrator.v8",
    allowed_tools=(
        "create_subtask_draft",
        "draft_content_brief",
        "send_client_message",
        "draft_creative_brief",
        "draft_storyboard",
        "create_stock_idea_draft",
        "draft_stock_metadata",
        "draft_client_intake",
        "draft_client_message",
        "request_hpp_preview",
        "draft_kopi_daily_summary",
        "draft_social_post",
        "draft_content_ideas",
    ),
    max_turns=3,
    max_tool_calls=8,
    max_runtime_seconds=300,
    prohibited_actions=(
        "Menjalankan SQL, perintah shell, atau kode apa pun",
        "Membaca file atau URL sembarang",
        "Mengubah role, izin, atau kredensial",
        "Memindahkan uang, refund, atau pembayaran",
        "Publikasi atau pesan ke pihak luar tanpa persetujuan manusia",
        "Bertindak di luar business unit task",
    ),
)

_SPECS = {ORCHESTRATOR.key: ORCHESTRATOR}  # a test grants a tool of its own here
AGENTS: Mapping[str, AgentSpec] = MappingProxyType(_SPECS)


def resolve_model(alias: str, settings: BaseAppSettings) -> str:
    """Map a model alias to the configured model id (aliases keep model ids out of agent definitions)."""
    if alias == "planner":
        return settings.agent_model_planner
    raise KeyError(f"unknown model alias {alias!r}")


def check_registry() -> list[str]:
    """Registry invariants (also asserted by tests): only known, non-prohibited tools are granted."""
    problems = []
    for spec in AGENTS.values():
        for tool in spec.allowed_tools:
            if tool not in TOOLS:
                problems.append(f"{spec.key}: unknown tool {tool}")
            if tool in PROHIBITED_TOOL_NAMES:
                problems.append(f"{spec.key}: prohibited tool {tool}")
    problems.extend(f"prohibited tool registered: {name}" for name in PROHIBITED_TOOL_NAMES & set(TOOLS))
    return problems


def _expected() -> set[tuple[object, ...]]:
    return {
        (
            s.key,
            s.name,
            s.description,
            s.version,
            s.model_alias,
            s.prompt_version,
            tuple(s.allowed_tools),
            s.max_turns,
            s.max_tool_calls,
            s.max_runtime_seconds,
        )
        for s in AGENTS.values()
    }


async def in_sync(session: AsyncSession) -> bool:
    """True when the mirror matches the code. Agents removed from code may stay, but only disabled."""
    rows = (
        await session.execute(
            text(
                "SELECT key, name, description, version, model_alias, prompt_version, allowed_tools, "
                "max_turns, max_tool_calls, max_runtime_seconds, is_enabled FROM app.agent_definitions"
            )
        )
    ).all()
    if any(row[0] not in AGENTS and row[10] for row in rows):
        return False
    actual = {(*row[:6], tuple(row[6]), *row[7:10]) for row in rows if row[0] in AGENTS}
    return actual == _expected()


async def sync(conn: AsyncConnection) -> dict[str, int]:
    """Upsert the registry (never touching ``is_enabled``); agents removed from code are disabled, not
    deleted, because past runs reference them."""
    problems = check_registry()
    if problems:
        raise RuntimeError("; ".join(problems))
    for spec in AGENTS.values():
        await conn.execute(
            text(
                """
                INSERT INTO app.agent_definitions (key, name, description, version, model_alias,
                    prompt_version, allowed_tools, max_turns, max_tool_calls, max_runtime_seconds)
                VALUES (:key, :name, :description, :version, :model_alias, :prompt_version,
                    :allowed_tools, :max_turns, :max_tool_calls, :max_runtime_seconds)
                ON CONFLICT (key) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description,
                    version = EXCLUDED.version, model_alias = EXCLUDED.model_alias,
                    prompt_version = EXCLUDED.prompt_version, allowed_tools = EXCLUDED.allowed_tools,
                    max_turns = EXCLUDED.max_turns, max_tool_calls = EXCLUDED.max_tool_calls,
                    max_runtime_seconds = EXCLUDED.max_runtime_seconds
                """
            ),
            {
                "key": spec.key,
                "name": spec.name,
                "description": spec.description,
                "version": spec.version,
                "model_alias": spec.model_alias,
                "prompt_version": spec.prompt_version,
                "allowed_tools": list(spec.allowed_tools),
                "max_turns": spec.max_turns,
                "max_tool_calls": spec.max_tool_calls,
                "max_runtime_seconds": spec.max_runtime_seconds,
            },
        )
    result = await conn.execute(
        text(
            "UPDATE app.agent_definitions SET is_enabled = false WHERE NOT (key = ANY(:keys)) AND is_enabled"
        ),
        {"keys": list(AGENTS)},
    )
    return {"agents": len(AGENTS), "disabled_stale": int(getattr(result, "rowcount", 0) or 0)}
