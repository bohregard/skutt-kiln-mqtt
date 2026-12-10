"""The KilnLink cloud: send the kiln's encoded uploads to it, and read the decoded values back.

During a firing the kiln sends {"data": "<base64>"} instead of plain JSON. Only the cloud can
decode it. The relay sends each encoded upload unchanged to kiln.bartinst.com, as the kiln does,
and the view (the API of the KilnLink app) then gives the kiln's status, config and program in
the same shape as a plain upload.

The reply to the kiln never comes from here: the forwarder sends its own fixed reply, so the cloud
cannot send commands or firmware to the kiln.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import socket
import time
from collections.abc import Callable
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

RELAY_URL = "http://kiln.bartinst.com/firings"
LOGIN_URL = "https://api.kilnlink.com/users/login"
VIEW_URL = "https://kiln.bartinst.com/kilns/view"
KILN_HEADERS = {"User-Agent": "Genesis", "Content-Type": "application/json", "Accept": "application/json"}
SOURCE = "kilnlink"
TOKEN_MARGIN = 300  # log in again when the token has less than 5 minutes left
TOKEN_FALLBACK = 3600  # if the token has no readable expiry, use it for one hour
TIMEOUT = aiohttp.ClientTimeout(total=20)


class KilnLinkError(Exception):
    """The cloud did not answer, or gave an error."""


def _expiry(token: str, issued: float) -> float:
    """The `exp` of a JWT. The signature is not checked: the token is only sent back to the cloud."""
    try:
        payload = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]
        return float(exp)
    except (IndexError, ValueError, KeyError, TypeError):
        return issued + TOKEN_FALLBACK


class KilnLink:
    def __init__(
        self, email: str, password: str, session: aiohttp.ClientSession | None, *,
        relay_url: str = RELAY_URL, login_url: str = LOGIN_URL, view_url: str = VIEW_URL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._email = email
        self._password = password
        self._session = session
        self._relay_url, self._login_url, self._view_url = relay_url, login_url, view_url
        self._clock = clock
        self._token: str | None = None
        self._expires = 0.0
        self._ids: list[str] = []

    def __repr__(self) -> str:
        return f"KilnLink({self._email!r})"

    async def relay(self, body: bytes) -> int:
        """Send one encoded upload to the cloud as the kiln does. Return the HTTP status."""
        try:
            async with self._session.post(self._relay_url, data=body, headers=KILN_HEADERS,
                                          timeout=TIMEOUT) as r:
                await r.read()
                return r.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise KilnLinkError(f"relay: {err.__class__.__name__}: {err}") from None

    async def kilns(self) -> list[dict]:
        """The kilns of the account, from the view. Log in when necessary."""
        if self._token is None or self._expires - self._clock() < TOKEN_MARGIN:
            await self._login()
        status, data = await self._view()
        if status in (401, 403):
            await self._login()
            status, data = await self._view()
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("kilns"), list):
            raise KilnLinkError(f"view: HTTP {status}")
        return [k for k in data["kilns"] if isinstance(k, dict)]

    async def _login(self) -> None:
        self._token = None
        try:
            async with self._session.post(self._login_url, data={"email": self._email, "password": self._password},
                                          timeout=TIMEOUT) as r:
                data = await r.json(content_type=None) if r.status == 200 else None
                status = r.status
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise KilnLinkError(f"login: {err.__class__.__name__}") from None
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("token"), str):
            raise KilnLinkError(f"login: HTTP {status}")
        self._token = data["token"]
        self._expires = _expiry(self._token, self._clock())
        self._ids = [str(k["id"]) for k in data.get("kiln_info") or [] if isinstance(k, dict) and "id" in k]
        _LOGGER.info("Logged in to KilnLink: %d kiln(s)", len(self._ids))

    async def _view(self) -> tuple[int, Any]:
        headers = {"x-access-token": self._token or "", "x-app-name-token": "kiln-link"}
        try:
            async with self._session.post(self._view_url, json={"ids": self._ids}, headers=headers,
                                          timeout=TIMEOUT) as r:
                data = await r.json(content_type=None) if r.status == 200 else None
                return r.status, data
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise KilnLinkError(f"view: {err.__class__.__name__}") from None


async def local_addresses(host: str) -> list[str]:
    """The addresses of `host` that are not public. A LAN DNS rewrite (as for the kiln) gives one."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    found = []
    for info in infos:
        address = info[4][0]
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global and address not in found:
            found.append(address)
    return found


def _cents(firing: dict) -> int | None:
    if isinstance(firing.get("cost_raw"), int) and not isinstance(firing.get("cost_raw"), bool):
        return firing["cost_raw"]
    try:
        return round(float(firing.get("cost")) * 100)
    except (TypeError, ValueError):
        return None


def _cone(cone):
    """The view has "Cone 05"; the kiln has "05"."""
    if isinstance(cone, str) and cone[:5].lower() == "cone ":
        return cone[5:].strip()
    return cone


def to_upload(kiln: dict) -> dict | None:
    """One kiln from the view, in the format of a plain upload. None if it has no serial number."""
    serial = kiln.get("serial_number")
    if not isinstance(serial, (str, int)) or isinstance(serial, bool) or str(serial) == "":
        return None
    status = dict(kiln.get("status") or {})
    firing = dict(status.get("firing") or {})
    firing["cost"] = _cents(firing)  # the plain upload has cents; the view has a dollar text
    status["firing"] = firing
    program = dict(kiln.get("program") or {})
    if "cone" in program:
        program["cone"] = _cone(program["cone"])
    return {
        "id": {"mac": kiln.get("mac_address"), "ser_num": str(serial)},
        "config": kiln.get("config") or {},
        "status": status,
        "program": program,
        "source": SOURCE,
        "updated_at": kiln.get("updatedAt"),
    }
