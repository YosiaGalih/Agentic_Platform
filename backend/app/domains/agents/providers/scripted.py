"""Deterministic stand-in for Claude, for local development and end-to-end tests only.

Configuration validation refuses it in staging/production. Its plans are clearly labelled as simulated so
nobody mistakes them for model output.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domains.agents.pricing import SCRIPTED_MODEL_ID, TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ToolProposal
from app.domains.kopi.placeholders import says_a_figure
from app.domains.marketing.ai_text import says_a_figure as draft_says_a_figure

_BRIEF_WORDS = ("brief", "konten", "content", "campaign", "kampanye")
_SCENE_SECONDS = Decimal(5)  # the longest scene the simulator plans
_MIN_SCENE_SECONDS = Decimal("0.5")
_MAX_SCENES = 30
_MESSAGE_WORDS = ("pesan", "klien", "client", "message", "pelanggan", "customer")
_SOCIAL_WORDS = frozenset(
    {"posting", "kiriman", "konten", "publikasikan", "instagram", "facebook", "tiktok", "sosial"}
)
_PLATFORMS = ("instagram", "facebook", "tiktok")
# What the task says to do, not what a post is about.
_NOT_A_SUBJECT = _SOCIAL_WORDS | {
    "ide",
    "draf",
    "media",
    "buat",
    "buatkan",
    "tulis",
    "untuk",
    "di",
    "seminggu",
}
_IDEA_ANGLES = (
    ("di balik bar", "Perlihatkan orang yang menyiapkannya."),
    ("cerita meja favorit", "Ajak pembaca bercerita tentang sudut kesukaannya."),
    ("suasana gerai", "Potret tenang sebelum gerai ramai."),
)
_IDEA_WORDS = frozenset({"ide", "idea", "ideas", "konsep"})  # whole words: "video" holds the letters of "ide"
_COUNTS = {"satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5}
_IDEAS_ASKED = re.compile(
    r"\b(\d{1,2}|" + "|".join(_COUNTS) + r")\s+(?:ide|idea|ideas|konsep)\b", re.IGNORECASE
)
# One scene per idea, so several ideas for one task differ as the task asks.
_IDEA_SCENES = (
    "tampak dekat cahaya pagi",
    "malam hari gerak lambat",
    "dari atas siang terik",
    "hujan dengan latar buram",
    "siluet menjelang senja",
)
_MAX_IDEAS = len(_IDEA_SCENES)
_INVOICE_WORDS = frozenset({"tagihan", "invoice", "pelunasan"})
_COVER_WORDS = frozenset({"pengantar"})  # a cover note for a preview; "soal preview" is an update
_NEW_PRICE = re.compile(r"\bharga jual\D{0,20}?(\d{4,7})\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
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
        proposals += _marketing(request.snapshot, title)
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
        # Like a model, it can only call the tools it was offered (``tools.offered_tools``): sending, for
        # example, is offered only outside Client Services, where a person sends the drafted text by hand.
        offered = {tool.get("name") for tool in request.tools}
        proposals = [p for p in proposals if p.name in offered]
        steps = ", ".join(p.name for p in proposals) or "tidak ada"
        text = (
            "Rencana simulasi dari provider scripted (bukan Claude). "
            f"Langkah yang diusulkan: {steps}. Langkah berisiko menunggu persetujuan manusia."
        )
        if any(p.name == "draft_social_post" for p in proposals):
            followed = dict.fromkeys(title for _, title in _house_rules(request.snapshot).values())
            text += "".join(f" Mengikuti dokumen \u201c{title}\u201d." for title in followed)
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


def _asked(snapshot: Mapping[str, Any]) -> str:
    """What the task says, title and description."""
    task: Mapping[str, Any] = snapshot.get("task") or {}
    return f"{task.get('title') or ''}\n{task.get('description') or ''}"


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
        asked = _asked(snapshot)
        if not _IDEA_WORDS & {word.lower() for word in _words(asked)}:
            return []
        subject = _cut([word for word in _words(title) if word.lower() not in _IDEA_WORDS], 100) or "Klip"
        count = _idea_count(asked, snapshot.get("automation"))
        titles = [f"Ide: {subject}"]
        if count > 1:
            titles = [f"Ide {n}: {subject} {scene}" for n, scene in enumerate(_IDEA_SCENES[:count], start=1)]
        return [
            ToolProposal(
                "create_stock_idea_draft",
                {
                    "title": idea_title,
                    "concept": f"Klip stock untuk {idea_title}",
                    "shot_notes": None,
                    "keywords_seed": list(dict.fromkeys(w.lower() for w in _words(title)))[:20],
                    "target_platforms": ["adobe_stock"],
                    "priority": "MEDIUM",
                    "rationale": "Simulasi provider scripted (bukan Claude), tanpa data pasar.",
                },
            )
            for idea_title in titles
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


def _idea_count(asked: str, automation: object) -> int:
    """As many ideas as the task names ("3 ide", "dua ide"); when it names none, one for a person and as many
    as it allows for an automated run."""
    allowed = automation.get("max_proposals") if isinstance(automation, Mapping) else None
    limit = allowed if isinstance(allowed, int) else _MAX_IDEAS
    found = _IDEAS_ASKED.search(asked)
    if found is None:
        return limit if isinstance(allowed, int) else 1
    named = found.group(1).lower()
    return max(1, min(_COUNTS.get(named) or int(named), limit))


def _named(rows: Sequence[Mapping[str, Any]], asked: str) -> list[Mapping[str, Any]]:
    """The catalog rows whose name the task mentions."""
    text = asked.casefold()
    return [row for row in rows if row.get("name") and str(row["name"]).casefold() in text]


def _cost_changes(items: Sequence[Mapping[str, Any]], asked: str) -> list[dict[str, Any]]:
    """ "Susu UHT naik 10 persen", "Susu UHT turun 5%"."""
    changes = []
    for item in _named(items, asked):
        name = re.escape(str(item["name"]))
        found = re.search(name + r"\s+(naik|turun)\s+(\d{1,2})\s*(?:%|persen)", asked, re.IGNORECASE)
        if found is not None:
            sign = 1 if found.group(1).lower() == "naik" else -1
            changes.append({"item_code": str(item["code"]), "percent": sign * int(found.group(2))})
    return changes


def _summary_date(asked: str, today: str) -> str:
    """The date the task names, "kemarin", or the catalog's business date."""
    try:
        for named in _ISO_DATE.findall(asked):
            return date.fromisoformat(named).isoformat()
        if "kemarin" in _words(asked.lower()):
            return (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    except ValueError:
        pass
    return today


def _kopi(snapshot: Mapping[str, Any]) -> list[ToolProposal]:
    """For a Kopi task: the HPP of the made-to-order product it names (else the first on the menu) at its
    default options, with the changes and price it names, and a summary of the day it names. Codes from the
    snapshot only; every figure a placeholder."""
    catalog = snapshot.get("kopi_catalog")
    if snapshot.get("kopi_unit") is not True or not isinstance(catalog, Mapping):
        return []
    proposals: list[ToolProposal] = []
    products = [p for p in catalog.get("products") or [] if isinstance(p, Mapping) and p.get("code")]
    racik = [p for p in products if p.get("kind") == "RACIK"]
    asked = _asked(snapshot)
    if racik:
        items = [i for i in catalog.get("items") or [] if isinstance(i, Mapping) and i.get("code")]
        price = _NEW_PRICE.search(asked)
        proposals.append(
            ToolProposal(
                "request_hpp_preview",
                {
                    "product_code": str((_named(racik, asked) or racik)[0]["code"]),
                    "option_codes": [],
                    "cost_changes": _cost_changes(items, asked),
                    "new_price": None if price is None else int(price.group(1)),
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
            "draft_kopi_daily_summary",
            {"business_date": _summary_date(asked, str(catalog.get("business_date"))), "text": text},
        )
    )
    return proposals


def _client(snapshot: Mapping[str, Any]) -> list[ToolProposal]:
    """For a task linked to a client: the message it asks for when a project is linked, else an intake draft
    that suggests the first package shown. Fixed text with placeholders only: no amount, no copied client
    text."""
    if snapshot.get("client_unit") is not True or not isinstance(snapshot.get("client"), Mapping):
        return []
    if isinstance(snapshot.get("project"), Mapping):
        asked = {word.lower() for word in _words(_asked(snapshot))}
        if asked & _INVOICE_WORDS:
            kind, body = (
                "INVOICE_REMINDER",
                "Kami mengingatkan tagihan {{nomor_invoice}} sebesar {{sisa_tagihan}}, jatuh tempo "
                "{{jatuh_tempo}}. Pembayaran ke {{rekening_tujuan}}.",
            )
        elif asked & _COVER_WORDS:
            kind, body = (
                "PREVIEW_COVER",
                "Preview video Anda siap ditinjau. Mohon kumpulkan masukan dalam satu daftar.",
            )
        else:
            kind, body = (
                "PROJECT_UPDATE",
                "Kami sedang mengerjakan video Anda dan menargetkan pengiriman pada {{tenggat}}. Kami akan "
                "mengabari begitu video siap ditinjau.",
            )
        text = f"Halo {{{{nama_klien}}}},\n\n{body}\n\nTerima kasih."
        return [ToolProposal("draft_client_message", {"kind": kind, "text": text})]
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


# The house rules plain enough for a pattern: what a text opens with, what it closes with, what something is
# called. So that a post made without a model also shows that a document was read.
_HOUSE_RULES = {
    "opens": re.compile(r'\bsapa\b[^".\n]*\bdengan "([^"\d{}#\n]{3,40})"', re.IGNORECASE),
    "closes": re.compile(r'\b(?:di)?tutup\b[^".\n]*\bdengan "([^"\d{}#\n]{3,40})"', re.IGNORECASE),
    "calls": re.compile(r'\bdisebut "([^"\d{}#\n]{3,40})"', re.IGNORECASE),
}
_RULES_OUT = re.compile(r"\b(?:jangan|dilarang|tidak|bukan|hindari|tanpa|larangan)\b", re.IGNORECASE)


def _house_rules(snapshot: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """The first of each rule in the passages of the Knowledge Base, with the title of its document. A phrase
    that is ruled out, or that a draft may not hold, is no rule."""
    found: dict[str, tuple[str, str]] = {}
    for passage in snapshot.get("company_documents") or []:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(passage.get("text", ""))):
            for name, pattern in _HOUSE_RULES.items():
                match = pattern.search(sentence)
                if match is None or name in found:
                    continue
                if _RULES_OUT.search(sentence[: match.start(1)]) or draft_says_a_figure(match[1], ()):
                    continue
                found[name] = (match[1], str(passage.get("title", "")))
    return found


def _marketing(snapshot: Mapping[str, Any], title: str) -> list[ToolProposal]:
    """For social media work of the coffee shop: ideas when the task asks for ideas, else one post. About the
    words of the task's title without its figures: a drafted text holds none."""
    shown = snapshot.get("marketing")
    if not isinstance(shown, Mapping):
        return []
    asked = _asked(snapshot).lower()
    words = set(_words(asked))
    if not words & _SOCIAL_WORDS or "brief" in words:
        return []
    kept = [word for word in _words(title) if word.lower() not in _NOT_A_SUBJECT and not says_a_figure(word)]
    subject = _cut(kept, 80) or "Hari di gerai"
    if words & _IDEA_WORDS:
        ideas = [{"title": f"{subject}: {angle}", "sentence": sentence} for angle, sentence in _IDEA_ANGLES]
        return [ToolProposal("draft_content_ideas", {"ideas": ideas})]
    product = next(iter(_named(shown.get("products") or [], asked)), None)
    campaign = next(iter(_named(shown.get("campaigns") or [], asked)), None)
    price = f" Mulai {{{{harga:{product['code']}}}}}." if product and "harga" in words else ""
    house = {name: phrase for name, (phrase, _) in _house_rules(snapshot).items()}
    opened = f"{house['opens']}, ini cerita kita. " if "opens" in house else ""
    called = f" Salam dari {house['calls']}." if "calls" in house else ""
    closed = f" {house['closes']}." if "closes" in house else ""
    return [
        ToolProposal(
            "draft_social_post",
            {
                "title": subject,
                "platform": next((name for name in _PLATFORMS if name in words), _PLATFORMS[0]),
                "caption": f"{opened}{subject}. Kami tunggu di gerai, dan ceritakan harimu."
                f"{price}{called}{closed}",
                "hashtags": ["KopiBukaTutup"],
                "picture": "Suasana gerai dengan cahaya alami.",
                "product_code": product["code"] if product else None,
                "campaign_ref": campaign["ref"] if campaign else None,
            },
        )
    ]
