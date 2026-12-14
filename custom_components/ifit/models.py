"""Telemetry and workouts, independent of Home Assistant.

Pure Python with no Home Assistant or bleak imports.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional

# States of the console, from its workout mode field.
IDLE = "idle"
RUNNING = "running"
WARM_UP = "warm_up"
COOL_DOWN = "cool_down"
PAUSED = "paused"
SUMMARY = "summary"
SAFETY_KEY_OUT = "safety_key_out"
SLEEPING = "sleeping"
SERVICE = "service"
DEMO = "demo"
LOCKED = "locked"

_MODES = {
    1: IDLE,
    2: RUNNING,
    3: PAUSED,
    4: SUMMARY,
    5: SERVICE,
    6: SERVICE,
    7: SERVICE,
    8: SAFETY_KEY_OUT,
    9: DEMO,
    10: WARM_UP,
    11: COOL_DOWN,
    12: SLEEPING,
    13: RUNNING,  # resuming after a pause
    14: LOCKED,
    20: PAUSED,
}
STATUSES: List[str] = list(dict.fromkeys(_MODES.values()))

MOVING = frozenset({RUNNING, WARM_UP, COOL_DOWN})
IN_WORKOUT = MOVING | {PAUSED}

PULSE_SOURCES = {1: "hand_grip", 4: "bluetooth"}


@dataclass(frozen=True)
class Telemetry:
    """One reading of everything. None means the console doesn't report it."""

    status: Optional[str] = None
    speed: Optional[float] = None  # km/h
    incline: Optional[float] = None  # %
    distance: Optional[int] = None  # m, this workout
    duration: Optional[int] = None  # s, this workout
    calories: Optional[float] = None  # kcal, this workout
    power: Optional[int] = None  # W, the console's estimate
    heart_rate: Optional[int] = None  # bpm
    heart_rate_source: Optional[str] = None
    target_speed: Optional[float] = None  # km/h, what the belt is set to
    target_incline: Optional[float] = None  # %

    @classmethod
    def from_values(cls, values: Mapping[str, Any]) -> "Telemetry":
        """Interpret a telemetry read."""
        status = _MODES.get(values.get("mode", 0))
        moving = status in MOVING
        speed = values.get("actual_speed")
        if not speed and moving:
            # I_TL consoles report an actual speed of 0 while the belt is
            # running, so fall back on the speed it is set to.
            speed = values.get("target_speed", speed)
        elif speed is None and "target_speed" in values:
            speed = 0.0
        incline = values.get("actual_incline")
        if not incline:
            incline = values.get("target_incline", incline)
        pulse = values.get("pulse")
        has_pulse = pulse is not None and pulse.bpm > 0
        return cls(
            status=status,
            speed=speed,
            incline=incline,
            distance=values.get("current_distance"),
            duration=values.get("current_time"),
            calories=values.get("current_calories"),
            power=values.get("watts"),
            heart_rate=pulse.bpm if has_pulse else None,
            heart_rate_source=PULSE_SOURCES.get(pulse.source) if has_pulse else None,
            target_speed=values.get("target_speed"),
            target_incline=values.get("target_incline"),
        )


@dataclass(frozen=True)
class Workout:
    """Summary of a finished workout."""

    started_at: datetime
    ended_at: datetime
    duration: int  # s, without pauses
    distance: Optional[int] = None  # m
    calories: Optional[float] = None  # kcal
    average_speed: Optional[float] = None  # km/h
    max_speed: Optional[float] = None  # km/h
    max_incline: Optional[float] = None  # %
    average_heart_rate: Optional[int] = None  # bpm
    max_heart_rate: Optional[int] = None  # bpm

    def as_dict(self) -> Dict[str, Any]:
        """JSON-friendly form, for storage, events and attributes."""
        out = asdict(self)
        out["started_at"] = self.started_at.isoformat()
        out["ended_at"] = self.ended_at.isoformat()
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Workout":
        """The reverse of as_dict()."""
        values = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        for key in ("started_at", "ended_at"):
            values[key] = datetime.fromisoformat(values[key])
        return cls(**values)


class WorkoutTracker:
    """Recognise workouts in a stream of telemetry."""

    # Shorter ones are somebody trying the belt, not a workout.
    MIN_DURATION = 30

    def __init__(self) -> None:
        """Start outside a workout."""
        self._reset()

    def _reset(self) -> None:
        self.active = False
        self._started_at: Optional[datetime] = None
        self._last_seen: Optional[datetime] = None
        self._duration = 0
        self._distance: Optional[int] = None
        self._calories: Optional[float] = None
        self._max_speed: Optional[float] = None
        self._max_incline: Optional[float] = None
        self._pulses: List[int] = []

    @property
    def last_seen(self) -> Optional[datetime]:
        """When the workout was last seen going on."""
        return self._last_seen

    def update(self, t: Telemetry, now: datetime) -> "tuple[bool, Optional[Workout]]":
        """Take in a reading. Returns (a workout started, the workout that finished)."""
        finished = None
        if t.status in IN_WORKOUT:
            if self.active and (t.duration or 0) < self._duration:
                # The clock went back: this is the next workout already.
                finished = self.finish()
            started = not self.active
            if started:
                self.active = True
                # The console may have been counting since before we connected.
                self._started_at = now - timedelta(seconds=t.duration or 0)
            self._record(t, now)
            return started, finished
        # A missing safety key or an unknown mode is a passing state: wait and see.
        if self.active and t.status not in (None, SAFETY_KEY_OUT):
            if t.duration is not None and t.duration >= self._duration:
                self._record(t, now)  # the final totals
            finished = self.finish()
        return False, finished

    def _record(self, t: Telemetry, now: datetime) -> None:
        self._last_seen = now
        if t.duration is not None:
            self._duration = t.duration
        if t.distance is not None:
            self._distance = t.distance
        if t.calories is not None:
            self._calories = t.calories
        if t.status in MOVING:
            if t.speed is not None:
                self._max_speed = max(self._max_speed or 0.0, t.speed)
            if t.incline is not None:
                self._max_incline = (
                    t.incline if self._max_incline is None else max(self._max_incline, t.incline)
                )
            if t.heart_rate is not None:
                self._pulses.append(t.heart_rate)

    def finish(self) -> Optional[Workout]:
        """End the current workout; returns it unless it was too short to count."""
        workout = None
        if self.active and self._duration >= self.MIN_DURATION:
            assert self._started_at is not None and self._last_seen is not None
            workout = Workout(
                started_at=self._started_at,
                ended_at=self._last_seen,
                duration=self._duration,
                distance=self._distance,
                calories=None if self._calories is None else round(self._calories, 1),
                average_speed=None
                if self._distance is None
                else round(self._distance / self._duration * 3.6, 2),
                max_speed=self._max_speed,
                max_incline=self._max_incline,
                average_heart_rate=round(sum(self._pulses) / len(self._pulses))
                if self._pulses
                else None,
                max_heart_rate=max(self._pulses) if self._pulses else None,
            )
        self._reset()
        return workout
