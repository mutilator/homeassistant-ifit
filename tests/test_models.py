"""Tests for interpreting telemetry and recognising workouts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ifit.models import Telemetry, Workout, WorkoutTracker
from custom_components.ifit.protocol import Pulse

START = datetime(2026, 1, 20, 18, 0, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def run(seconds: int, **values: object) -> Telemetry:
    return Telemetry(status="running", duration=seconds, **values)  # type: ignore[arg-type]


def test_speed_falls_back_on_the_target_while_moving() -> None:
    """I_TL consoles report an actual speed of 0 all the time."""
    values = {"mode": 2, "target_speed": 5.0, "actual_speed": 0.0}
    assert Telemetry.from_values(values).speed == 5.0
    assert Telemetry.from_values(values | {"actual_speed": 4.8}).speed == 4.8
    # Not moving: the belt is not at the speed it was set to.
    assert Telemetry.from_values(values | {"mode": 3}).speed == 0.0
    assert Telemetry.from_values({"mode": 1, "target_speed": 5.0}).speed == 0.0
    assert Telemetry.from_values({"mode": 2}).speed is None


def test_incline_and_pulse() -> None:
    """The target incline stands in for a missing actual one; no pulse is not 0."""
    t = Telemetry.from_values({"target_incline": 1.5, "actual_incline": 0.0, "pulse": Pulse(0, 0, 0)})
    assert (t.incline, t.heart_rate, t.heart_rate_source) == (1.5, None, None)
    t = Telemetry.from_values({"actual_incline": -2.0, "pulse": Pulse(120, 118, 4)})
    assert (t.incline, t.heart_rate, t.heart_rate_source) == (-2.0, 120, "bluetooth")


def test_unknown_mode() -> None:
    """A mode nobody has seen yet is unknown, not an error."""
    assert Telemetry.from_values({"mode": 99}).status is None


def test_workout_with_a_pause() -> None:
    """Start, run, pause, run, stop."""
    tracker = WorkoutTracker()
    assert tracker.update(Telemetry(status="idle"), at(0)) == (False, None)
    assert tracker.update(run(0, distance=0, speed=3.0, incline=0.0), at(2)) == (True, None)
    assert tracker.update(run(300, distance=400, speed=6.0, incline=2.0, heart_rate=110), at(302))[0] is False
    paused = Telemetry(status="paused", duration=300, distance=400, speed=0.0)
    assert tracker.update(paused, at(304)) == (False, None)
    tracker.update(run(600, distance=1000, speed=5.0, incline=1.0, heart_rate=131, calories=80.04), at(700))
    started, workout = tracker.update(Telemetry(status="summary", duration=601, distance=1002), at(702))
    assert started is False
    assert workout == Workout(
        started_at=at(2),
        ended_at=at(702),
        duration=601,
        distance=1002,
        calories=80.0,
        average_speed=6.0,
        max_speed=6.0,
        max_incline=2.0,
        average_heart_rate=120,
        max_heart_rate=131,
    )
    assert Workout.from_dict(workout.as_dict()) == workout
    assert not tracker.active


def test_totals_survive_a_console_that_resets_at_once() -> None:
    """Going straight to idle with zeros doesn't wipe the totals."""
    tracker = WorkoutTracker()
    tracker.update(run(100, distance=200), at(100))
    _, workout = tracker.update(Telemetry(status="idle", duration=0, distance=0), at(102))
    assert workout is not None
    assert (workout.duration, workout.distance, workout.ended_at) == (100, 200, at(100))


def test_joining_a_workout_already_going_on() -> None:
    """The start time is worked out from the console's clock."""
    tracker = WorkoutTracker()
    assert tracker.update(run(600, distance=1000), at(600)) == (True, None)
    workout = tracker.finish()
    assert workout is not None
    assert workout.started_at == at(0)


def test_missing_safety_key_is_not_the_end() -> None:
    """The safety key state comes in bursts; what follows it decides."""
    tracker = WorkoutTracker()
    tracker.update(run(100), at(100))
    assert tracker.update(Telemetry(status="safety_key_out", duration=0), at(102)) == (False, None)
    assert tracker.update(Telemetry(status=None), at(103)) == (False, None)
    assert tracker.active
    assert tracker.update(Telemetry(status="idle", duration=0), at(104))[1] is not None


def test_stopping_with_the_safety_key() -> None:
    """With the key left out, the workout ended when it was pulled."""
    tracker = WorkoutTracker(grace=180)
    tracker.update(run(631, distance=718), at(631))
    key_out = Telemetry(status="safety_key_out", duration=0, distance=0)
    for seconds in range(633, 811, 2):
        assert tracker.update(key_out, at(seconds)) == (False, None)
    started, workout = tracker.update(key_out, at(811))
    assert started is False
    assert workout is not None
    assert (workout.duration, workout.distance, workout.ended_at) == (631, 718, at(631))
    assert tracker.update(key_out, at(813)) == (False, None)
    assert tracker.update(Telemetry(status="idle"), at(900)) == (False, None)


