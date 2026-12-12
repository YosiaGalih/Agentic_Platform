"""Deterministic stand-in for Claude, for local development and end-to-end tests only.

Configuration validation refuses it in staging/production. Its plans are clearly labelled as simulated so
nobody mistakes them for model output.
"""

from __future__ import annotations

from typing import Any

from app.domains.agents.pricing import SCRIPTED_MODEL_ID, TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ToolProposal

_BRIEF_WORDS = ("brief", "konten", "content", "campaign", "kampanye")
_MESSAGE_WORDS = ("pesan", "klien", "client", "message", "pelanggan", "customer")
_PUBLISH_WORDS = ("posting", "publish", "publikasi", "instagram", "tiktok", "sosial", "social")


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
        steps = ", ".join(p.name for p in proposals)
        text = (
            "Rencana simulasi dari provider scripted (bukan Claude). "
            f"Langkah yang diusulkan: {steps}. Langkah berisiko menunggu persetujuan manusia."
        )
        usage = TokenUsage(input_tokens=len(request.user_message) // 4, output_tokens=200)
        return PlanResponse(
            stop_reason="tool_use",
            text=text,
            proposals=tuple(proposals),
            usage=usage,
            model_id=SCRIPTED_MODEL_ID,
        )

    async def aclose(self) -> None:
        return None
