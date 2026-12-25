"""Deterministic stand-in for Claude, for local development and end-to-end tests only.

Configuration validation refuses it in staging/production. Its plans are clearly labelled as simulated so
nobody mistakes them for model output.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domains.agents.pricing import SCRIPTED_MODEL_ID, TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ToolProposal

_BRIEF_WORDS = ("brief", "konten", "content", "campaign", "kampanye")
_SCENE_SECONDS = Decimal(5)  # the longest scene the simulator plans
_MIN_SCENE_SECONDS = Decimal("0.5")
_MAX_SCENES = 30
_MESSAGE_WORDS = ("pesan", "klien", "client", "message", "pelanggan", "customer")
_PUBLISH_WORDS = ("posting", "publish", "publikasi", "instagram", "tiktok", "sosial", "social")
_IDEA_WORDS = frozenset({"ide", "idea", "ideas", "konsep"})  # whole words: "video" holds the letters of "ide"
_WORDS = re.compile(r"[^\W_]+")  # letters and digits: no comma, formula sign or invisible character
_STOCK_TITLE_MAX = 70  # Adobe Stock's title limit
_STOCK_DESCRIPTION_MAX = 150  # Shutterstock's description limit
_STOCK_KEYWORDS = (7, 30)  # within both marketplaces' keyword ranges
_FILLER_KEYWORDS = ("stock video", "footage", "klip", "rekaman", "visual", "hd", "video")


class ScriptedProvider:
    name = "scripted"

    async def plan(self, request: PlanRequest) -> PlanResponse:
        task: dict[str, Any] = dict(request.snapshot.get("task", {}))
        title = str(task.get("title") or "Task")[:150]
        haystack = f"{task.get('title') or ''} {task.get('description') or ''}".lower()
        proposals = [
            ToolProposal(
                "create_subtask_draft",
                {
                    "title": f"Riset & persiapan: {title}",
                    "description": "Kumpulkan referensi, kebutuhan, dan batasan sebelum produksi.",
                    "priority": 2,
                },
            ),
            ToolProposal(
                "create_subtask_draft",
                {"title": f"Eksekusi & review: {title}", "description": None, "priority": 3},
            ),
        ]
        proposals += _creative(request.snapshot, title)
        proposals += _stock(request.snapshot, title)
        proposals += _client(request.snapshot)
        proposals += _kopi(request.snapshot)
        if any(word in haystack for word in _BRIEF_WORDS):
            proposals.append(
                ToolProposal(
                    "draft_content_brief",
                    {
                        "title": f"Brief: {title}",
                        "objective": "Menjelaskan tujuan konten dan pesan utama kepada tim kreatif.",
                        "audience": "Pelanggan dan calon pelanggan",
                        "key_messages": ["Kualitas", "Konsistensi brand"],
                        "channels": ["INSTAGRAM"],
                    },
                )
            )
        if any(word in haystack for word in _MESSAGE_WORDS):
            proposals.append(
                ToolProposal(
                    "send_client_message",
                    {
                        "recipient_name": "Klien",
                        "channel": "EMAIL",
                        "subject": f"Update: {title}"[:150],
                        "body": "Halo, berikut pembaruan rencana kerja kami. Terima kasih.",
                    },
                )
            )
        if any(word in haystack for word in _PUBLISH_WORDS):
            proposals.append(
                ToolProposal(
                    "publish_social_post",
                    {
                        "channel": "INSTAGRAM",
                        "caption": f"{title} - segera hadir dari KOPI BUKA TUTUP.",
                        "hashtags": ["#KopiBukaTutup"],
                        "scheduled_for": None,
                    },
                )
            )
        # Like a model, it can only call the tools it was offered (``tools.offered_tools``): sending, for
        # example, is offered only outside Client Services, where a person sends the drafted text by hand.
        offered = {tool.get("name") for tool in request.tools}
        proposals = [p for p in proposals if p.name in offered]
        steps = ", ".join(p.name for p in proposals) or "tidak ada"
        text = (
            "Rencana simulasi dari provider scripted (bukan Claude). "
            f"Langkah yang diusulkan: {steps}. Langkah berisiko menunggu persetujuan manusia."
        )
        usage = TokenUsage(input_tokens=len(request.user_message) // 4, output_tokens=200)
        return PlanResponse(
            stop_reason="tool_use" if proposals else "end_turn",
            text=text,
            proposals=tuple(proposals),
            usage=usage,
            model_id=SCRIPTED_MODEL_ID,
        )

    async def aclose(self) -> None:
        return None


def _creative(snapshot: Mapping[str, Any], title: str) -> list[ToolProposal]:
    """For a task with a video project: a brief draft until a brief is approved, then a storyboard draft
    made of the catalog's clips and stills, in order, close to the brief's target duration."""
    project = snapshot.get("creative_project")
    if not isinstance(project, Mapping):
        return []
    brief = project.get("brief")
    if not isinstance(brief, Mapping) or brief.get("status") != "APPROVED":
        profile = brief.get("profile") if isinstance(brief, Mapping) else None
        return [
            ToolProposal(
                "draft_creative_brief",
                {
                    "objective": f"Video untuk: {title}",
                    "audience": "Pelanggan dan calon pelanggan",
                    "key_messages": ["Kualitas", "Konsistensi brand"],
                    "target_duration_seconds": 30,
                    "profile": profile or "landscape_1080p",
                    "style_notes": None,
                },
            )
        ]
    catalog = snapshot.get("asset_catalog")
    storyboard = _storyboard(brief, catalog if isinstance(catalog, Sequence) else [])
    return [] if storyboard is None else [ToolProposal("draft_storyboard", storyboard)]


def _seconds(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None else None
    except InvalidOperation:
        return None


def _storyboard(brief: Mapping[str, Any], catalog: Sequence[Any]) -> dict[str, Any] | None:
    target = min(_seconds(brief.get("target_duration_seconds")) or Decimal(30), Decimal(180))
    scenes: list[dict[str, Any]] = []
    music: dict[str, Any] | None = None
    total = Decimal(0)
    for entry in catalog:
        if not isinstance(entry, Mapping):
            continue
        kind, duration = entry.get("kind"), _seconds(entry.get("duration_s"))
        if kind == "AUDIO":
            if music is None and duration:
                music = {
                    "asset_version_id": entry.get("version_id"),
                    "volume": 0.8,
                    "fade_in_s": 0,
                    "fade_out_s": 0,
                }
            continue
        length = min(_SCENE_SECONDS, target - total)
        if kind == "VIDEO" and duration is not None:
            length = min(length, duration)
        elif kind != "IMAGE":
            continue
        if length < _MIN_SCENE_SECONDS or len(scenes) >= _MAX_SCENES:
            continue
        video = kind == "VIDEO"
        scenes.append(
            {
                "asset_version_id": entry.get("version_id"),
                "kind": kind,
                "in_s": 0 if video else None,
                "out_s": float(length) if video else None,
                "duration_s": None if video else float(length),
                "fit": "FILL",
                "keep_audio": False,
                "audio_volume": 1,
                "transition": "CUT",
                "transition_s": 0.5,
                "text": None,
            }
        )
        total += length
    if not scenes:
        return None
    return {"profile": brief.get("profile"), "scenes": scenes, "music": music}


def _words(text: object) -> list[str]:
    return _WORDS.findall(text) if isinstance(text, str) else []


def _cut(words: Sequence[str], limit: int) -> str:
    """The words, as many as fit in ``limit`` characters."""
    kept = ""
    for word in words:
        candidate = f"{kept} {word}" if kept else word
        if len(candidate) > limit:
            break
        kept = candidate
    return kept


def _stock(snapshot: Mapping[str, Any], title: str) -> list[ToolProposal]:
    """For stock work: a metadata draft for the task's item, made from the words of its note (else its idea,
    else the task), within every marketplace's limits; without an item, an idea when the task asks for one."""
    if snapshot.get("stock_unit") is not True:
        return []
    item = snapshot.get("stock_item")
    if not isinstance(item, Mapping):
        task: Mapping[str, Any] = snapshot.get("task") or {}
        asked = _words(f"{task.get('title') or ''} {task.get('description') or ''}")
        if not _IDEA_WORDS & {word.lower() for word in asked}:
            return []
        subject = _cut([word for word in _words(title) if word.lower() not in _IDEA_WORDS], 100) or "Klip"
        # An automated run asks for as many ideas as it allows; a person's task for one.
        automation = snapshot.get("automation")
        count = automation.get("max_proposals") if isinstance(automation, Mapping) else 1
        labels = (
            [f"Ide {n}" for n in range(1, count + 1)] if isinstance(count, int) and count > 1 else ["Ide"]
        )
        return [
            ToolProposal(
                "create_stock_idea_draft",
                {
                    "title": f"{label}: {subject}",
                    "concept": f"Klip stock untuk: {subject}",
                    "shot_notes": None,
                    "keywords_seed": list(dict.fromkeys(w.lower() for w in _words(title)))[:20],
                    "target_platforms": ["adobe_stock"],
                    "priority": "MEDIUM",
                    "rationale": "Simulasi provider scripted (bukan Claude), tanpa data pasar.",
                },
            )
            for label in labels
        ]
    found = item.get("idea")
    idea: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    source = _words(item.get("content_note")) or _words(idea.get("title")) or _words(title) or ["Klip"]
    detail = _words(item.get("content_note")) or _words(idea.get("concept")) or source
    keywords = list(dict.fromkeys(word.lower() for word in [*source, *detail] if len(word) >= 3))
    keywords += [word for word in _FILLER_KEYWORDS if word not in keywords]
    low, high = _STOCK_KEYWORDS
    return [
        ToolProposal(
            "draft_stock_metadata",
            {
                "title": _cut(source, _STOCK_TITLE_MAX),
                "description": _cut(detail, _STOCK_DESCRIPTION_MAX),
                "keywords": keywords[: max(low, min(high, len(keywords)))],
                "categories": {"adobe_stock": [], "shutterstock": []},
            },
        )
    ]