def test_safety_key_put_back_in_time() -> None:
    """A workout that goes on where it was is still the same one."""
    tracker = WorkoutTracker(grace=180)
    tracker.update(run(100, distance=100), at(100))
    tracker.update(Telemetry(status="safety_key_out", duration=0), at(102))
    assert tracker.update(run(101, distance=101), at(200)) == (False, None)
    # The time without the key starts again with every reading of the workout.
    assert tracker.update(Telemetry(status="safety_key_out"), at(300)) == (False, None)
    workout = tracker.finish()
    assert workout is not None and workout.duration == 101


def warm_up(tracker: WorkoutTracker, seconds: int) -> None:
    """Warm up as a T 6.5 does: the clock runs down from 5:00."""
    for s in range(0, seconds + 1, 2):
        t = Telemetry(status="warm_up", duration=300 - s, distance=s // 2, calories=s / 10)
        assert tracker.update(t, at(s)) == (s == 0, None)


def test_warm_up_is_one_workout() -> None:
    """A clock that runs down isn't a new workout at every reading."""
    tracker = WorkoutTracker()
    warm_up(tracker, 58)
    _, workout = tracker.update(Telemetry(status="idle", duration=0, distance=0), at(60))
    assert workout is not None
    assert (workout.started_at, workout.ended_at) == (at(0), at(58))
    assert (workout.duration, workout.distance, workout.calories) == (58, 29, 5.8)


def test_a_short_warm_up_is_not_a_workout() -> None:
    """The time left on the clock doesn't count."""
    tracker = WorkoutTracker()
    warm_up(tracker, 8)
    # The clock may stay where it was.
    assert tracker.update(Telemetry(status="summary", duration=292), at(10)) == (False, None)


@pytest.mark.parametrize("skipped", [False, True], ids=["whole", "skipped"])
@pytest.mark.parametrize("starts_again", [False, True], ids=["goes_on", "starts_again"])
def test_warm_up_run_and_cool_down(skipped: bool, starts_again: bool) -> None:
    """One workout, whatever the console does with its counters in between."""
    warm = 100 if skipped else 300
    clock, distance, calories = (0, 0, 0.0) if starts_again else (warm, warm // 2, warm / 10)
    tracker = WorkoutTracker()
    warm_up(tracker, warm)
    for s in range(0, 601, 2):
        t = run(clock + s, distance=distance + 2 * s, calories=calories + s / 10)
        assert tracker.update(t, at(warm + 2 + s)) == (False, None)
    distance, calories = (0, 0.0) if starts_again else (distance + 1200, calories + 60)
    for s in range(0, 61, 2):
        t = Telemetry("cool_down", duration=180 - s, distance=distance + s, calories=calories + s / 10)
        assert tracker.update(t, at(warm + 604 + s)) == (False, None)
    _, workout = tracker.update(Telemetry(status="summary", duration=120), at(warm + 666))
    assert workout is not None
    assert workout.started_at == at(0)
    assert workout.duration == warm + 664
    assert workout.distance == warm // 2 + 1200 + 60
    assert workout.calories == warm / 10 + 66


def test_pause_in_the_warm_up() -> None:
    """A pause belongs to the warm-up, and its time doesn't count."""
    tracker = WorkoutTracker()
    warm_up(tracker, 40)
    paused = Telemetry(status="paused", duration=260, distance=20)
    assert tracker.update(paused, at(42)) == (False, None)
    assert tracker.update(paused, at(90)) == (False, None)
    assert tracker.update(Telemetry("warm_up", duration=250, distance=25), at(100)) == (False, None)
    workout = tracker.finish()
    assert workout is not None and workout.duration == 50


@pytest.mark.parametrize("before", ["warm_up", "running"])
def test_warming_up_again(before: str) -> None:
    """A warm-up that starts again means a new workout, even if the stop was missed."""
    tracker = WorkoutTracker()
    warm_up(tracker, 60)
    if before == "running":
        tracker.update(run(0, distance=0), at(62))
        tracker.update(run(60, distance=100), at(122))
    started, workout = tracker.update(Telemetry("warm_up", duration=300, distance=0), at(200))
    assert started is True
    assert workout is not None and workout.duration == (60 if before == "warm_up" else 122)


def test_a_counter_missing_from_one_reading() -> None:
    """It is neither a new workout nor counted twice."""
    tracker = WorkoutTracker()
    tracker.update(run(100, distance=200), at(100))
    assert tracker.update(Telemetry(status="running"), at(102)) == (False, None)
    assert tracker.update(run(104, distance=208), at(104)) == (False, None)
    workout = tracker.finish()
    assert workout is not None and (workout.duration, workout.distance) == (104, 208)


def test_back_to_back_workouts() -> None:
    """A clock that starts again means a new workout, even if the stop was missed."""
    tracker = WorkoutTracker()
    tracker.update(run(500, distance=900), at(500))
    started, workout = tracker.update(run(5, distance=3), at(600))
    assert started is True
    assert workout is not None and workout.duration == 500
    assert tracker.active


def test_trying_the_belt_is_not_a_workout() -> None:
    """Under half a minute doesn't replace the last workout."""
    tracker = WorkoutTracker()
    tracker.update(run(0), at(0))
    tracker.update(run(20), at(20))
    assert tracker.update(Telemetry(status="idle"), at(22)) == (False, None)
    assert not tracker.active
