"""Estimate each motor's travel from acknowledged, timed commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil
from time import monotonic

from .calibration import fitted_motors, timing
from .const import CONF_START_DELAY, CONF_TRAVEL
from .layout import Control


def _endpoint_ms(remaining: float) -> int:
    """Round a complete stroke outward, allowing for sub-nanosecond clock noise."""
    return ceil(round(max(0, remaining), 6))


@dataclass(frozen=True)
class _Motor:
    """Track position in equivalent upward milliseconds, including on the way down."""

    up: int
    down: int
    delay: int
    baseline: float | None = None
    action: int = 0
    duration_ms: float = 0
    started: float = 0.0
    use_full_duration: bool = False

    @property
    def travel(self) -> int:
        return self.down if self.action == 2 else self.up

    @property
    def limit(self) -> int:
        if self.baseline is None:
            return self.travel
        if self.action == 1:
            remaining = self.up - self.baseline
        else:
            remaining = self.down * self.baseline / self.up
        return _endpoint_ms(remaining)

    @property
    def deadline(self) -> float:
        # A hold or full descent can stay active past the estimated endpoint.
        if self.use_full_duration:
            return self.started + self.duration_ms / 1000
        return self.started + min(self.limit, self.duration_ms) / 1000

    def position(self, now: float) -> float | None:
        if not self.action:
            return self.baseline
        # Check the full stroke before rounding anything for the UI or the wire.
        if self.duration_ms >= self.limit and now >= self.started + self.limit / 1000:
            return self.up if self.action == 1 else 0
        if self.baseline is None:
            return None
        if now >= self.started + self.duration_ms / 1000:
            elapsed = self.duration_ms
        else:
            elapsed = max(0.0, (now - self.started) * 1000)
        # Losing a fraction of an upward millisecond at every Stop or renewal can
        # accumulate into significant drift when lowering is slower than raising.
        change = -elapsed * self.up / self.down if self.action == 2 else elapsed
        return min(self.up, max(0, self.baseline + change))

    def direction(self, now: float) -> int:
        return self.action if self.started <= now < self.deadline else 0

    def fraction(self, now: float) -> float | None:
        """Report motor travel from the first millisecond. Only the drawing uses delay."""
        position = self.position(now)
        if position is None:
            return None
        return position / self.up

    def bounded(self, signed_ms: int, now: float) -> int:
        """Clip a new request to the remaining mechanical stroke, even if unreferenced."""
        if not signed_ms:
            return 0
        proposed = self.replace(signed_ms, now)
        elapsed = (now - proposed.started) * 1000
        remaining = proposed.limit - elapsed
        duration = min(abs(signed_ms), _endpoint_ms(remaining))
        return duration if signed_ms > 0 else -duration

    def replace(
        self, signed_ms: int, started: float, *, use_full_duration: bool = False
    ) -> _Motor:
        action = 1 if signed_ms > 0 else 2 if signed_ms < 0 else 0
        baseline = self.position(started)
        duration = abs(signed_ms)
        # Repeated hold pulses extend a continuous stroke. Preserve elapsed time
        # while the initial position is still unknown.
        if (
            baseline is None
            and action
            and self.action == action
            and self.started <= started <= self.deadline
        ):
            elapsed = (
                self.duration_ms
                if started == self.deadline
                else (started - self.started) * 1000
            )
            duration += elapsed
            started = self.started
        return _Motor(
            self.up,
            self.down,
            self.delay,
            baseline,
            action,
            duration,
            started,
            use_full_duration,
        )

    def delta(self, percent: int, now: float) -> int:
        """Return signed run time, with negative values indicating descent."""
        return self.delta_ms(round(self.up * percent / 100), now)

    def delta_ms(self, target: int, now: float) -> int:
        """Move to a fixed point in upward milliseconds using the actual direction."""
        position = self.position(now)
        if position is None:
            raise ValueError(
                "Fully lower or raise this section, or confirm the bed is flat first."
            )
        # A saved favourite may predate a shorter full-stroke calibration.
        target = min(target, self.up)
        difference = target - position
        duration = difference if difference >= 0 else difference * self.down / self.up
        if target == self.up:
            return _endpoint_ms(duration)
        if target == 0:
            return -_endpoint_ms(-duration)
        # A favourite has millisecond resolution. Do not turn a rounding
        # fraction into a corrective pulse on a much slower descent.
        if round(position) == target:
            return 0
        return round(duration)


class MotionTracker:
    """Keep independent physical sides, even when addressed simultaneously."""

    def __init__(
        self,
        controls: tuple[Control, ...],
        travel_ms: dict | None = None,
        start_delay_ms: dict | None = None,
    ) -> None:
        options = {CONF_TRAVEL: travel_ms or {}, CONF_START_DELAY: start_delay_ms or {}}
        self._snapshot_time: float | None = None
        self._sides: dict[int, dict[int, _Motor]] = {}
        for side, motor in fitted_motors(controls):
            self._sides.setdefault(side, {})[motor] = _Motor(
                *timing(options, side, motor)
            )
        self.shared = {
            control.section: control.motors[0]
            for control in controls
            if control.cbu == 0
            and control.action == 1
            and control.section != "all"
            and all(control.motors[0] in self._sides.get(side, {}) for side in (1, 2))
        }

    def _now(self) -> float:
        return monotonic() if self._snapshot_time is None else self._snapshot_time

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Read all positions at one instant during a synchronous state update."""
        previous = self._snapshot_time
        self._snapshot_time = self._now()
        try:
            yield
        finally:
            self._snapshot_time = previous

    def recalibrate(self, side: int, motor: int, values: tuple[int, int, int]) -> None:
        """Keep known physical motor travel when a stationary calibration changes."""
        previous = self._sides[side][motor].position(monotonic())
        self._sides[side][motor] = _Motor(
            *values, baseline=min(previous, values[0]) if previous is not None else None
        )

    def _value(self, cbu: int, motor: int, attr: str) -> int | None:
        values = {
            getattr(side[motor], attr)
            for side in self._targets(cbu).values()
            if motor in side
        }
        return values.pop() if len(values) == 1 else None

    def travel_ms(self, motor: int, action: int, cbu: int = 0) -> int | None:
        return self._value(cbu, motor, "up" if action == 1 else "down")

    def start_delay_ms(self, motor: int, cbu: int = 0) -> int | None:
        return self._value(cbu, motor, "delay")

    def sides(self, cbu: int, motors: tuple[int, ...] = ()) -> tuple[int, ...]:
        """Resolve the actual sides fitted with any of the requested motors."""
        return tuple(
            side_id
            for side_id, side in self._targets(cbu).items()
            if not motors or any(m in side for m in motors)
        )

    def visual_travel(self, cbu: int, motor: int) -> list[dict] | None:
        """Expose the individual mechanical positions for smooth card interpolation."""
        now = self._now()
        travel = []
        for side in self._targets(cbu).values():
            if motor not in side:
                continue
            state = side[motor]
            if (value := state.position(now)) is None:
                return None
            travel.append(
                {
                    "ms": round(value),
                    "up": state.up,
                    "down": state.down,
                    "delay": state.delay,
                    "direction": state.direction(now),
                    "remaining": max(0, round((state.deadline - now) * 1000)),
                }
            )
        return travel or None

    def _targets(self, cbu: int) -> dict[int, dict[int, _Motor]]:
        if cbu == 0:
            return self._sides
        if cbu not in self._sides:
            raise ValueError("This bed has no such independently adjustable side")
        return {cbu: self._sides[cbu]}

    def mark_flat(self, cbu: int) -> None:
        """Set a stationary, physically verified flat bed as the time reference."""
        for side in self._targets(cbu).values():
            for motor in side:
                state = side[motor]
                side[motor] = _Motor(state.up, state.down, state.delay, baseline=0)

    def invalidate(self, cbu: int) -> None:
        """Discard the reference and direction when motion is uncertain."""
        for side in self._targets(cbu).values():
            for motor in side:
                state = side[motor]
                side[motor] = _Motor(state.up, state.down, state.delay)

    def invalidate_lift(
        self, cbu: int, pending: tuple[int, ...] = (), *, lift_ms: int = 0
    ) -> None:
        """Drop interrupted references and observe a calibrated native backrest lift."""
        now = self._now()
        for side in self._targets(cbu).values():
            for motor, state in side.items():
                if (
                    motor in pending
                    or state.direction(now)
                    or (motor == 2 and not lift_ms)
                ):
                    state = side[motor] = _Motor(state.up, state.down, state.delay)
                if motor == 2 and lift_ms:
                    side[motor] = state.replace(lift_ms, now)

    def apply_frame(
        self,
        cbu: int,
        times: dict[int, int],
        started: float,
        *,
        use_full_duration: bool = False,
    ) -> None:
        """Install an acknowledged frame. Missing channels stop at the send time."""
        for side in self._targets(cbu).values():
            for motor, previous in side.items():
                side[motor] = previous.replace(
                    times.get(motor, 0), started, use_full_duration=use_full_duration
                )

    def apply(
        self, cbu: int, action: int, times: dict[int, int], started: float
    ) -> None:
        """Apply one same-direction motor command."""
        if action not in (0, 1, 2):
            raise ValueError("Invalid motor action")
        sign = (0, 1, -1)[action]
        self.apply_frame(
            cbu, {motor: sign * ms for motor, ms in times.items()}, started
        )

    def motor_ms(self, cbu: int, motor: int) -> int | None:
        now = self._now()
        values = [
            side[motor].position(now)
            for side in self._targets(cbu).values()
            if motor in side
        ]
        if not values or None in values:
            return None
        return round(sum(values) / len(values))

    def is_flat(self, cbu: int, motors: tuple[int, ...]) -> bool | None:
        """Check motor travel without rounding a small positive position to zero."""
        now = self._now()
        heights = [
            side[m].fraction(now)
            for side in self._targets(cbu).values()
            for m in motors
            if m in side
        ]
        if any(heights):
            return False
        return None if None in heights else True

    def percent(self, cbu: int, motors: tuple[int, ...]) -> int | None:
        """Average the addressed actuators' normalized travel for a group cover."""
        now = self._now()
        values = []
        for side in self._targets(cbu).values():
            for motor in motors:
                if motor not in side:
                    continue
                state = side[motor]
                if (fraction := state.fraction(now)) is None:
                    return None
                values.append(fraction)
        return round(100 * sum(values) / len(values)) if values else None

    @staticmethod
    def combine(frames: dict[int, dict[int, int]]) -> dict[int, dict[int, int]]:
        """Only broadcast when both sides need the same commands."""
        if len(frames) == 2 and frames[1] == frames[2]:
            return {0: frames[1]}
        return frames

    def bounded_frames(
        self, cbu: int, times: dict[int, int]
    ) -> dict[int, dict[int, int]]:
        """Route unpaired motors to their fitted side and bound each duration."""
        if not times:
            return {cbu: {}}
        now = self._now()
        frames = {}
        for side_id, side in self._targets(cbu).items():
            fitted = {
                m: side[m].bounded(ms, now) for m, ms in times.items() if m in side
            }
            if fitted:
                frames[side_id] = fitted
        return self.combine(frames)

    def hold_frame(
        self, side: int, motors: tuple[int, ...], signed_ms: int
    ) -> dict[int, int]:
        """Filter out absent motors, leaving endpoint correction to the person holding."""
        return {m: signed_ms for m in motors if m in self._sides[side]}

    def full_lower_frames(self, cbu: int) -> dict[int, dict[int, int]]:
        """Return full calibrated descents, independent of possibly stale estimates."""
        return self.combine(
            {
                side_id: {motor: -state.down for motor, state in side.items()}
                for side_id, side in self._targets(cbu).items()
            }
        )

    def paired_positions(self) -> dict[str, tuple[int | None, int | None]]:
        """Return the same left and right percentages shown on the individual covers."""
        return self._paired_positions(self._now())

    def _paired_positions(self, now: float) -> dict[str, tuple[int | None, int | None]]:
        def percent(side: int, motor: int) -> int | None:
            value = self._sides[side][motor].fraction(now)
            return round(100 * value) if value is not None else None

        return {
            section: (percent(1, m), percent(2, m))
            for section, m in self.shared.items()
        }

    def sync_plan(self, target: int) -> dict[int, int]:
        """Build a single destination frame after checking every common section."""
        if target not in (1, 2) or not self.shared:
            raise ValueError("Select an independently adjustable bed side")
        times = {}
        now = self._now()
        for section, pair in self._paired_positions(now).items():
            source_percent, target_percent = pair if target == 2 else pair[::-1]
            if source_percent is None or target_percent is None:
                raise ValueError(
                    "Establish both positions for every shared section before syncing"
                )
            if source_percent != target_percent:
                motor = self.shared[section]
                times[motor] = self._sides[target][motor].delta(source_percent, now)
        return times

    def plan(
        self, cbu: int, motors: tuple[int, ...], target: int
    ) -> dict[int, dict[int, int]]:
        """Build all frames before issuing any command. A split can require two."""
        now = self._now()
        frames = {}
        for side_id, side in self._targets(cbu).items():
            times = {m: side[m].delta(target, now) for m in motors if m in side}
            # If a moving section has just reached the requested position, send Stop.
            if any(times.values()) or any(side[m].direction(now) for m in times):
                frames[side_id] = times
        return self.combine(frames)

    def positions_known(self, cbu: int) -> bool:
        """A recall needs an estimate for every fitted motor, even on unequal sides."""
        now = self._now()
        return all(
            state.position(now) is not None
            for side in self._targets(cbu).values()
            for state in side.values()
        )

    def recall_plan(
        self, profiles: dict[int, dict[int, int]]
    ) -> dict[int, dict[int, int]]:
        """Preflight every physical side before sending a single motor command."""
        now = self._now()
        frames = {}
        for side_id, targets in profiles.items():
            # A shared saved profile can include motors only fitted on the other side.
            times = {
                motor: state.delta_ms(targets[motor], now)
                for motor, state in self._sides[side_id].items()
            }
            if any(times.values()):
                frames[side_id] = times
        return self.combine(frames)

    def favourite_frames(self, cbu: int) -> dict[int, dict[int, int]] | None:
        """Capture a matching pose even when each side took a different time."""
        now = self._now()
        frames = {}
        for side_id, side in self._targets(cbu).items():
            result = {}
            for motor, state in side.items():
                if (value := state.position(now)) is None:
                    return None
                result[motor] = round(value)
            frames[side_id] = result
        if len(frames) == 2 and any(
            a != b for a, b in self._paired_positions(now).values()
        ):
            return None
        return frames

    def position(self, cbu: int) -> dict[int, int] | None:
        """Return one timing profile if the same times work for both sides."""
        frames = self.favourite_frames(cbu)
        if not frames:
            return None
        if len(frames) == 1:
            return next(iter(frames.values()))
        left, right = frames[1], frames[2]
        if any(left[motor] != right[motor] for motor in left.keys() & right.keys()):
            return None
        return left | right

    def direction(self, cbu: int, motors: tuple[int, ...]) -> int:
        """Return the common active direction, or zero when idle or opposed."""
        now = self._now()
        directions = {
            side[motor].direction(now)
            for side in self._targets(cbu).values()
            for motor in motors
            if motor in side
        }
        directions.discard(0)
        return directions.pop() if len(directions) == 1 else 0

    def moving(self, cbu: int) -> bool:
        now = self._now()
        return any(
            motor.direction(now)
            for side in self._targets(cbu).values()
            for motor in side.values()
        )

    def remaining_ms(self, cbu: int, motor: int) -> int:
        now = self._now()
        return max(
            (
                max(0, round((state.deadline - now) * 1000))
                for side in self._targets(cbu).values()
                for number, state in side.items()
                if not motor or motor == number
            ),
            default=0,
        )

    def next_deadline(self) -> float | None:
        now = self._now()
        return min(
            (
                motor.deadline
                for side in self._sides.values()
                for motor in side.values()
                if motor.direction(now)
            ),
            default=None,
        )
