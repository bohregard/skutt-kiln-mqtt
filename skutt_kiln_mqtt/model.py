"""Parse one upload from the kiln into values that the rest of the forwarder can use.

The kiln (a Bartlett Genesis controller) sends its full status as JSON each 60 seconds. All
fields are optional here: a field that is missing or of the wrong type becomes None. Only
`id.ser_num` is necessary, because it identifies the kiln.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

NO_PROBE = 9999
NO_ERROR_TEXTS = {"", "No Errors"}
_STEP = re.compile(r"^\s*(Ramp|Hold)\s+(\d+)\s+of\s+(\d+)\s*$", re.IGNORECASE)
_ETR = re.compile(r"^\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*$", re.IGNORECASE)


class UploadError(ValueError):
    """The upload is not a JSON object with `id.ser_num`."""


@dataclass(frozen=True)
class Step:
    temperature: int | None
    rate: int | None
    hold_minutes: int


@dataclass(frozen=True)
class Program:
    name: str | None
    type: str | None
    cone: str | None
    speed: str | None
    cone_step: int | None
    alarm_temperature: int | None
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Upload:
    serial: str
    mac: str | None
    firmware: str | None
    mode: str | None
    scale: str
    num_zones: int | None
    zones: tuple[int | None, int | None, int | None]
    temperature: float | None
    firings: int | None
    set_point: int | None
    peak: int | None
    step_text: str | None
    step_kind: str | None
    step_number: int | None
    step_count: int | None
    firing_minutes: int | None
    hold_minutes: int | None
    cost: float | None
    board_temperature: int | None
    amps: tuple[int | None, int | None, int | None]
    no_load_voltage: int | None
    full_load_voltage: int | None
    error_text: str | None
    error_code: int | None
    program: Program | None
    remaining_minutes: int | None = None  # the controller's own estimate (KilnLink "etr"), if any

    @property
    def problem(self) -> bool:
        return self.error_text is not None and self.error_text.strip() not in NO_ERROR_TEXTS


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _minutes(hours: Any, minutes: Any) -> int | None:
    h, m = _int(hours), _int(minutes)
    return None if h is None or m is None else h * 60 + m


def _probe(value: Any) -> int | None:
    v = _int(value)
    return None if v is None or v == NO_PROBE else v


def _program(raw: Any) -> Program | None:
    p = _obj(raw)
    if not p:
        return None
    steps = tuple(
        Step(temperature=_int(s.get("t")), rate=_int(s.get("rt")), hold_minutes=_minutes(s.get("hr"), s.get("mn")) or 0)
        for s in p.get("steps") or []
        if isinstance(s, dict)
    )
    return Program(
        name=_str(p.get("name")),
        type=_str(p.get("type")),
        cone=_str(p.get("cone")),
        speed=_str(p.get("speed")),
        cone_step=_int(p.get("cone_step")),
        alarm_temperature=_int(p.get("alarm_t")),
        steps=steps,
    )


def _etr(value: Any) -> int | None:
    """The controller's time remaining, for example "21h 29m", "45m" or "0"."""
    if not isinstance(value, str) or not value.strip():
        return None
    if value.strip() == "0":
        return 0
    match = _ETR.match(value)
    if not match or not any(match.groups()):
        return None
    return int(match.group(1) or 0) * 60 + int(match.group(2) or 0)


def is_encoded(raw: bytes | str | dict) -> bool:
    """True for the body that the kiln sends during a firing: {"data": "<base64>"}, with no serial.

    Only the KilnLink cloud can decode it."""
    if isinstance(raw, dict):
        body = raw
    else:
        try:
            body = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
    return isinstance(body, dict) and isinstance(body.get("data"), str) and "id" not in body


def parse_upload(raw: bytes | str | dict) -> Upload:
    """Parse the body of one upload. Raise UploadError if it has no kiln serial number."""
    if isinstance(raw, dict):
        body = raw
    else:
        try:
            body = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise UploadError(f"not JSON: {err}") from None
    if not isinstance(body, dict):
        raise UploadError("not a JSON object")
    serial = _obj(body.get("id")).get("ser_num")
    if isinstance(serial, bool) or not isinstance(serial, (str, int)) or str(serial) == "":
        raise UploadError("no id.ser_num")

    config = _obj(body.get("config"))
    status = _obj(body.get("status"))
    firing = _obj(status.get("firing"))
    diag = _obj(status.get("diag"))
    error = _obj(status.get("error"))

    zones = (_probe(status.get("t1")), _probe(status.get("t2")), _probe(status.get("t3")))
    valid = [z for z in zones if z is not None]
    temperature = round(sum(valid) / len(valid), 1) if valid else None

    step_text = _str(firing.get("step"))
    match = _STEP.match(step_text) if step_text else None

    cost = _int(firing.get("cost"))
    scale = _str(config.get("t_scale"))

    return Upload(
        serial=str(serial),
        mac=_str(_obj(body.get("id")).get("mac")),
        firmware=_str(status.get("fw")),
        mode=_str(status.get("mode")),
        scale=scale if scale in ("F", "C") else "F",
        num_zones=_int(config.get("num_zones")),
        zones=zones,
        temperature=temperature,
        firings=_int(status.get("num_fire")),
        set_point=_int(firing.get("set_pt")),
        peak=_int(firing.get("max_temp")),
        step_text=step_text,
        step_kind=match.group(1).capitalize() if match else None,
        step_number=int(match.group(2)) if match else None,
        step_count=int(match.group(3)) if match else None,
        firing_minutes=_minutes(firing.get("fire_hour"), firing.get("fire_min")),
        hold_minutes=_minutes(firing.get("hold_hour"), firing.get("hold_min")),
        cost=None if cost is None else cost / 100,
        board_temperature=_int(diag.get("board_t")),
        amps=(_int(diag.get("a1")), _int(diag.get("a2")), _int(diag.get("a3"))),
        no_load_voltage=_int(diag.get("nl")),
        full_load_voltage=_int(diag.get("fl")),
        error_text=_str(error.get("err_text")),
        error_code=_int(error.get("err_num")),
        program=_program(body.get("program")),
        remaining_minutes=_etr(firing.get("etr")),
    )
