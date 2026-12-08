"""From one upload to the MQTT messages: raw upload, discovery and state."""
import json

from tests.conftest import complete_body

STATE = "skutt_kiln/100000001/state"
UPLOAD = "skutt_kiln/100000001/upload"
CONFIG = "homeassistant/device/skutt_kiln_100000001/config"


async def test_an_upload_publishes_raw_discovery_and_state(forwarder, publisher):
    await forwarder.receive(complete_body(), "192.168.10.204")
    assert set(publisher.topics()) == {UPLOAD, CONFIG, STATE}
    assert all(retain for _, _, retain in publisher.messages)
    raw = publisher.last(UPLOAD)
    assert raw["received_at"] == "2026-12-05T18:29:09+00:00"
    assert raw["client"] == "192.168.10.204"
    assert raw["upload"] == json.loads(complete_body())  # the body does not change
    assert publisher.last(STATE)["status"] == "Complete"
    assert publisher.last(CONFIG)["device"]["name"] == "Calcifer"


async def test_discovery_goes_again_only_when_it_changes(forwarder, publisher, clock):
    await forwarder.receive(complete_body(), "k")
    clock.advance(60)
    await forwarder.receive(complete_body(t2=440), "k")
    assert publisher.topics().count(CONFIG) == 1
    clock.advance(60)
    await forwarder.receive(complete_body(fw="SDI-1.15.0"), "k")
    assert publisher.topics().count(CONFIG) == 2
    assert publisher.last(CONFIG)["device"]["sw_version"] == "SDI-1.15.0"


async def test_an_unreadable_upload(forwarder, publisher):
    await forwarder.receive(complete_body(), "k")
    await forwarder.receive(b"not json", "192.168.10.204")
    unparsed = publisher.last("skutt_kiln/unparsed")
    assert unparsed["client"] == "192.168.10.204"
    assert unparsed["upload"] == "not json"
    assert publisher.last(STATE)["problem"] is True


async def test_an_upload_that_is_not_text_goes_as_base64(forwarder, publisher):
    await forwarder.receive(b"\xff\xfe", "k")
    assert publisher.last("skutt_kiln/unparsed")["upload"] == "base64://4="


async def test_the_tick_publishes_the_change_to_off_once(forwarder, publisher, clock):
    await forwarder.receive(complete_body(), "k")
    clock.advance(170)
    await forwarder.tick()
    assert publisher.topics().count(STATE) == 1  # nothing changed
    clock.advance(20)
    await forwarder.tick()
    assert publisher.last(STATE)["status"] == "Off"
    clock.advance(30)
    await forwarder.tick()
    assert publisher.topics().count(STATE) == 2  # still off: no new message


async def test_mqtt_down_loses_no_upload_state(forwarder, publisher, clock):
    publisher.connected = False
    await forwarder.receive(complete_body(), "k")  # must not raise
    assert publisher.messages == []
    publisher.connected = True
    await forwarder.republish()
    assert set(publisher.topics()) == {CONFIG, STATE}
    assert publisher.last(STATE)["temperature"] == 450


async def test_republish_after_a_restart(tmp_path, publisher, clock):
    from datetime import timedelta

    from skutt_kiln_mqtt.discovery import Topics
    from skutt_kiln_mqtt.forwarder import Forwarder
    from skutt_kiln_mqtt.tracker import Tracker

    path = tmp_path / "state.json"
    first = Forwarder(Tracker("Calcifer", timedelta(seconds=180), path), publisher, Topics("skutt_kiln", "homeassistant"),
                      "1.0.0", clock=clock)
    await first.receive(complete_body(), "k")
    publisher.messages.clear()
    second = Forwarder(Tracker("Calcifer", timedelta(seconds=180), path), publisher,
                       Topics("skutt_kiln", "homeassistant"), "1.0.0", clock=clock)
    await second.republish()
    assert publisher.last(CONFIG)["device"]["name"] == "Calcifer"
    assert publisher.last(STATE)["program"] == "Cone 5 Medium"


# Encoded uploads (during a firing) and the KilnLink relay

from datetime import timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from skutt_kiln_mqtt.discovery import Topics  # noqa: E402
from skutt_kiln_mqtt.forwarder import Forwarder  # noqa: E402
from skutt_kiln_mqtt.kilnlink import KilnLinkError  # noqa: E402
from skutt_kiln_mqtt.tracker import Tracker  # noqa: E402

ENCODED = b'{"data":"2tvYtnoLH4v41anj8nBhi5pOjebgH2SVRckJm7WDrDBeQ6+ZuhQ="}'
UNPARSED = "skutt_kiln/unparsed"
VIEW = json.loads((Path(__file__).parent / "fixtures" / "kilnlink_view_firing.json").read_text())


