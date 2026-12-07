"""From one upload to the MQTT messages: the raw upload, the discovery message and the state.

The forwarder never raises to the HTTP side: the kiln must always get its reply. When MQTT is
down, the tracker keeps the state, and `republish` sends it again after the reconnect.
"""
from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from .discovery import Topics, discovery_message, state_message
from .model import UploadError
from .tracker import Tracker

_LOGGER = logging.getLogger(__name__)


class PublishError(Exception):
    """The message did not go to the broker."""


class Publisher(Protocol):
    connected: bool

    async def publish(self, topic: str, payload: str, retain: bool = True) -> None: ...


def _text(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return "base64:" + base64.b64encode(body).decode()


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Forwarder:
    def __init__(
        self, tracker: Tracker, publisher: Publisher, topics: Topics, version: str,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._tracker = tracker
        self._publisher = publisher
        self._topics = topics
        self._version = version
        self._clock = clock
        self._sent_discovery: dict[str, str] = {}
        self._sent_state: dict[str, str] = {}

    async def receive(self, body: bytes, client: str) -> None:
        """Record one upload and publish what changed."""
        at = self._clock()
        try:
            serial = self._tracker.upload(body, at)
        except UploadError as err:
            _LOGGER.warning("Unreadable upload from %s: %s", client, err)
            self._tracker.unreadable(at)
            await self._send(self._topics.unparsed, json.dumps(
                {"received_at": at.isoformat(), "client": client, "upload": _text(body)}))
            await self._send_states(at)
            return
        await self._send(self._topics.upload(serial), json.dumps(
            {"received_at": at.isoformat(), "client": client, "upload": json.loads(body)}))
        await self._send_discovery(serial)
        await self._send_state(serial, at)

    async def tick(self) -> None:
        """Publish each state that changed with time (for example, the change to "Off")."""
        await self._send_states(self._clock())

    async def republish(self) -> None:
        """Publish discovery and state for all kilns again, for example after an MQTT reconnect."""
        self._sent_discovery.clear()
        self._sent_state.clear()
        now = self._clock()
        for serial in self._tracker.serials():
            await self._send_discovery(serial)
            await self._send_state(serial, now)

    async def _send_states(self, now: datetime) -> None:
        for serial in self._tracker.serials():
            await self._send_state(serial, now)

    async def _send_discovery(self, serial: str) -> None:
        t = self._tracker
        topic, payload = discovery_message(self._topics, serial, t.name(serial), t.slug(serial), t.upload_of(serial),
                                           self._version)
        text = json.dumps(payload)
        if self._sent_discovery.get(serial) != text and await self._send(topic, text):
            self._sent_discovery[serial] = text

    async def _send_state(self, serial: str, now: datetime) -> None:
        text = state_message(self._tracker.state(serial, now))
        if self._sent_state.get(serial) != text and await self._send(self._topics.state(serial), text):
            self._sent_state[serial] = text

    async def _send(self, topic: str, payload: str) -> bool:
        try:
            await self._publisher.publish(topic, payload, retain=True)
        except PublishError as err:
            _LOGGER.warning("Not published to %s: %s", topic, err)
            return False
        return True
