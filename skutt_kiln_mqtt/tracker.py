"""The state of each kiln, from its uploads and from the time since the last upload.

The kiln has no "off" message: when it is set to off, its Wi-Fi stops and the uploads stop.
After `silence` with no upload, the kiln is "Off". Live values become unknown, and values of
the last firing stay. If the last good upload said "Firing", the kiln lost contact during a
firing: `firing` stays on and `interrupted` is true until the next upload.

During a firing the kiln sends encoded uploads ({"data": ...}) that only the KilnLink cloud can
decode. Each one shows that the kiln is online and firing. The values come from the cloud, when
it is set up, as normal uploads; without them the live values are unknown.

An Idle upload sets the firing time to 0, so the values of the last firing come from the last
upload that was not Idle.

The state goes to `state_file` after each change, so a restart of the forwarder keeps it.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .estimate import upload_remaining
from .kilnlink import SOURCE as CLOUD_SOURCE  # the "source" of an upload made from the KilnLink view
from .model import Upload, parse_upload

_LOGGER = logging.getLogger(__name__)
FIRING = "Firing"
IDLE = "Idle"
OFF = "Off"
UNREADABLE = "Unreadable upload"


@dataclass
class _Kiln:
    name: str
    raw: dict
    last_upload: datetime
    last_unreadable: datetime | None = None
    unreadable: bool = False
    was_firing: bool = False
    firing_started: datetime | None = None
    firing_ended: datetime | None = None
    last_encoded: datetime | None = None
    firing_raw: dict | None = None  # the last upload that was not Idle
    start_estimated: bool = False  # firing_started came from an encoded upload, not from the kiln


def _time(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else None


class Tracker:
    def __init__(self, kiln_name: str, silence: timedelta, state_file: Path | None) -> None:
        self._kiln_name = kiln_name
        self._silence = silence
        self._file = state_file
        self._kilns: dict[str, _Kiln] = {}
        self._load()

    # Uploads

    def upload(self, body: dict | bytes | str, at: datetime) -> str:
        """Record one upload. Return the kiln serial. Raise UploadError if it cannot be read."""
        up = parse_upload(body)
        raw = body if isinstance(body, dict) else json.loads(body)
        kiln = self._kilns.get(up.serial)
        if kiln is None:
            name = self._kiln_name if not self._kilns else f"{self._kiln_name} {up.serial}"
            kiln = self._kilns[up.serial] = _Kiln(name=name, raw=raw, last_upload=at)
        firing = up.mode == FIRING
        if firing and (not kiln.was_firing or (kiln.start_estimated and up.firing_minutes is not None)):
            elapsed = timedelta(minutes=up.firing_minutes or 0)
            kiln.firing_started = at - elapsed
            kiln.firing_ended = None
            kiln.start_estimated = False
        elif not firing and kiln.was_firing:
            kiln.firing_ended = at
            kiln.start_estimated = False
        kiln.was_firing = firing
        kiln.raw = raw
        if up.mode != IDLE:
            kiln.firing_raw = raw
        kiln.last_upload = at
        kiln.unreadable = False
        self._save()
        return up.serial

    def encoded(self, at: datetime) -> None:
        """An encoded upload came (only the cloud can read it). The kiln is online and firing."""
        for kiln in self._kilns.values():
            kiln.last_encoded = at
            kiln.unreadable = False
            if not kiln.was_firing:
                kiln.was_firing = True
                kiln.firing_started = at
                kiln.firing_ended = None
                kiln.start_estimated = True
        self._save()

    def unreadable(self, at: datetime) -> None:
        """An upload came that could not be read. It is a problem on all known kilns."""
        for kiln in self._kilns.values():
            kiln.unreadable = True
            kiln.last_unreadable = at
        self._save()

    # Queries

    def serials(self) -> list[str]:
        return list(self._kilns)

    def name(self, serial: str) -> str:
        return self._kilns[serial].name

    def slug(self, serial: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", self.name(serial).lower()).strip("_") or "kiln"

    def upload_of(self, serial: str) -> Upload:
        return parse_upload(self._kilns[serial].raw)

    def state(self, serial: str, now: datetime) -> dict[str, Any]:
        """The values of the kiln at `now`. None means unknown."""
        kiln = self._kilns[serial]
        up = parse_upload(kiln.raw)
        last_seen = max(t for t in (kiln.last_upload, kiln.last_unreadable, kiln.last_encoded) if t is not None)
        online = now - last_seen <= self._silence
        live = now - kiln.last_upload <= self._silence
        # An encoded upload after a plain one from the kiln means that a firing started. Live values
        # from the cloud are the decoding of the encoded uploads, so their mode stays.
        from_cloud = kiln.raw.get("source") == CLOUD_SOURCE
        encoded_only = (kiln.last_encoded is not None and kiln.last_encoded > kiln.last_upload
                        and (not live or not from_cloud))
        firing_live = live and up.mode == FIRING
        remaining = None
        if firing_live:
            remaining = up.remaining_minutes if up.remaining_minutes is not None else upload_remaining(up)
        last_firing = parse_upload(kiln.firing_raw) if kiln.firing_raw is not None else up

        def when_live(value: Any) -> Any:
            return value if live else None

        def when_firing(value: Any) -> Any:
            return value if firing_live else None

        program = up.program
        if not online:
            status, error = OFF, None
        elif kiln.unreadable:
            status, error = when_live(up.mode), UNREADABLE
        elif encoded_only:
            status, error = FIRING, None
        else:
            status, error = up.mode, up.error_text
        return {
            "status": status,
            "online": online,
            "firing": kiln.was_firing,
            "interrupted": not online and kiln.was_firing,
            "problem": online and (kiln.unreadable or (up.problem and not encoded_only)),
            "error": error,
            "error_code": up.error_code,
            "last_upload": kiln.last_upload,
            "temperature": when_live(up.temperature),
            "zone_1": when_live(up.zones[0]),
            "zone_2": when_live(up.zones[1]),
            "zone_3": when_live(up.zones[2]),
            "set_point": when_firing(up.set_point),
            "step": when_firing(up.step_text),
            "hold_time": when_firing(up.hold_minutes),
            "time_remaining": remaining,
            "estimated_end": kiln.last_upload + timedelta(minutes=remaining) if remaining is not None else None,
            "firing_time": last_firing.firing_minutes,
            "firing_cost": last_firing.cost,
            "peak_temperature": last_firing.peak,
            "firing_started": kiln.firing_started,
            "firing_ended": kiln.firing_ended,
            "firings": up.firings,
            "program": program.name if program else None,
            "program_info": {
                "type": program.type,
                "cone": program.cone,
                "speed": program.speed,
                "cone_step": program.cone_step,
                "alarm_temperature": program.alarm_temperature,
                "steps": [
                    {"temperature": s.temperature, "rate": s.rate, "hold_minutes": s.hold_minutes}
                    for s in program.steps
                ],
            }
            if program
            else None,
            "board_temperature": when_live(up.board_temperature),
            "amps_1": when_live(up.amps[0]),
            "amps_2": when_live(up.amps[1]),
            "amps_3": when_live(up.amps[2]),
            "no_load_voltage": up.no_load_voltage,
            "full_load_voltage": up.full_load_voltage,
        }

    # Persistence

    def _load(self) -> None:
        if self._file is None or not self._file.exists():
            return
        try:
            data = json.loads(self._file.read_text())
            for serial, k in data["kilns"].items():
                self._kilns[serial] = _Kiln(
                    name=k["name"],
                    raw=k["raw"],
                    last_upload=datetime.fromisoformat(k["last_upload"]),
                    last_unreadable=_time(k.get("last_unreadable")),
                    unreadable=bool(k.get("unreadable")),
                    was_firing=bool(k.get("was_firing")),
                    firing_started=_time(k.get("firing_started")),
                    firing_ended=_time(k.get("firing_ended")),
                    last_encoded=_time(k.get("last_encoded")),
                    firing_raw=k.get("firing_raw") if isinstance(k.get("firing_raw"), dict) else None,
                    start_estimated=bool(k.get("start_estimated")),
                )
        except (OSError, ValueError, KeyError, TypeError) as err:
            _LOGGER.warning("Cannot read %s (%s); starting with no kilns", self._file, err)
            self._kilns = {}

    def _save(self) -> None:
        if self._file is None:
            return
        data = {"version": 1, "kilns": {}}
        for serial, kiln in self._kilns.items():
            k = asdict(kiln)
            for key in ("last_upload", "last_unreadable", "firing_started", "firing_ended", "last_encoded"):
                k[key] = k[key].isoformat() if k[key] is not None else None
            data["kilns"][serial] = k
        tmp = self._file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data))
            os.replace(tmp, self._file)
        except OSError as err:
            # The uploads continue; only a restart loses the state.
            _LOGGER.warning("Cannot write %s (%s)", self._file, err)
