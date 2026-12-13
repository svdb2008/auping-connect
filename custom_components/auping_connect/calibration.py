"""Resolve measured motor timings for shared beds and independent bed sides."""

from collections.abc import Iterable, Mapping

from .const import (
    CONF_START_DELAY,
    CONF_TRAVEL,
    DEFAULT_START_DELAY_MS,
    DEFAULT_TRAVEL_MS,
)
from .layout import Control


def calibration_key(side: int, motor: int) -> str:
    """Return the settings key for a shared motor or an independent bedside motor."""
    return f"{side}_{motor}" if side else str(motor)


def timing(options: Mapping, side: int, motor: int) -> tuple[int, int, int]:
    """Return full up/down milliseconds and upward take-up, inheriting shared settings."""
    shared_key = str(motor)
    key = calibration_key(side, motor)
    default = DEFAULT_TRAVEL_MS[motor]
    travel = options.get(CONF_TRAVEL, {})
    delays = options.get(CONF_START_DELAY, {})
    up, down = travel.get(key, travel.get(shared_key, (default, default)))
    delay = delays.get(key, delays.get(shared_key, DEFAULT_START_DELAY_MS[motor]))
    # Some earlier calibrations have a total raise time below the nominal delay.
    return up, down, delay if 0 <= delay < up else 0


def fitted_motors(controls: Iterable[Control]) -> list[tuple[int, int]]:
    """List physical calibration targets once, omitting group targets on split beds."""
    motors = {(control.cbu, motor) for control in controls for motor in control.motors}
    independent = {(side, motor) for side, motor in motors if side != 0}
    return sorted(independent or motors)
