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
