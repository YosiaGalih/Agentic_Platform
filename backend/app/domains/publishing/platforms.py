"""The platforms a video may go to and the addresses their posts have."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final
from urllib.parse import urlsplit

from app.domains.stock.text import TextRejected

POST_URL_MAX: Final = 500


class SocialPlatform(StrEnum):
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"


@dataclass(frozen=True)
class PlatformRules:
    name: str
    hosts: frozenset[str]


PLATFORMS: Final[Mapping[SocialPlatform, PlatformRules]] = MappingProxyType(
    {
        SocialPlatform.FACEBOOK: PlatformRules(
            "Facebook",
            frozenset({"www.facebook.com", "facebook.com", "m.facebook.com", "web.facebook.com", "fb.watch"}),
        ),
        SocialPlatform.TIKTOK: PlatformRules(
            "TikTok",
            frozenset({"www.tiktok.com", "tiktok.com", "m.tiktok.com", "vt.tiktok.com", "vm.tiktok.com"}),
        ),
    }
)


def clean_post_url(platform: SocialPlatform, value: str) -> str:
    """The address of a post on this platform, to be shown and never opened by the server."""
    address = value.strip()
    refused = TextRejected("POST_URL_INVALID")
    # Printable ASCII without a backslash: browsers read "\\" as "/", so the host could be another one.
    if len(address) > POST_URL_MAX or not all("!" <= char <= "~" and char != "\\" for char in address):
        raise refused
    try:
        parts = urlsplit(address)
    except ValueError:
        raise refused from None
    # The whole authority is compared, so credentials and a port are refused with every other host.
    if parts.scheme != "https" or parts.netloc.lower() not in PLATFORMS[platform].hosts:
        raise refused
    if len(parts.path.strip("/")) == 0:
        raise refused
    return address