def _kopi(snapshot: Mapping[str, Any]) -> list[ToolProposal]:
    """For a Kopi task: today's HPP of the first made-to-order product on the menu, at its default options,
    and a summary of the catalog's business date. Codes from the snapshot only; every figure a
    placeholder."""
    catalog = snapshot.get("kopi_catalog")
    if snapshot.get("kopi_unit") is not True or not isinstance(catalog, Mapping):
        return []
    proposals: list[ToolProposal] = []
    products = [p for p in catalog.get("products") or [] if isinstance(p, Mapping) and p.get("code")]
    racik = [p for p in products if p.get("kind") == "RACIK"]
    if racik:
        proposals.append(
            ToolProposal(
                "request_hpp_preview",
                {
                    "product_code": str(racik[0]["code"]),
                    "option_codes": [],
                    "cost_changes": [],
                    "new_price": None,
                },
            )
        )
    text = (
        "Ringkasan hari ini: {{jumlah_pesanan}} pesanan, penjualan bersih {{penjualan_bersih}}, potongan "
        "platform {{potongan_platform}}, HPP {{hpp}}, laba kotor {{laba_kotor}}.\n"
        "Produk terlaris: {{produk_terlaris}}. Kanal terbesar: {{kanal_terbesar}}.\n"
        "Selisih kas: {{selisih_kas}}. Stok menipis: {{stok_menipis}}. Waste: {{waste}}."
    )
    proposals.append(
        ToolProposal(
            "draft_kopi_daily_summary", {"business_date": str(catalog.get("business_date")), "text": text}
        )
    )
    return proposals


