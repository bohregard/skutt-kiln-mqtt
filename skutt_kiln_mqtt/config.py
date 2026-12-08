"""The configuration, from environment variables. See the README for each variable."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    """An environment variable has a value that is not correct."""


def _set(value: str) -> frozenset[str]:
    return frozenset(v.strip() for v in value.split(",") if v.strip())


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    value = env.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError(f"{name} must be a number, not {value!r}") from None


@dataclass(frozen=True)
class Config:
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str | None
    mqtt_password: str | None = field(repr=False)
    topic_prefix: str
    discovery_prefix: str
    kiln_name: str
    allowed_clients: frozenset[str]
    silence_seconds: int
    listen_port: int
    state_file: Path
    publish_paths: frozenset[str]
    reply_paths: frozenset[str]
    kilnlink_email: str | None = None
    kilnlink_password: str | None = field(default=None, repr=False)

    @property
    def kilnlink(self) -> bool:
        """True when encoded uploads go to KilnLink and the decoded values come back."""
        return bool(self.kilnlink_email and self.kilnlink_password)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        return cls(
            mqtt_host=env.get("MQTT_HOST") or "mqtt",
            mqtt_port=_int(env, "MQTT_PORT", 1883),
            mqtt_username=env.get("MQTT_USERNAME") or None,
            mqtt_password=env.get("MQTT_PASSWORD") or None,
            topic_prefix=env.get("TOPIC_PREFIX") or "skutt_kiln",
            discovery_prefix=env.get("DISCOVERY_PREFIX") or "homeassistant",
            kiln_name=env.get("KILN_NAME") or "Kiln",
            allowed_clients=_set(env.get("ALLOWED_CLIENTS", "")),
            silence_seconds=_int(env, "SILENCE_SECONDS", 180),
            listen_port=_int(env, "LISTEN_PORT", 80),
            state_file=Path(env.get("STATE_FILE") or "/data/state.json"),
            publish_paths=_set(env.get("PUBLISH_PATHS") or "/firings"),
            reply_paths=_set(env.get("REPLY_PATHS") or "/firings,/ingestion"),
            kilnlink_email=env.get("KILNLINK_EMAIL") or None,
            kilnlink_password=env.get("KILNLINK_PASSWORD") or None,
        )
