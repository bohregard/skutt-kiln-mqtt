"""The MQTT connection: reconnect, the status topic, and the last will.

On each connect the status topic becomes "online" (retained) and `on_connect` runs, so the
forwarder can publish discovery and state again. If the connection stops without a clean
close, the broker sends the last will: "offline". HA then shows the kiln entities as
unavailable.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import aiomqtt

from .forwarder import PublishError

_LOGGER = logging.getLogger(__name__)
ONLINE, OFFLINE = "online", "offline"


class MqttPublisher:
    def __init__(
        self, host: str, port: int, username: str | None, password: str | None, status_topic: str,
        on_connect: Callable[[], Awaitable[None]], retry_seconds: float = 5,
    ) -> None:
        self.connected = False
        self._host, self._port = host, port
        self._username, self._password = username, password
        self._status = status_topic
        self._on_connect = on_connect
        self._retry = retry_seconds
        self._client: aiomqtt.Client | None = None

    async def run(self) -> None:
        """Keep a connection to the broker until the task is cancelled."""
        will = aiomqtt.Will(self._status, OFFLINE, qos=1, retain=True)
        while True:
            try:
                async with aiomqtt.Client(
                    self._host, self._port, username=self._username, password=self._password,
                    identifier="skutt-kiln-mqtt", will=will, keepalive=30,
                ) as client:
                    self._client = client
                    await client.publish(self._status, ONLINE, qos=1, retain=True)
                    self.connected = True
                    _LOGGER.info("Connected to MQTT at %s:%s", self._host, self._port)
                    await self._on_connect()
                    # No subscriptions: this only ends when the connection stops.
                    async for _ in client.messages:
                        pass
            except aiomqtt.MqttError as err:
                if self.connected:
                    _LOGGER.warning("MQTT connection lost: %s", err)
                else:
                    _LOGGER.warning("Cannot connect to MQTT at %s:%s: %s", self._host, self._port, err)
            finally:
                self.connected = False
                self._client = None
            await asyncio.sleep(self._retry)

    async def publish(self, topic: str, payload: str, retain: bool = True) -> None:
        client = self._client
        if not self.connected or client is None:
            raise PublishError("MQTT is not connected")
        try:
            await client.publish(topic, payload, qos=1, retain=retain)
        except aiomqtt.MqttError as err:
            raise PublishError(str(err)) from err

    async def close(self) -> None:
        """A clean stop: set the status to "offline" (the broker does not send the will then)."""
        client = self._client
        if self.connected and client is not None:
            try:
                await client.publish(self._status, OFFLINE, qos=1, retain=True)
            except aiomqtt.MqttError as err:
                _LOGGER.warning("Cannot set the status offline: %s", err)
        self.connected = False
