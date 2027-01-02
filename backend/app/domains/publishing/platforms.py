"""The platforms a post may go to and the addresses their posts have."""

from __future__ import annotations

import re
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
    INSTAGRAM = "instagram"


@dataclass(frozen=True)
class PlatformRules:
    name: str
    hosts: frozenset[str]
    upload_pages: tuple[str, ...]  # open in the browser when a person copies an address: never a post
    account_pages: re.Pattern[str]  # what a person copies who did not open the post itself
    short_hosts: frozenset[str] = frozenset()  # every address there leads to one post
    asked_pages: frozenset[str] = frozenset()  # a post only with the question that names it


PLATFORMS: Final[Mapping[SocialPlatform, PlatformRules]] = MappingProxyType(
    {
        SocialPlatform.FACEBOOK: PlatformRules(
            "Facebook",
            frozenset({"www.facebook.com", "facebook.com", "m.facebook.com", "web.facebook.com", "fb.watch"}),
            ("/reels/create",),
            re.compile(r"/[^/]+(/(about|photos|posts|reels|videos))?|/people/[^/]+/[^/]+", re.IGNORECASE),
            short_hosts=frozenset({"fb.watch"}),
            asked_pages=frozenset(
                {"/permalink.php", "/photo", "/photo.php", "/story.php", "/video.php", "/watch"}
            ),
        ),
        SocialPlatform.TIKTOK: PlatformRules(
            "TikTok",
            frozenset({"www.tiktok.com", "tiktok.com", "m.tiktok.com", "vt.tiktok.com", "vm.tiktok.com"}),
            ("/tiktokstudio", "/upload"),
            re.compile(r"/@[^/]+"),
        ),
        SocialPlatform.INSTAGRAM: PlatformRules(
            "Instagram",
            frozenset({"www.instagram.com", "instagram.com"}),
            ("/create",),
            re.compile(r"/[^/]+(/(reels|tagged))?", re.IGNORECASE),
        ),
    }
)


def clean_post_url(platform: SocialPlatform, value: str) -> str:
    """The address of a post on this platform, to be shown and never opened by the server. Its scheme and host
    come back in small letters, the way they are compared."""
    address = value.strip()
    refused = TextRejected("POST_URL_INVALID")
    # Printable ASCII without a backslash: browsers read "\\" as "/", so the host could be another one.
    if len(address) > POST_URL_MAX or not all("!" <= char <= "~" and char != "\\" for char in address):
        raise refused
    try:
        parts = urlsplit(address)
    except ValueError:
        raise refused from None
    rules, host = PLATFORMS[platform], parts.netloc.lower()
    # The whole authority is compared, so credentials and a port are refused with every other host.
    if parts.scheme != "https" or host not in rules.hosts:
        raise refused
    path = parts.path.rstrip("/")
    if not path or any(path == page or path.startswith(page + "/") for page in rules.upload_pages):
        raise refused
    asked = path in rules.asked_pages and parts.query != ""
    if host not in rules.short_hosts and not asked and rules.account_pages.fullmatch(path):
        raise refused
    return parts._replace(netloc=host).geturl()