def _client(snapshot: Mapping[str, Any]) -> list[ToolProposal]:
    """For a task linked to a client: a project update when a project is linked, else an intake draft that
    suggests the first package shown. Fixed text with placeholders only: no amount, no copied client text."""
    if snapshot.get("client_unit") is not True or not isinstance(snapshot.get("client"), Mapping):
        return []
    if isinstance(snapshot.get("project"), Mapping):
        text = (
            "Halo {{nama_klien}},\n\nKami sedang mengerjakan video Anda dan menargetkan pengiriman pada "
            "{{tenggat}}. Kami akan mengabari begitu preview siap ditinjau.\n\nTerima kasih."
        )
        return [ToolProposal("draft_client_message", {"kind": "PROJECT_UPDATE", "text": text})]
    packages = [p for p in snapshot.get("packages") or [] if isinstance(p, Mapping) and p.get("code")]
    suggested = [{"code": str(packages[0]["code"]), "video_count": 1}] if packages else []
    return [
        ToolProposal(
            "draft_client_intake",
            {
                "objective": "Video untuk kebutuhan klien, dirangkum dari task ini untuk dicek tim.",
                "audience": None,
                "key_message": None,
                "deadline_text": None,
                "budget_text": None,
                "duration_s": None,
                "formats": [],
                "open_questions": ["Kapan video perlu tayang?", "Siapa penonton utamanya?"],
                "suggested_packages": suggested,
            },
        )
    ]
