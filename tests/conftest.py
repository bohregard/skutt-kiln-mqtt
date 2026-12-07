"""Shared test helpers: a publisher that records messages, and a clock that the test moves."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from skutt_kiln_mqtt.discovery import Topics
from skutt_kiln_mqtt.forwarder import Forwarder, PublishError
from skutt_kiln_mqtt.tracker import Tracker

FIXTURES = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 12, 5, 18, 29, 9, tzinfo=UTC)


class RecordingPublisher:
    """Records each message. While `connected` is False, publish fails as a real broker loss does."""

    def __init__(self) -> None:
        self.connected = True
        self.messages: list[tuple[str, str, bool]] = []

    async def publish(self, topic: str, payload: str, retain: bool = True) -> None:
        if not self.connected:
            raise PublishError("not connected")
        self.messages.append((topic, payload, retain))

    def last(self, topic: str) -> dict | str:
        payload = [p for t, p, _ in self.messages if t == topic][-1]
        try:
            return json.loads(payload)
        except ValueError:
            return payload

    def topics(self) -> list[str]:
        return [t for t, _, _ in self.messages]


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def complete_body(**status) -> bytes:
    body = json.loads((FIXTURES / "upload_complete.json").read_text())
    body["status"].update(status)
    return json.dumps(body).encode()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def publisher():
    return RecordingPublisher()


@pytest.fixture
def forwarder(tmp_path, publisher, clock):
    tracker = Tracker(kiln_name="Calcifer", silence=timedelta(seconds=180), state_file=tmp_path / "state.json")
    return Forwarder(tracker, publisher, Topics("skutt_kiln", "homeassistant"), "1.0.0", clock=clock)
