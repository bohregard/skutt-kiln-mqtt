"""The discovery message and the state JSON in the real Home Assistant MQTT integration.

These tests run in the HA test harness (tests/ha/Dockerfile). They prove what HA makes from our
messages: the device, the entity IDs, the units, unknown values, attributes and availability.
"""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from skutt_kiln_mqtt.discovery import Topics, discovery_message, state_message
from skutt_kiln_mqtt.tracker import Tracker

FIXTURES = Path(__file__).parent.parent / "fixtures"
TOPICS = Topics(prefix="skutt_kiln", discovery="homeassistant")
T = datetime(2026, 12, 5, 18, 29, 9, tzinfo=UTC)
SERIAL = "100000001"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
async def kiln(hass, mqtt_mock):
    """Publish discovery, "online" and the state for one upload. Return a function for later states."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    tracker = Tracker(kiln_name="Calcifer", silence=timedelta(seconds=180), state_file=None)

    async def send(topic: str, payload: str) -> None:
        async_fire_mqtt_message(hass, topic, payload)
        await hass.async_block_till_done()

    async def start(upload: dict, at: datetime = T) -> None:
        serial = tracker.upload(upload, at)
        topic, payload = discovery_message(
            TOPICS, serial, tracker.name(serial), tracker.slug(serial), tracker.upload_of(serial), "1.0.0")
        await send(topic, json.dumps(payload))
        await send(TOPICS.status, "online")
        await send(TOPICS.state(serial), state_message(tracker.state(serial, at)))

    async def state_at(now: datetime) -> None:
        await send(TOPICS.state(SERIAL), state_message(tracker.state(SERIAL, now)))

    start.state_at = state_at
    start.send = send
    return start


def st(hass, entity_id: str) -> str | None:
    s = hass.states.get(entity_id)
    return s.state if s else None


async def test_the_device(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    devices = [d for d in dr.async_get(hass).devices if ("mqtt", "skutt_kiln_100000001") in d.identifiers]
    assert len(devices) == 1
    device = devices[0]
    assert (device.name, device.manufacturer, device.model, device.sw_version, device.serial_number) == (
        "Calcifer", "Skutt", "KilnMaster (Genesis)", "SDI-1.14.0", "100000001")
    assert ("mac", "a1:b2:c3:d4:e5:f6") in device.connections


async def test_a_complete_upload_in_ha(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    assert st(hass, "sensor.calcifer_temperature") == "450.0"
    assert hass.states.get("sensor.calcifer_temperature").attributes["unit_of_measurement"] == "°F"
    assert st(hass, "sensor.calcifer_status") == "Complete"
    assert st(hass, "sensor.calcifer_peak_temperature") == "2148"
    assert st(hass, "sensor.calcifer_firing_time") == "557"
    assert st(hass, "sensor.calcifer_firing_cost") == "11.33"
    assert st(hass, "sensor.calcifer_firings") == "178"
    assert st(hass, "sensor.calcifer_program") == "Cone 5 Medium"
    assert st(hass, "sensor.calcifer_last_upload") == "2026-12-05T18:29:09+00:00"
    assert st(hass, "binary_sensor.calcifer_firing") == "off"
    assert st(hass, "binary_sensor.calcifer_online") == "on"
    assert st(hass, "binary_sensor.calcifer_problem") == "off"
    # Not firing: these are unknown, not the stale values of the last firing.
    for key in ("set_point", "step", "time_remaining", "estimated_end", "hold_time", "firing_started"):
        assert st(hass, f"sensor.calcifer_{key}") == "unknown", key


async def test_the_status_and_program_attributes(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    status = hass.states.get("sensor.calcifer_status").attributes
    assert (status["interrupted"], status["last_upload"], status["error"]) == (
        False, "2026-12-05T18:29:09+00:00", "No Errors")
    program = hass.states.get("sensor.calcifer_program").attributes
    assert (program["type"], program["cone"], program["cone_step"]) == ("Custom", "5", 6)
    assert len(program["steps"]) == 6
    assert program["steps"][5] == {"temperature": 2147, "rate": 120, "hold_minutes": 7}


async def test_amps_are_disabled_by_default(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    entry = er.async_get(hass).async_get("sensor.calcifer_amps_1")
    assert entry is not None
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_a_firing_upload_in_ha(hass, kiln):
    await kiln(fixture("upload_firing.json"))
    assert st(hass, "sensor.calcifer_status") == "Firing"
    assert st(hass, "binary_sensor.calcifer_firing") == "on"
    assert st(hass, "sensor.calcifer_set_point") == "204"
    assert st(hass, "sensor.calcifer_step") == "Ramp 2 of 6"
    assert st(hass, "sensor.calcifer_time_remaining") == "468"
    assert st(hass, "sensor.calcifer_estimated_end") == "2026-12-06T02:17:09+00:00"  # T + 468 min
    assert st(hass, "sensor.calcifer_firing_started") == "2026-12-05T15:53:09+00:00"  # T - 2 h 36 min


async def test_off_after_silence(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    await kiln.state_at(T + timedelta(seconds=181))
    assert st(hass, "sensor.calcifer_status") == "Off"
    assert st(hass, "binary_sensor.calcifer_online") == "off"
    assert st(hass, "binary_sensor.calcifer_problem") == "off"
    assert st(hass, "sensor.calcifer_temperature") == "unknown"
    assert st(hass, "sensor.calcifer_program") == "Cone 5 Medium"
    assert st(hass, "sensor.calcifer_firing_cost") == "11.33"


async def test_lost_contact_during_a_firing(hass, kiln):
    await kiln(fixture("upload_firing.json"))
    await kiln.state_at(T + timedelta(seconds=181))
    assert st(hass, "binary_sensor.calcifer_firing") == "on"
    assert hass.states.get("sensor.calcifer_status").attributes["interrupted"] is True
    assert st(hass, "sensor.calcifer_time_remaining") == "unknown"


async def test_forwarder_offline_makes_everything_unavailable(hass, kiln):
    await kiln(fixture("upload_complete.json"))
    await kiln.send(TOPICS.status, "offline")
    for entity_id in ("sensor.calcifer_temperature", "sensor.calcifer_program", "binary_sensor.calcifer_online"):
        assert st(hass, entity_id) == "unavailable", entity_id
    await kiln.send(TOPICS.status, "online")
    assert st(hass, "sensor.calcifer_program") == "Cone 5 Medium"
