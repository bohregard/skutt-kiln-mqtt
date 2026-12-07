"""The HTTP side. The kiln posts to /firings (Bartlett) and /ingestion (Skutt) each minute.

Each allowed POST gets the same reply as both clouds sent on 2026-12-05, also when MQTT is down,
so the kiln never notices a difference. Only the paths in `publish_paths` go to MQTT.
"""
from __future__ import annotations

import logging
from collections.abc import Set

from aiohttp import web

from .forwarder import Forwarder, Publisher

_LOGGER = logging.getLogger(__name__)
CLOUD_REPLY = b'{"success":true,"message":"Request to API is not encoded"}'
LOCAL = {"127.0.0.1", "::1"}


def make_app(
    forwarder: Forwarder, publisher: Publisher, *, allowed: Set[str], publish_paths: Set[str], reply_paths: Set[str]
) -> web.Application:
    async def upload(request: web.Request) -> web.Response:
        client = request.remote or ""
        if allowed and client not in allowed:
            _LOGGER.info("403 %s %s from %s", request.method, request.path, client)
            return web.Response(status=403)
        if request.path not in reply_paths and request.path not in publish_paths:
            _LOGGER.info("404 %s %s from %s", request.method, request.path, client)
            return web.Response(status=404)
        body = await request.read()
        if request.path in publish_paths:
            await forwarder.receive(body, client)
        _LOGGER.info("200 %s %s from %s (%d bytes)", request.method, request.path, client, len(body))
        return web.Response(body=CLOUD_REPLY, content_type="application/json", charset="utf-8")

    async def health(request: web.Request) -> web.Response:
        if request.remote not in LOCAL:
            return web.Response(status=403)
        return web.Response(status=200 if publisher.connected else 503)

    app = web.Application()
    app.router.add_get("/healthz", health)
    app.router.add_post("/{path:.*}", upload)
    return app
