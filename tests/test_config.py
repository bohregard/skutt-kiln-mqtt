"""The configuration from environment variables."""
import pytest

from skutt_kiln_mqtt.config import Config, ConfigError


def test_the_defaults():
    c = Config.from_env({})
    assert (c.mqtt_host, c.mqtt_port, c.mqtt_username, c.mqtt_password) == ("mqtt", 1883, None, None)
    assert (c.topic_prefix, c.discovery_prefix, c.kiln_name) == ("skutt_kiln", "homeassistant", "Kiln")
    assert c.allowed_clients == frozenset()
    assert (c.silence_seconds, c.listen_port, str(c.state_file)) == (180, 80, "/data/state.json")
    assert c.publish_paths == frozenset({"/firings"})
    assert c.reply_paths == frozenset({"/firings", "/ingestion"})


def test_values_from_the_environment():
    c = Config.from_env({
        "MQTT_HOST": "broker", "MQTT_PORT": "1884", "MQTT_USERNAME": "mqtt", "MQTT_PASSWORD": "secret",
        "KILN_NAME": "Calcifer", "ALLOWED_CLIENTS": " 192.168.10.204, 10.0.0.5 ,", "SILENCE_SECONDS": "240",
        "LISTEN_PORT": "8080", "STATE_FILE": "/tmp/s.json", "PUBLISH_PATHS": "/firings,/ingestion",
    })
    assert (c.mqtt_host, c.mqtt_port, c.mqtt_username, c.mqtt_password) == ("broker", 1884, "mqtt", "secret")
    assert c.kiln_name == "Calcifer"
    assert c.allowed_clients == frozenset({"192.168.10.204", "10.0.0.5"})
    assert (c.silence_seconds, c.listen_port, str(c.state_file)) == (240, 8080, "/tmp/s.json")
    assert c.publish_paths == frozenset({"/firings", "/ingestion"})


def test_an_empty_password_is_no_password():
    assert Config.from_env({"MQTT_PASSWORD": ""}).mqtt_password is None


@pytest.mark.parametrize("name", ["MQTT_PORT", "SILENCE_SECONDS", "LISTEN_PORT"])
def test_a_number_that_is_not_correct(name):
    with pytest.raises(ConfigError, match=name):
        Config.from_env({name: "ten"})


def test_the_password_does_not_show_in_the_text_of_the_config():
    assert "secret" not in repr(Config.from_env({"MQTT_PASSWORD": "secret"}))
