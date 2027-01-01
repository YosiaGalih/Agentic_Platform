"""A person with a browser and a telephone in front of the real login server.

The server marks its cookies ``Secure`` although the test speaks plain HTTP to 127.0.0.1, as browsers allow
there; httpx does not, so this browser keeps the cookies itself.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import os
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import urljoin

import httpx

LOGIN_URL: Final = os.environ.get("TEST_LOGIN_URL", "http://127.0.0.1:58080")
ADMIN_CLIENT: Final = "kbt-login-admin"
ADMIN_SECRET: Final = os.environ.get("TEST_LOGIN_SECRET", "kbt-test-login-secret-0123456789")


def code_for(key: str, step: int = 0) -> str:
    """What an authenticator application shows (RFC 6238); ``step`` 1 is the code after the present one."""
    counter = struct.pack(">Q", int(time.time()) // 30 + step)
    digest = hmac.new(key.encode(), counter, hashlib.sha1).digest()
    at = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[at : at + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


@dataclass(frozen=True)
class Page:
    status: int
    text: str
    url: str

    @property
    def heading(self) -> str:
        found = re.search(r"<h1[^>]*>(.*?)</h1>", self.text, re.S)
        return " ".join(re.sub(r"<[^>]+>", "", found.group(1)).split()) if found else ""

    @property
    def fields(self) -> list[str]:
        return re.findall(r'<input[^>]*name="([^"]+)"', self.text)

    @property
    def form(self) -> str:
        found = re.search(r'<form[^>]*action="([^"]+)"', self.text)
        assert found, f"no form on {self.heading!r}"
        return urljoin(self.url, html.unescape(found.group(1)))

    @property
    def says(self) -> str:
        shown = re.sub(r"<(script|style)\b.*?</\1>", " ", self.text, flags=re.S | re.I)
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", shown)).split())


@dataclass
class Person:
    """Follows the login server's pages. What ``opens`` and ``sends`` return is a ``Page`` of the login
    server, or the address of the application it sent the browser back to."""

    key: str = ""  # shared with the telephone when the code is set up
    _cookies: dict[str, str] = field(default_factory=dict)

    async def opens(self, url: str) -> Page | str:
        return await self._go("GET", url)

    async def sends(self, page: Page | str, **values: str) -> Page | str:
        assert isinstance(page, Page), f"already back at {page}"
        return await self._go("POST", page.form, values)

    async def sets_up_the_code(self, page: Page | str, *, step: int) -> Page | str:
        assert isinstance(page, Page)
        found = re.search(r'name="totpSecret" value="([^"]+)"', page.text)
        assert found, page.heading
        self.key = html.unescape(found.group(1))
        return await self.sends(page, totp=code_for(self.key, step), totpSecret=self.key, userLabel="Telepon")

    async def signs_in(self, url: str, email: str, password: str, *, step: int) -> Page | str:
        page = await self.sends(await self.opens(url), username=email, password=password)
        return await self.sends(page, otp=code_for(self.key, step))

    async def _go(self, method: str, url: str, form: dict[str, str] | None = None) -> Page | str:
        async with httpx.AsyncClient(trust_env=False, timeout=30) as http:
            for _ in range(10):
                kept = "; ".join(f"{name}={value}" for name, value in self._cookies.items())
                answer = await http.request(method, url, data=form, headers={"Cookie": kept})
                http.cookies.clear()
                for cookie in answer.headers.get_list("set-cookie"):
                    name, value = cookie.split(";")[0].split("=", 1)
                    if "Max-Age=0" in cookie:
                        self._cookies.pop(name, None)
                    else:
                        self._cookies[name] = value
                if not answer.is_redirect:
                    return Page(answer.status_code, answer.text, str(answer.url))
                method, url, form = "GET", urljoin(url, answer.headers["location"]), None
                if not url.startswith(LOGIN_URL):
                    return url
        raise AssertionError("too many redirects")
