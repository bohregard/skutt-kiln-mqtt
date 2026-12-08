"""The state of each kiln: live values, off, lost contact during a firing, firing times, restart."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from skutt_kiln_mqtt.tracker import Tracker

FIXTURES = Path(__file__).parent / "fixtures"
T = datetime(2026, 12, 5, 18, 29, 9, tzinfo=UTC)
S = timedelta(seconds=1)
M = timedelta(minutes=1)


def body(name: str = "upload_complete.json", **status) -> dict:
    b = json.loads((FIXTURES / name).read_text())
    b["status"].update(status)
    return b


def firing(**status) -> dict:
    return body("upload_firing.json", **status)


@pytest.fixture
def tracker(tmp_path):
    return Tracker(kiln_name="Calcifer", silence=180 * S, state_file=tmp_path / "state.json")


def test_a_complete_upload(tracker):
    serial = tracker.upload(body(), T)
    s = tracker.state(serial, T + 60 * S)
    assert serial == "100000001"
    assert s["status"] == "Complete"
    assert s["online"] is True
    assert s["firing"] is False
    assert s["interrupted"] is False
    assert s["problem"] is False
    assert s["temperature"] == 450
    assert s["zone_2"] == 450
    assert s["last_upload"] == T
    assert s["firing_time"] == 557
    assert s["firing_cost"] == 11.33
    assert s["peak_temperature"] == 2148
    assert s["firings"] == 178
    assert s["program"] == "Cone 5 Medium"
    assert s["board_temperature"] == 86
    assert (s["amps_1"], s["amps_2"], s["amps_3"]) == (15, 13, 16)
    # The kiln still sends the set point and step of the last firing; they are not live now.
    assert s["set_point"] is None
    assert s["step"] is None
    assert s["time_remaining"] is None
    assert s["estimated_end"] is None


def test_silence_of_exactly_the_limit_is_still_online(tracker):
    serial = tracker.upload(body(), T)
    assert tracker.state(serial, T + 180 * S)["online"] is True


def test_off_after_the_silence_limit(tracker):
    serial = tracker.upload(body(), T)
    s = tracker.state(serial, T + 181 * S)
    assert s["status"] == "Off"
    assert s["online"] is False
    assert s["interrupted"] is False
    assert s["firing"] is False
    assert s["problem"] is False
    # Live values are unknown.
    for key in ("temperature", "zone_1", "zone_2", "zone_3", "board_temperature", "amps_1", "amps_2", "amps_3"):
        assert s[key] is None, key
    # Values of the last firing stay.
    assert (s["program"], s["peak_temperature"], s["firing_cost"], s["firing_time"], s["firings"]) == (
        "Cone 5 Medium", 2148, 11.33, 557, 178)
    assert s["last_upload"] == T


def test_a_firing_upload(tracker):
    serial = tracker.upload(firing(), T)
    s = tracker.state(serial, T)
    assert s["status"] == "Firing"
    assert s["firing"] is True
    assert s["set_point"] == 204
    assert s["step"] == "Ramp 2 of 6"
    assert s["time_remaining"] == 468
    assert s["estimated_end"] == T + 468 * M
    assert s["firing_started"] == T - (2 * 60 + 36) * M  # fire_hour 2, fire_min 36
    assert s["firing_ended"] is None


def test_the_start_time_does_not_move_during_a_firing(tracker):
    serial = tracker.upload(firing(), T)
    # One minute later the kiln reports 2:38 (it rounds); the start time stays.
    tracker.upload(firing(firing={"fire_hour": 2, "fire_min": 38, "step": "Ramp 2 of 6"}), T + M)
    assert tracker.state(serial, T + M)["firing_started"] == T - 156 * M


def test_silence_during_a_firing_is_lost_contact(tracker):
    serial = tracker.upload(firing(), T)
    s = tracker.state(serial, T + 181 * S)
    assert s["status"] == "Off"
    assert s["online"] is False
    assert s["interrupted"] is True
    assert s["firing"] is True
    assert s["temperature"] is None
    assert s["time_remaining"] is None
    assert s["estimated_end"] is None


def test_uploads_again_during_the_same_firing(tracker):
    serial = tracker.upload(firing(), T)
    tracker.upload(firing(), T + 10 * M)
    s = tracker.state(serial, T + 10 * M)
    assert s["interrupted"] is False
    assert s["firing"] is True
    assert s["firing_started"] == T - 156 * M


def test_lost_contact_then_complete_ends_the_firing(tracker):
    serial = tracker.upload(firing(), T)
    tracker.upload(body(), T + 30 * M)
    s = tracker.state(serial, T + 30 * M)
    assert s["interrupted"] is False
    assert s["firing"] is False
    assert s["firing_ended"] == T + 30 * M
    assert s["firing_started"] == T - 156 * M


def test_a_new_firing_after_a_complete_one(tracker):
    serial = tracker.upload(firing(), T)
    tracker.upload(body(), T + 9 * 60 * M)
    tracker.upload(firing(firing={"fire_hour": 0, "fire_min": 5, "step": "Ramp 1 of 6"}), T + 48 * 60 * M)
    s = tracker.state(serial, T + 48 * 60 * M)
    assert s["firing_started"] == T + 48 * 60 * M - 5 * M
    assert s["firing_ended"] is None


def test_an_error_is_a_problem_only_while_the_kiln_reports(tracker):
    serial = tracker.upload(body(error={"err_text": "TC Failure", "err_num": 2}), T)
    s = tracker.state(serial, T)
    assert s["problem"] is True
    assert (s["error"], s["error_code"]) == ("TC Failure", 2)
    assert tracker.state(serial, T + 181 * S)["problem"] is False


def test_an_unreadable_upload_is_a_problem_until_the_next_good_one(tracker):
    serial = tracker.upload(body(), T)
    tracker.unreadable(T + M)
    assert tracker.state(serial, T + M)["problem"] is True
    assert tracker.state(serial, T + M)["error"] == "Unreadable upload"
    tracker.upload(body(), T + 2 * M)
    assert tracker.state(serial, T + 2 * M)["problem"] is False


def test_only_unreadable_uploads_are_a_problem_not_off(tracker):
    # For example, a firmware that changes to an "encoded" format: uploads still come each minute.
    serial = tracker.upload(body(), T)
    for minute in range(1, 11):
        tracker.unreadable(T + minute * M)
    s = tracker.state(serial, T + 10 * M + 30 * S)
    assert s["online"] is True
    assert s["problem"] is True
    assert s["error"] == "Unreadable upload"
    assert s["status"] is None  # no good upload for 10 minutes: the mode is not known
    assert s["temperature"] is None


def test_names_and_slugs(tracker):
    first = tracker.upload(body(), T)
    other = body()
    other["id"]["ser_num"] = "100000002"
    second = tracker.upload(other, T)
    assert (tracker.name(first), tracker.slug(first)) == ("Calcifer", "calcifer")
    assert (tracker.name(second), tracker.slug(second)) == ("Calcifer 100000002", "calcifer_100000002")
    assert tracker.serials() == ["100000001", "100000002"]


def test_a_restart_keeps_the_state(tmp_path):
    path = tmp_path / "state.json"
    before = Tracker(kiln_name="Calcifer", silence=180 * S, state_file=path)
    serial = before.upload(firing(), T)
    after = Tracker(kiln_name="Another name", silence=180 * S, state_file=path)
    assert after.serials() == [serial]
    assert after.name(serial) == "Calcifer"
    assert after.state(serial, T + M) == before.state(serial, T + M)
    # Hours later, with no new upload: lost contact during the firing.
    assert after.state(serial, T + 5 * 60 * M)["interrupted"] is True


def test_a_state_file_that_cannot_be_written_does_not_stop_the_uploads(tmp_path, caplog):
    t = Tracker(kiln_name="Calcifer", silence=180 * S, state_file=tmp_path / "no-such-dir" / "state.json")
    serial = t.upload(body(), T)
    assert t.state(serial, T)["status"] == "Complete"
    assert "Cannot write" in caplog.text


def test_a_damaged_state_file_starts_empty(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json")
    assert Tracker(kiln_name="Calcifer", silence=180 * S, state_file=path).serials() == []


def test_the_real_cooling_then_off_sequence(tracker):
    seq = json.loads((FIXTURES / "cooling_then_off.json").read_text())["uploads"]
    serial = None
    for at, t2 in seq:
        serial = tracker.upload(body(t2=t2), datetime.fromisoformat(at.replace("Z", "+00:00")))
    last = datetime.fromisoformat(seq[-1][0].replace("Z", "+00:00"))
    assert tracker.state(serial, last + 60 * S)["temperature"] == 89
    off = tracker.state(serial, last + 181 * S)
    assert (off["status"], off["temperature"], off["program"]) == ("Off", None, "Cone 5 Medium")


# Encoded uploads: during a firing the kiln sends {"data": ...}. With no decoded values (no cloud),
# the kiln is online and firing, with no problem, and the live values are unknown.

def idle(**status) -> dict:
    b = body(mode="Idle", **status)
    b["status"]["firing"].update(fire_hour=0, fire_min=0)  # what the real Idle upload sends
    return b


def cloud(b: dict) -> dict:
    """An upload made from the KilnLink view: the decoded form of the encoded uploads."""
    return {**b, "source": "kilnlink"}


def test_live_cloud_values_keep_their_mode_and_error_between_encoded_uploads(tracker):
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 4 * M)
    b = firing(mode="Error")
    b["status"]["error"] = {"err_text": "Thermocouple open", "err_num": 2}
    tracker.upload(cloud(b), T + 4 * M + 2 * S)
    tracker.encoded(T + 4 * M + 30 * S)  # newer than the cloud values, but they are its decoding
    s = tracker.state(serial, T + 4 * M + 40 * S)
    assert s["status"] == "Error"
    assert s["problem"] is True
    assert s["error"] == "Thermocouple open"


def test_an_encoded_upload_means_firing(tracker):
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 4 * M)
    s = tracker.state(serial, T + 5 * M)
    assert s["status"] == "Firing"
    assert s["online"] is True
    assert s["firing"] is True
    assert s["interrupted"] is False
    assert s["problem"] is False
    assert s["error"] is None
    assert s["temperature"] is None  # the last plain upload is too old to be live
    assert s["set_point"] is None
    assert s["time_remaining"] is None
    assert s["firing_started"] == T + 4 * M  # the first encoded upload; the real start is not known
    assert s["firing_ended"] is None


def test_encoded_uploads_soon_after_a_plain_one_keep_the_plain_values(tracker):
    tracker.upload(body(), T - 60 * M)  # the last firing, Complete
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 30 * S)
    s = tracker.state(serial, T + 60 * S)
    assert s["status"] == "Firing"
    assert s["temperature"] == 450  # the plain upload is still live
    assert s["firing_time"] == 557  # from the last upload that was not Idle: see below


def test_silence_after_encoded_uploads_is_lost_contact(tracker):
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 4 * M)
    s = tracker.state(serial, T + 4 * M + 181 * S)
    assert s["status"] == "Off"
    assert s["online"] is False
    assert s["firing"] is True
    assert s["interrupted"] is True


def test_decoded_cloud_values_then_encoded_uploads_keep_the_live_values(tracker):
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 4 * M)
    tracker.upload(cloud(firing()), T + 4 * M + 2 * S)  # the values that the cloud decoded
    tracker.encoded(T + 4 * M + 30 * S)
    s = tracker.state(serial, T + 4 * M + 40 * S)
    assert s["status"] == "Firing"
    assert s["temperature"] == 183.0
    assert s["set_point"] == 204
    assert s["step"] == "Ramp 2 of 6"
    # The decoded firing time corrects the start that the first encoded upload only estimated.
    assert s["firing_started"] == T + 4 * M + 2 * S - (2 * 60 + 36) * M


def test_encoded_uploads_when_the_cloud_values_are_old(tracker):
    serial = tracker.upload(firing(), T)
    tracker.encoded(T + 10 * M)
    s = tracker.state(serial, T + 10 * M)
    assert s["status"] == "Firing"
    assert s["temperature"] is None
    assert s["set_point"] is None
    assert s["firing_started"] == T - 156 * M  # the start does not move


def test_the_firing_ends_with_the_first_plain_upload(tracker):
    serial = tracker.upload(idle(), T)
    tracker.encoded(T + 4 * M)
    tracker.upload(body(), T + 9 * 60 * M)  # Complete, plain again
    s = tracker.state(serial, T + 9 * 60 * M)
    assert s["status"] == "Complete"
    assert s["firing"] is False
    assert s["firing_ended"] == T + 9 * 60 * M


def test_an_encoded_upload_clears_an_unreadable_one(tracker):
    serial = tracker.upload(idle(), T)
    tracker.unreadable(T + M)
    tracker.encoded(T + 2 * M)
    assert tracker.state(serial, T + 2 * M)["problem"] is False


def test_an_encoded_upload_with_no_known_kiln_does_nothing(tracker):
    tracker.encoded(T)
    assert tracker.serials() == []


# Idle resets the firing time to 0 on the wire. The values of the last firing must stay.

def test_idle_after_complete_keeps_the_last_firing(tracker):
    serial = tracker.upload(body(), T)
    tracker.upload(idle(), T + M)
    s = tracker.state(serial, T + M)
    assert s["status"] == "Idle"
    assert s["firing_time"] == 557
    assert s["firing_cost"] == 11.33
    assert s["peak_temperature"] == 2148


# The controller's own time remaining (KilnLink "etr") wins over the estimate.

def test_the_controllers_time_remaining_wins(tracker):
    b = firing()
    b["status"]["firing"]["etr"] = "21h 29m"
    serial = tracker.upload(b, T)
    s = tracker.state(serial, T)
    assert s["time_remaining"] == 1289
    assert s["estimated_end"] == T + 1289 * M


def test_a_restart_keeps_the_encoded_state(tmp_path):
    path = tmp_path / "state.json"
    before = Tracker(kiln_name="Calcifer", silence=180 * S, state_file=path)
    serial = before.upload(body(), T)
    before.upload(idle(), T + M)
    before.encoded(T + 5 * M)
    after = Tracker(kiln_name="Calcifer", silence=180 * S, state_file=path)
    assert after.state(serial, T + 6 * M) == before.state(serial, T + 6 * M)
    assert after.state(serial, T + 6 * M)["firing_time"] == 557
