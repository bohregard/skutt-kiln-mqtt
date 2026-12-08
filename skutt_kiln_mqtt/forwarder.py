"""From one upload to the MQTT messages: the raw upload, the discovery message and the state.

The forwarder never raises to the HTTP side: the kiln must always get its reply. When MQTT is
down, the tracker keeps the state, and `republish` sends it again after the reconnect.

During a firing the kiln sends encoded uploads. Each one marks the kiln as firing. With a KilnLink
login, each one also goes on a queue: one worker sends it to the cloud, then reads the decoded
values back and records them as a normal upload. The HTTP side never waits for the cloud.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from .discovery import Topics, discovery_message, state_message
from .kilnlink import KilnLinkError, to_upload
from .model import UploadError, is_encoded
from .tracker import Tracker

_LOGGER = logging.getLogger(__name__)
# The cloud refused an upload that was 19 s old ("Data Error from kilnE3"), so older ones are dropped.
RELAY_MAX_AGE = timedelta(seconds=15)
# The view must show the relayed upload; older views are not live data.
VIEW_MAX_AGE = timedelta(minutes=2)
QUEUE_SIZE = 10


class PublishError(Exception):
    """The message did not go to the broker."""


class Publisher(Protocol):
    connected: bool

    async def publish(self, topic: str, payload: str, retain: bool = True) -> None: ...


class Cloud(Protocol):
    async def relay(self, body: bytes) -> int: ...

    async def kilns(self) -> list[dict]: ...


def _iso(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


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
        clock: Callable[[], datetime] = _utcnow, cloud: Cloud | None = None,
    ) -> None:
        self._tracker = tracker
        self._publisher = publisher
        self._topics = topics
        self._version = version
        self._clock = clock
        self._sent_discovery: dict[str, str] = {}
        self._sent_state: dict[str, str] = {}
        self._cloud = cloud
        self._queue: asyncio.Queue[tuple[bytes, datetime]] = asyncio.Queue(QUEUE_SIZE)

    async def receive(self, body: bytes, client: str) -> None:
        """Record one upload and publish what changed."""
        at = self._clock()
        if is_encoded(body):
            await self._encoded(body, at)
            return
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

    async def _encoded(self, body: bytes, at: datetime) -> None:
        self._tracker.encoded(at)
        await self._send_states(at)
        if self._cloud is None:
            return
        try:
            self._queue.put_nowait((body, at))
        except asyncio.QueueFull:
            _LOGGER.warning("Relay queue full: an encoded upload is not sent to KilnLink")

    async def relay_worker(self) -> None:
        """Send each encoded upload to KilnLink, in sequence, until cancelled."""
        while True:
            body, at = await self._queue.get()
            await self._relay(body, at)

    async def relay_pending(self) -> None:
        """Send the encoded uploads that wait now (for tests and for a clean stop)."""
        while not self._queue.empty():
            await self._relay(*self._queue.get_nowait())

    async def _relay(self, body: bytes, at: datetime) -> None:
        if self._cloud is None:
            return
        if self._clock() - at > RELAY_MAX_AGE:
            _LOGGER.warning("Encoded upload from %s not relayed: too old", at.isoformat())
            return
        try:
            status = await self._cloud.relay(body)
        except KilnLinkError as err:
            _LOGGER.warning("KilnLink %s", err)
            return
        if not 200 <= status < 300:
            _LOGGER.warning("KilnLink relay: HTTP %s", status)
            return
        try:
            kilns = await self._cloud.kilns()
        except KilnLinkError as err:
            _LOGGER.warning("KilnLink %s", err)
            return
        now = self._clock()
        for kiln in kilns:
            upload = to_upload(kiln)
            updated = _iso(kiln.get("updatedAt"))
            if upload is None or updated is None or now - updated > VIEW_MAX_AGE:
                _LOGGER.info("KilnLink view not used: not updated since %s", kiln.get("updatedAt"))
                continue
            serial = self._tracker.upload(upload, now)
            _LOGGER.info("KilnLink: %s %s, %s", upload["status"].get("mode"), upload["status"].get("t2"),
                         upload["status"].get("firing", {}).get("step"))
            await self._send(self._topics.upload(serial), json.dumps(
                {"received_at": now.isoformat(), "client": "kilnlink", "upload": upload}))
            await self._send_discovery(serial)
            await self._send_state(serial, now)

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
