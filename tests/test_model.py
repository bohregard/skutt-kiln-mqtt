"""Parse a kiln upload. The expected values come from the fixtures by hand, not from the parser."""
import json
from pathlib import Path

import pytest

from skutt_kiln_mqtt.model import Step, UploadError, parse_upload

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def with_status(**changes) -> dict:
    body = load("upload_complete.json")
    body["status"].update(changes)
    return body


def test_the_real_complete_upload():
    up = parse_upload((FIXTURES / "upload_complete.json").read_bytes())
    assert up.serial == "100000001"
    assert up.mac == "a1b2c3d4e5f6"
    assert up.firmware == "SDI-1.14.0"
    assert up.mode == "Complete"
    assert up.scale == "F"
    assert up.temperature == 450  # t1 and t3 read 9999: no probe there
    assert up.zones == (None, 450, None)
    assert up.firings == 178
    assert up.set_point == 2147
    assert up.peak == 2148
    assert up.firing_minutes == 9 * 60 + 17
    assert up.hold_minutes == 0
    assert up.cost == 11.33  # cents on the wire
    assert up.step_text == "Ramp 1 of 6"
    assert (up.step_kind, up.step_number, up.step_count) == ("Ramp", 1, 6)
    assert up.board_temperature == 86
    assert up.amps == (15, 13, 16)
    assert (up.no_load_voltage, up.full_load_voltage) == (235, 223)
    assert (up.error_text, up.error_code) == ("No Errors", 35)
    assert up.problem is False


def test_the_program_and_its_steps():
    up = parse_upload(load("upload_complete.json"))
    p = up.program
    assert (p.name, p.type, p.cone, p.speed, p.cone_step, p.alarm_temperature) == (
        "Cone 5 Medium", "Custom", "5", "na", 6, 0)
    assert p.steps[0] == Step(temperature=180, rate=200, hold_minutes=0)
    assert p.steps[-1] == Step(temperature=2147, rate=120, hold_minutes=7)
    assert len(p.steps) == 6


def test_a_hold_step():
    up = parse_upload(with_status(firing={"step": "Hold 6 of 6", "hold_hour": 1, "hold_min": 5}))
    assert (up.step_kind, up.step_number, up.step_count) == ("Hold", 6, 6)
    assert up.hold_minutes == 65


@pytest.mark.parametrize("text", ["", "Idle", "Ramp of 6", None])
def test_step_text_with_no_number(text):
    up = parse_upload(with_status(firing={"step": text}))
    assert (up.step_number, up.step_count) == (None, None)


def test_three_zones_give_their_mean():
    body = load("upload_complete.json")
    body["config"]["num_zones"] = 3
    body["status"].update(t1=1000, t2=1010, t3=1021)
    up = parse_upload(body)
    assert up.zones == (1000, 1010, 1021)
    assert up.temperature == 1010.3


def test_a_missing_probe_is_left_out_of_the_mean():
    up = parse_upload(with_status(t1=1000, t2=9999, t3=1020))
    assert up.temperature == 1010


def test_no_probe_at_all_gives_no_temperature():
    up = parse_upload(with_status(t1=9999, t2=9999, t3=9999))
    assert up.temperature is None


def test_celsius_kiln():
    body = load("upload_complete.json")
    body["config"]["t_scale"] = "C"
    assert parse_upload(body).scale == "C"


def test_an_error_text_is_a_problem():
    up = parse_upload(with_status(error={"err_text": "TC Failure", "err_num": 2}))
    assert up.problem is True
    assert (up.error_text, up.error_code) == ("TC Failure", 2)


def test_zero_cost_is_zero_not_unknown():
    up = parse_upload(with_status(firing={"cost": 0}))
    assert up.cost == 0.0


def test_only_an_id_still_parses():
    up = parse_upload({"id": {"ser_num": 102}})
    assert up.serial == "102"
    assert up.mode is None
    assert up.temperature is None
    assert up.cost is None
    assert up.program is None
    assert up.amps == (None, None, None)
    assert up.problem is False


def test_values_of_the_wrong_type_are_unknown():
    up = parse_upload(with_status(t2="hot", num_fire=None, firing={"cost": "lots", "fire_hour": "x"}))
    assert up.temperature is None
    assert up.firings is None
    assert up.cost is None
    assert up.firing_minutes is None


@pytest.mark.parametrize("raw", [b"not json", b"[1, 2]", b'{"status": {}}', b'{"id": {"mac": "x"}}', b"\xff\xfe"])
def test_an_upload_that_cannot_be_read(raw):
    with pytest.raises(UploadError):
        parse_upload(raw)


# Encoded uploads (during a firing the kiln sends {"data": "<base64>"}, which only the cloud decodes)

ENCODED = b'{"data":"2tvYtnoLH4v41anj8nBhi5pOjebgH2SVRckJm7WDrDBeQ6+ZuhQ="}'


@pytest.mark.parametrize("body, expected", [
    (ENCODED, True),
    (ENCODED.decode(), True),
    ({"data": "abc"}, True),
    ((FIXTURES / "upload_complete.json").read_bytes(), False),  # a plain upload
    ({"data": "abc", "id": {"ser_num": "1"}}, False),  # has a serial: plain
    ({"data": 5}, False),
    (b"not json", False),
    (b"[]", False),
    (b"\xff\xfe", False),
])
def test_is_encoded(body, expected):
    from skutt_kiln_mqtt.model import is_encoded
    assert is_encoded(body) is expected


# The controller's own time remaining: status.firing.etr, for example "21h 29m"

@pytest.mark.parametrize("etr, minutes", [
    ("21h 29m", 21 * 60 + 29),
    ("1h 5m", 65),
    ("45m", 45),
    ("3h", 180),
    ("0", 0),
    (" 2h  0m ", 120),
    ("", None),
    ("abc", None),
    ("5x", None),
    (12, None),
    (None, None),
])
def test_remaining_minutes_from_etr(etr, minutes):
    body = load("upload_complete.json")
    body["status"]["firing"]["etr"] = etr
    assert parse_upload(body).remaining_minutes == minutes


def test_a_plain_upload_has_no_etr():
    assert parse_upload(load("upload_complete.json")).remaining_minutes is None
