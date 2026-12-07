"""Time remaining from the program steps. All expected values are calculated by hand."""
import json
from pathlib import Path

from skutt_kiln_mqtt.estimate import remaining_minutes, upload_remaining
from skutt_kiln_mqtt.model import Step, parse_upload

FIXTURES = Path(__file__).parent / "fixtures"
STEPS = (
    Step(180, 60, 45), Step(250, 200, 0), Step(1000, 400, 0),
    Step(1150, 180, 0), Step(1917, 300, 0), Step(2167, 120, 7),
)


def test_the_2023_firing_sample():
    # Ramp 2 of 6 at 183 F:
    #   (250-183)/200 h = 20.1 min, 750/400 h = 112.5, 150/180 h = 50.0,
    #   767/300 h = 153.4, 250/120 h = 125.0 + 7 hold.  Total 468.0 min.
    # The KilnLink cloud showed "7h 47m" (467 min) for this upload.
    up = parse_upload(json.loads((FIXTURES / "upload_firing.json").read_text()))
    assert upload_remaining(up) == 468


def test_an_upload_without_a_program_has_no_estimate():
    up = parse_upload({"id": {"ser_num": "1"}, "status": {"t2": 500, "firing": {"step": "Ramp 1 of 6"}}})
    assert upload_remaining(up) is None


def test_the_last_step_with_its_hold():
    # Ramp 6 of 6 at 2107 F: (2167-2107)/120 h = 30 min, + 7 min hold = 37 min.
    assert remaining_minutes(STEPS, "Ramp", 6, 2107, None) == 37


def test_a_hold_counts_only_the_time_that_is_left():
    # Hold 6 of 6, 3 of 7 minutes done: 4 min left.
    assert remaining_minutes(STEPS, "Hold", 6, 2167, 3) == 4


def test_a_hold_with_an_unknown_time_held_counts_the_full_hold():
    assert remaining_minutes(STEPS, "Hold", 6, 2167, None) == 7


def test_a_full_speed_step_adds_no_time():
    steps = (Step(1000, 9999, 0), Step(1100, 100, 0))
    # Step 1 at full speed: 0 min. Step 2: 100/100 h = 60 min.
    assert remaining_minutes(steps, "Ramp", 1, 500, None) == 60


def test_a_cooling_step_counts_the_distance_down():
    steps = (Step(2000, 300, 0), Step(1500, 150, 0))
    # Step 1 at 2000 (done): 0 min. Step 2 down 500 at 150/h: 200 min.
    assert remaining_minutes(steps, "Ramp", 1, 2000, None) == 200


def test_no_estimate_without_a_step_number():
    assert remaining_minutes(STEPS, None, None, 500, None) is None


def test_no_estimate_for_a_step_that_is_not_in_the_program():
    assert remaining_minutes(STEPS, "Ramp", 7, 500, None) is None
    assert remaining_minutes(STEPS, "Ramp", 0, 500, None) is None


def test_no_estimate_during_a_ramp_without_a_temperature():
    assert remaining_minutes(STEPS, "Ramp", 2, None, None) is None


def test_a_step_without_a_rate_or_target_gives_no_estimate():
    assert remaining_minutes((Step(1000, None, 0),), "Ramp", 1, 500, None) is None
    assert remaining_minutes((Step(1000, 0, 0),), "Ramp", 1, 500, None) is None
    assert remaining_minutes((Step(None, 100, 0),), "Ramp", 1, 500, None) is None
