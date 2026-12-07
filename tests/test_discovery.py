"""The HA discovery message and the state JSON. tests/ha proves them in the real HA MQTT integration."""
import json
from datetime import UTC, datetime
from pathlib import Path

from skutt_kiln_mqtt.discovery import Topics, discovery_message, state_message
from skutt_kiln_mqtt.model import parse_upload

FIXTURES = Path(__file__).parent / "fixtures"
TOPICS = Topics(prefix="skutt_kiln", discovery="homeassistant")
SINGLE_ZONE_KEYS = {
    "temperature", "status", "set_point", "peak_temperature", "step", "time_remaining", "firing_time",
    "hold_time", "estimated_end", "firing_started", "firing_ended", "firing_cost", "program", "firings",
    "firing", "problem", "online", "last_upload", "board_temperature", "amps_1", "amps_2", "amps_3",
    "no_load_voltage", "full_load_voltage", "error_code",
}


def upload(**config):
    body = json.loads((FIXTURES / "upload_complete.json").read_text())
    body["config"].update(config)
    return parse_upload(body)


def test_topics():
    assert TOPICS.state("100000001") == "skutt_kiln/100000001/state"
    assert TOPICS.upload("100000001") == "skutt_kiln/100000001/upload"
    assert TOPICS.status == "skutt_kiln/status"
    assert TOPICS.unparsed == "skutt_kiln/unparsed"


def test_the_discovery_topic_and_device():
    topic, payload = discovery_message(TOPICS, "100000001", "Calcifer", "calcifer", upload(), "1.0.0")
    assert topic == "homeassistant/device/skutt_kiln_100000001/config"
    dev = payload["device"]
    assert dev["identifiers"] == ["skutt_kiln_100000001"]
    assert dev["name"] == "Calcifer"
    assert dev["sw_version"] == "SDI-1.14.0"
    assert dev["serial_number"] == "100000001"
    assert dev["connections"] == [["mac", "a1:b2:c3:d4:e5:f6"]]
    assert payload["state_topic"] == "skutt_kiln/100000001/state"
    assert payload["availability_topic"] == "skutt_kiln/status"


def test_a_single_zone_kiln_has_no_zone_entities():
    _, payload = discovery_message(TOPICS, "100000001", "Calcifer", "calcifer", upload(), "1.0.0")
    assert set(payload["components"]) == SINGLE_ZONE_KEYS


def test_a_three_zone_kiln_has_zone_entities():
    _, payload = discovery_message(TOPICS, "100000001", "Calcifer", "calcifer", upload(num_zones=3), "1.0.0")
    assert set(payload["components"]) == SINGLE_ZONE_KEYS | {"zone_1", "zone_2", "zone_3"}


def test_entity_ids_and_unique_ids_use_the_slug_and_the_key():
    _, payload = discovery_message(TOPICS, "100000001", "Calcifer", "calcifer", upload(), "1.0.0")
    c = payload["components"]
    assert c["temperature"]["default_entity_id"] == "sensor.calcifer_temperature"
    assert c["firing"]["default_entity_id"] == "binary_sensor.calcifer_firing"
    assert c["temperature"]["unique_id"] == "skutt_kiln_100000001_temperature"


def test_the_temperature_unit_follows_the_kiln_scale():
    _, f = discovery_message(TOPICS, "1", "K", "k", upload(), "1.0.0")
    _, c = discovery_message(TOPICS, "1", "K", "k", upload(t_scale="C"), "1.0.0")
    assert f["components"]["temperature"]["unit_of_measurement"] == "°F"
    assert c["components"]["temperature"]["unit_of_measurement"] == "°C"
    assert c["components"]["peak_temperature"]["unit_of_measurement"] == "°C"


def test_the_state_json_writes_times_as_iso_and_unknown_as_null():
    text = state_message({"temperature": None, "last_upload": datetime(2026, 12, 5, 18, 29, 9, tzinfo=UTC),
                          "firing": True})
    assert json.loads(text) == {"temperature": None, "last_upload": "2026-12-05T18:29:09+00:00", "firing": True}
