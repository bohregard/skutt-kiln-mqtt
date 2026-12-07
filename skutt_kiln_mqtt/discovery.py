"""The Home Assistant MQTT discovery message for each kiln, and the state JSON.

One device discovery message (`<discovery>/device/skutt_kiln_<serial>/config`) declares all
entities. All entities read the same state topic. A value that is not known is null in the
state JSON; the templates give HA the payload "None", which sets the entity to unknown. All
entities are unavailable while the forwarder status topic is "offline".
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .model import Upload

REPO_URL = "https://github.com/bohregard/skutt-kiln-mqtt"


@dataclass(frozen=True)
class Topics:
    prefix: str
    discovery: str

    @property
    def status(self) -> str:
        return f"{self.prefix}/status"

    @property
    def unparsed(self) -> str:
        return f"{self.prefix}/unparsed"

    def state(self, serial: str) -> str:
        return f"{self.prefix}/{serial}/state"

    def upload(self, serial: str) -> str:
        return f"{self.prefix}/{serial}/upload"

    def config(self, serial: str) -> str:
        return f"{self.discovery}/device/skutt_kiln_{serial}/config"


def _value(key: str) -> str:
    return f"{{{{ 'None' if value_json.{key} is none else value_json.{key} }}}}"


def _flag(key: str) -> str:
    return f"{{{{ 'ON' if value_json.{key} else 'OFF' }}}}"


def _sensor(name: str, key: str, **options: Any) -> dict[str, Any]:
    return {"platform": "sensor", "name": name, "value_template": _value(key), **options}


def _binary(name: str, key: str, device_class: str, **options: Any) -> dict[str, Any]:
    return {"platform": "binary_sensor", "name": name, "value_template": _flag(key), "device_class": device_class,
            **options}


def _components(up: Upload) -> dict[str, dict[str, Any]]:
    unit = f"°{up.scale}"

    def temperature(name: str, key: str, **options: Any) -> dict[str, Any]:
        return _sensor(name, key, device_class="temperature", unit_of_measurement=unit,
                       suggested_display_precision=0, **options)

    def minutes(name: str, key: str) -> dict[str, Any]:
        return _sensor(name, key, device_class="duration", unit_of_measurement="min")

    def timestamp(name: str, key: str, **options: Any) -> dict[str, Any]:
        return _sensor(name, key, device_class="timestamp", **options)

    diagnostic = {"entity_category": "diagnostic"}
    c: dict[str, dict[str, Any]] = {
        "temperature": temperature("Temperature", "temperature", state_class="measurement"),
        "status": _sensor("Status", "status", icon="mdi:kiln", json_attributes_template=(
            "{{ {'interrupted': value_json.interrupted, 'last_upload': value_json.last_upload,"
            " 'error': value_json.error} | tojson }}")),
        "set_point": temperature("Set point", "set_point"),
        "peak_temperature": temperature("Peak temperature", "peak_temperature"),
        "step": _sensor("Step", "step", icon="mdi:stairs"),
        "time_remaining": minutes("Time remaining", "time_remaining"),
        "firing_time": minutes("Firing time", "firing_time"),
        "hold_time": minutes("Hold time", "hold_time"),
        "estimated_end": timestamp("Estimated end", "estimated_end"),
        "firing_started": timestamp("Firing started", "firing_started"),
        "firing_ended": timestamp("Firing ended", "firing_ended"),
        "firing_cost": _sensor("Firing cost", "firing_cost", device_class="monetary", unit_of_measurement="USD",
                               suggested_display_precision=2),
        "program": _sensor("Program", "program", icon="mdi:chart-timeline-variant",
                           json_attributes_template="{{ (value_json.program_info or {}) | tojson }}"),
        "firings": _sensor("Firings", "firings", state_class="total_increasing", icon="mdi:counter"),
        "firing": _binary("Firing", "firing", "running"),
        "problem": _binary("Problem", "problem", "problem"),
        "online": _binary("Online", "online", "connectivity"),
        "last_upload": timestamp("Last upload", "last_upload", **diagnostic),
        "board_temperature": temperature("Board temperature", "board_temperature", **diagnostic),
        "no_load_voltage": _sensor("No-load voltage", "no_load_voltage", device_class="voltage",
                                   unit_of_measurement="V", **diagnostic),
        "full_load_voltage": _sensor("Full-load voltage", "full_load_voltage", device_class="voltage",
                                     unit_of_measurement="V", **diagnostic),
        "error_code": _sensor("Error code", "error_code", icon="mdi:alert-circle-outline", **diagnostic),
    }
    for n in (1, 2, 3):
        c[f"amps_{n}"] = _sensor(f"Amps {n}", f"amps_{n}", device_class="current", unit_of_measurement="A",
                                 enabled_by_default=False, **diagnostic)
    if (up.num_zones or 1) > 1:
        for n in (1, 2, 3):
            c[f"zone_{n}"] = temperature(f"Zone {n}", f"zone_{n}", state_class="measurement")
    return c


def _mac(mac: str | None) -> list[list[str]]:
    if not mac or len(mac) != 12:
        return []
    return [["mac", ":".join(mac[i:i + 2] for i in range(0, 12, 2)).lower()]]


def discovery_message(
    topics: Topics, serial: str, name: str, slug: str, up: Upload, version: str
) -> tuple[str, dict[str, Any]]:
    """The topic and the payload of the device discovery message for one kiln."""
    components = _components(up)
    for key, component in components.items():
        component["unique_id"] = f"skutt_kiln_{serial}_{key}"
        component["default_entity_id"] = f"{component['platform']}.{slug}_{key}"
        if "json_attributes_template" in component:
            # HA applies the attributes template only to messages on this topic.
            component["json_attributes_topic"] = topics.state(serial)
    payload = {
        "device": {
            "identifiers": [f"skutt_kiln_{serial}"],
            "name": name,
            "manufacturer": "Skutt",
            "model": "KilnMaster (Genesis)",
            "sw_version": up.firmware,
            "serial_number": serial,
            "connections": _mac(up.mac),
        },
        "origin": {"name": "skutt-kiln-mqtt", "sw_version": version, "support_url": REPO_URL},
        "components": components,
        "state_topic": topics.state(serial),
        "availability_topic": topics.status,
        "qos": 1,
    }
    return topics.config(serial), payload


def state_message(state: dict[str, Any]) -> str:
    """The state JSON: times as ISO text, values that are not known as null."""
    return json.dumps(state, default=lambda v: v.isoformat() if isinstance(v, datetime) else str(v))