class FakeKilnLink:
    """Stands in for KilnLink: records each relay and gives the fixture view, updated 'now'."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.relayed: list[bytes] = []
        self.relay_status = 200
        self.fail_relay = False
        self.fail_view = False
        self.view_age = timedelta(seconds=1)
        self.views = 0

    async def relay(self, body: bytes) -> int:
        if self.fail_relay:
            raise KilnLinkError("relay: no answer")
        self.relayed.append(body)
        return self.relay_status

    async def kilns(self) -> list[dict]:
        self.views += 1
        if self.fail_view:
            raise KilnLinkError("view: HTTP 500")
        kiln = json.loads(json.dumps(VIEW["kilns"][0]))
        kiln["updatedAt"] = (self.clock() - self.view_age).isoformat().replace("+00:00", "Z")
        return [kiln]


@pytest.fixture
def cloud(clock):
    return FakeKilnLink(clock)


@pytest.fixture
def relaying(tmp_path, publisher, clock, cloud):
    tracker = Tracker(kiln_name="Calcifer", silence=timedelta(seconds=180), state_file=tmp_path / "state.json")
    return Forwarder(tracker, publisher, Topics("skutt_kiln", "homeassistant"), "1.1.0", clock=clock, cloud=cloud)


async def test_an_encoded_upload_is_not_unparsed(forwarder, publisher, clock):
    await forwarder.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    await forwarder.receive(ENCODED, "k")
    assert UNPARSED not in publisher.topics()
    state = publisher.last(STATE)
    assert state["status"] == "Firing"
    assert state["problem"] is False


async def test_an_encoded_upload_without_a_cloud_is_not_relayed(forwarder, publisher, clock):
    await forwarder.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    await forwarder.receive(ENCODED, "k")
    await forwarder.relay_pending()  # nothing to do
    assert publisher.last(STATE)["status"] == "Firing"


async def test_the_relay_publishes_the_decoded_values(relaying, publisher, cloud, clock):
    await relaying.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    await relaying.receive(ENCODED, "k")
    await relaying.relay_pending()
    assert cloud.relayed == [ENCODED]  # unchanged
    state = publisher.last(STATE)
    assert state["status"] == "Firing"
    assert state["temperature"] == 135
    assert state["set_point"] == 137
    assert state["step"] == "Ramp 1 of 6"
    assert state["time_remaining"] == 21 * 60 + 29
    assert state["firing_cost"] == 0.1
    raw = publisher.last(UPLOAD)
    assert raw["client"] == "kilnlink"
    assert raw["upload"]["source"] == "kilnlink"
    assert publisher.last(CONFIG)["device"]["sw_version"] == "SDI-1.17.0"


async def test_the_first_upload_can_be_an_encoded_one(relaying, publisher, cloud):
    await relaying.receive(ENCODED, "k")
    assert publisher.messages == []  # no kiln known yet
    await relaying.relay_pending()
    assert publisher.last(STATE)["status"] == "Firing"
    assert publisher.last(CONFIG)["device"]["name"] == "Calcifer"


async def test_a_relay_that_fails_keeps_the_fallback_state(relaying, publisher, cloud, clock, caplog):
    await relaying.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    cloud.fail_relay = True
    await relaying.receive(ENCODED, "k")
    await relaying.relay_pending()
    assert cloud.views == 0
    assert publisher.last(STATE)["status"] == "Firing"
    assert "relay" in caplog.text


async def test_a_relay_that_the_cloud_refuses_reads_no_view(relaying, publisher, cloud):
    await relaying.receive(complete_body(mode="Idle"), "k")
    cloud.relay_status = 400
    await relaying.receive(ENCODED, "k")
    await relaying.relay_pending()
    assert cloud.views == 0


async def test_a_view_that_fails_keeps_the_fallback_state(relaying, publisher, cloud, clock):
    await relaying.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    cloud.fail_view = True
    await relaying.receive(ENCODED, "k")
    await relaying.relay_pending()
    assert publisher.last(STATE)["status"] == "Firing"
    assert publisher.last(STATE)["set_point"] is None


async def test_an_old_view_is_not_used(relaying, publisher, cloud, clock):
    await relaying.receive(complete_body(mode="Idle"), "k")
    clock.advance(30)
    cloud.view_age = timedelta(minutes=3)
    await relaying.receive(ENCODED, "k")
    await relaying.relay_pending()
    assert publisher.last(STATE)["set_point"] is None


async def test_an_upload_that_waited_too_long_is_not_relayed(relaying, cloud, clock):
    await relaying.receive(ENCODED, "k")
    clock.advance(20)  # the cloud refuses old uploads ("Data Error"), so they are dropped
    await relaying.relay_pending()
    assert cloud.relayed == []


async def test_the_relay_worker_runs_until_cancelled(relaying, cloud):
    import asyncio
    task = asyncio.create_task(relaying.relay_worker())
    await relaying.receive(ENCODED, "k")
    for _ in range(50):
        if cloud.relayed:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cloud.relayed == [ENCODED]
