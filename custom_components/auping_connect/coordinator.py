"""Refresh the bridge status and dispatch bounded motor commands."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AupingAuthError, AupingClient, AupingError, ModuleConfig
from .calibration import calibration_key, fitted_motors, timing
from .const import (
    CONF_BASE,
    CONF_LAYOUT_CODES,
    CONF_SECOND_BASE,
    CONF_SNOOZE,
    CONF_START_DELAY,
    CONF_SYNCHRONIZED,
    CONF_TRAVEL,
    DEFAULT_SNOOZE,
    DOMAIN,
    MAX_DURATION,
)
from .layout import Control, controls_for_layout, detect_layout
from .motion import MotionTracker
from .wake_settings import ALL_SECTIONS, BACKREST, wake_options, wake_settings

_LOGGER = logging.getLogger(__name__)
# A lost browser or release event can leave only this short device-side pulse.
PULSE_MS = 1200
# A Stop acknowledgement can arrive before the motor controller has gone idle.
# This integration-side margin applies only after a full descent, never per pulse.
LOWER_SETTLE_SECONDS = 0.25
ALARM_WINDOW = 30 * 60
# A suspended host or an overdue network reply must not start a late movement.
RISE_GRACE = 5
# Check for edits made outside HA just before an opted-in alarm. A consumed
# slot may already be zero when the follow-up movement is verified.
ALARM_CHECK_LEAD = 3


@dataclass(frozen=True, eq=False)
class _Run:
    """One submitted frame, possibly shared by two physical sides."""

    started: float
    signed_ms: dict[int, int]
    full_lower: bool
    alarm_epoch: int | None = None

    @property
    def deadline(self) -> float:
        return self.started + max(map(abs, self.signed_ms.values())) / 1000


@dataclass(frozen=True)
class _AlarmResponse:
    """Keep the original native alarm time even when full rise renews the window."""

    epoch: int
    expires: float
    timer: asyncio.TimerHandle


@dataclass(frozen=True)
class HeldControl:
    """Identify a pressed arrow so a late renewal cannot restart stopped motion."""

    token: str
    control: Control
    deadline: float
    renew_until: float


class AupingCoordinator(DataUpdateCoordinator[ModuleConfig]):
    """Share one status poll and serialize command submissions per bridge."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: AupingClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=60),
            always_update=False,
        )
        self.client = client
        self.entry = entry
        self.layout = {
            key: entry.data[key]
            for key in (CONF_BASE, CONF_SECOND_BASE, CONF_SYNCHRONIZED)
        }
        self.controls = controls_for_layout(**self.layout)
        self.motion = MotionTracker(
            self.controls,
            entry.options.get(CONF_TRAVEL),
            entry.options.get(CONF_START_DELAY),
        )
        self._widths = {control.cbu: control.channel_count for control in self.controls}
        self._command_lock = asyncio.Lock()
        self._held: dict[int, HeldControl] = {}
        self._motion_timer: asyncio.TimerHandle | None = None
        self._motion_listeners: dict[int, set[Callable[[], None]]] = {}
        # Per physical side and motor, independent of how the frame was addressed.
        self._runs: dict[int, _Run] = {}
        self._starting_lower: tuple[int, ...] = ()
        self._lower_ready_at: dict[int, float] = {}
        self._takeovers: dict[int, tuple[int, str, str | None]] = {}
        self._pending_motors: dict[int, tuple[int, ...]] = {}
        self._unconfirmed_stops: set[int] = set()
        self._stop_timer: asyncio.TimerHandle | None = None
        self._stop_versions = dict.fromkeys(self.motion.sides(0), 0)
        self._identity_ok = True
        self._sending_hold: HeldControl | None = None
        self._ending: set[int] = set()
        self._waiting_move = False
        self._waiting_hold: tuple[int, str, str] | None = None
        self._last_stopped: dict[int, float] = {}
        self._alarm_lock = asyncio.Lock()
        self._responding: set[int] = set()
        self._alarm_edits = dict.fromkeys(self.motion.sides(0), 0)
        self._alarm_timers: dict[tuple[int, int], asyncio.TimerHandle] = {}
        self._alarm_check: asyncio.TimerHandle | None = None
        self._last_schedule_read = 0.0
        self._alarm_listeners: dict[int, set[Callable[[int], None]]] = {}
        self._last_alarm: dict[int, int] = {}
        self._due: dict[int, _AlarmResponse] = {}
        self._native_lift: set[int] = set()
        self._rises: dict[int, asyncio.TimerHandle] = {}
        self._rise_lock = asyncio.Lock()
        self._alarm_versions = dict.fromkeys(self.motion.sides(0), 0)
        self._activity = dict.fromkeys(self.motion.sides(0), 0)
        self._closed = False
        entry.async_on_unload(self._shutdown_timers)
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stop_on_shutdown)
        )

    async def _stop_on_shutdown(self, _event) -> None:
        await self.async_stop_before_unload()

    @property
    def command_pending(self) -> bool:
        return self._command_lock.locked()

    def _supersede(self, cbu: int) -> None:
        """Invalidate only pending requests for the addressed physical side(s)."""
        for side in self.motion.sides(cbu):
            self._stop_versions[side] += 1
            self._takeovers.pop(side, None)
            self._cancel_rise(side, notify=True)

    def stationary(self, cbu: int, *, allow_native: bool = False) -> bool:
        """An unconfirmed Stop is not a suitable reference for a calibration."""
        return not (
            self.command_pending
            or (
                self.motion.moving(cbu)
                and not (allow_native and cbu in self._native_lift)
            )
            or any(
                side in self._unconfirmed_stops
                or side in self._runs
                or side in self._takeovers
                for side in self.motion.sides(cbu)
            )
        )

    async def async_set_wake_setting(
        self, side: int, key: str, value: float | str | bool
    ) -> None:
        """Only arm future alarms. Editing an active countdown cancels it."""
        if self._closed or side not in self.motion.sides(0):
            raise ServiceValidationError("Select an available alarm side")
        updated = wake_options(self.entry.options, side, key, value)
        if wake_settings(updated, side) == wake_settings(self.entry.options, side):
            return
        self._cancel_rise(side)
        self.hass.config_entries.async_update_entry(self.entry, options=updated)
        self._schedule_alarm_check()
        self.async_update_listeners()

    async def async_set_timing(
        self, side: int, motor: int, key: str, seconds: float
    ) -> None:
        """Change one stationary actuator's calibration without reloading the bridge."""
        if (side, motor) not in fitted_motors(self.controls) or key not in (
            "up",
            "down",
            "delay",
        ):
            raise ServiceValidationError(
                "Select a fitted motor and a valid timing setting"
            )
        if (
            isinstance(seconds, bool)
            or not math.isfinite(seconds)
            or not (0 <= seconds <= 30)
            or not (seconds * 10).is_integer()
        ):
            raise ServiceValidationError("Use seconds in steps of 0.1, up to 30")
        if self._closed or not self.stationary(side):
            raise ServiceValidationError(
                "Wait until this side is stationary to change its timing"
            )
        options = self.entry.options
        values = dict(
            zip(("up", "down", "delay"), timing(options, side, motor), strict=True)
        )
        value = round(seconds * 1000)
        if values[key] == value:
            return
        values[key] = value
        up, down, delay = values["up"], values["down"], values["delay"]
        if not (0 <= delay < up and down > 0):
            raise ServiceValidationError(
                "Travel times must be positive and the start delay shorter than total raise time"
            )
        index = calibration_key(side, motor)
        updated = {
            **options,
            CONF_TRAVEL: {**options.get(CONF_TRAVEL, {}), index: [up, down]},
            CONF_START_DELAY: {**options.get(CONF_START_DELAY, {}), index: delay},
        }
        self.hass.config_entries.async_update_entry(self.entry, options=updated)
        self._cancel_rise(side)
        self.motion.recalibrate(side, motor, (up, down, delay))
        self.async_update_listeners()

    @callback
    def _shutdown_timers(self) -> None:
        self._closed = True
        if self._motion_timer:
            self._motion_timer.cancel()
        if self._stop_timer:
            self._stop_timer.cancel()
        self._runs.clear()
        self._cancel_alarms()
        self._held.clear()
        self._motion_listeners.clear()
        self._alarm_listeners.clear()

    async def async_stop_before_unload(self) -> None:
        """Do not abandon a running motor when the integration reloads."""
        self._supersede(0)
        self._closed = True
        async with self._command_lock:
            targets = self._runs.keys() | self._unconfirmed_stops
            if targets == {1, 2}:
                targets = {0}
            for side in targets if self._identity_ok else ():
                try:
                    await self._send(side, {}, reason="unload")
                except AupingError:
                    _LOGGER.warning("Could not confirm motor stop during unload")
            self._shutdown_timers()

    @callback
    def async_listen_motion(
        self, cbu: int, listener: Callable[[], None]
    ) -> Callable[[], None]:
        """Track live position entities separately from configuration/status polls."""
        listeners = self._motion_listeners.setdefault(cbu, set())
        listeners.add(listener)
        return lambda: listeners.discard(listener)

    @callback
    def async_update_listeners(self) -> None:
        """Keep all published estimates on a common sample time."""
        with self.motion.snapshot():
            super().async_update_listeners()

    @callback
    def _motion_changed(self, *changed: int, all_entities: bool = False) -> None:
        """Publish changed sides and their combined covers, including the final tick."""
        if self._closed:
            return
        if self._motion_timer:
            self._motion_timer.cancel()
            self._motion_timer = None
        deadline = self.motion.next_deadline()
        if deadline is not None:
            # A native lift has no HA command deadline. Include its last tick
            # without refreshing that side during every future movement.
            observing = [s for s in self._native_lift if self.motion.moving(s)]
            self._motion_timer = self.hass.loop.call_later(
                max(0.001, min(0.25, deadline - time.monotonic())),
                self._motion_changed,
                *observing,
            )
        if all_entities:
            self.async_update_listeners()
            return
        targets = set(self._runs)
        for cbu in changed:
            targets.update(self.motion.sides(cbu))
        if targets:
            targets.add(0)
        with self.motion.snapshot():
            for cbu in targets:
                for listener in tuple(self._motion_listeners.get(cbu, ())):
                    try:
                        listener()
                    except Exception:
                        _LOGGER.exception("Could not publish position for side %s", cbu)

    def _cancel_holds(self, cbu: int) -> None:
        for side in self.motion.sides(cbu):
            self._held.pop(side, None)

    async def _wait_for_stop(self, control: Control) -> None:
        """Accept one quick follow-up movement while an explicit Stop is acknowledged."""
        if not self.command_pending or not self._ending or self._waiting_move:
            return
        self._waiting_move = True
        versions = self._stop_versions.copy()
        sides = self.motion.sides(control.cbu, control.motors)
        try:
            # Do not plan against an estimate that is moving while Stop is in flight.
            async with asyncio.timeout(PULSE_MS / 1000):
                async with self._command_lock:
                    if any(
                        versions[s] != self._stop_versions[s]
                        or s in self._unconfirmed_stops
                        for s in sides
                    ):
                        raise HomeAssistantError(
                            "The previous Stop was superseded or unconfirmed"
                        )
        except TimeoutError as err:
            raise HomeAssistantError(
                "The module has not confirmed Stop. No move was sent."
            ) from err
        finally:
            self._waiting_move = False

    @callback
    def async_listen_alarm(
        self, cbu: int, listener: Callable[[int], None]
    ) -> Callable[[], None]:
        listeners = self._alarm_listeners.setdefault(cbu, set())
        listeners.add(listener)
        return lambda: listeners.discard(listener)

    def _cancel_alarms(self) -> None:
        if self._alarm_check:
            self._alarm_check.cancel()
            self._alarm_check = None
        self._last_schedule_read = 0.0
        for timer in self._alarm_timers.values():
            timer.cancel()
        self._alarm_timers.clear()
        for side in tuple(self._due):
            self._end_response(side)

    def _end_response(self, side: int) -> None:
        self._cancel_rise(side)
        if response := self._due.pop(side, None):
            response.timer.cancel()

    def _open_response(self, side: int, epoch: int, expires: float) -> None:
        """Replace the expiry timer without emitting another alarm event."""
        if previous := self._due.get(side):
            previous.timer.cancel()
        self._due[side] = _AlarmResponse(
            epoch,
            expires,
            self.hass.loop.call_later(
                max(0, expires - time.time()), self._expire_alarm, side, epoch, expires
            ),
        )

    def _cancel_rise(self, side: int, *, notify: bool = False) -> None:
        if timer := self._rises.pop(side, None):
            timer.cancel()
            if notify and not self._closed:
                self.async_update_listeners()

    def full_rise_at(self, side: int) -> str | None:
        """Publish the deadline only while the current alarm owns a pending rise."""
        if side not in self._rises:
            return None
        delay = wake_settings(self.entry.options, side)["rise_delay"]
        return datetime.fromtimestamp(self._due[side].epoch + delay, UTC).isoformat()

    def full_rise_active(self, side: int) -> bool:
        """Only report a motor command belonging to this side's current alarm."""
        run = self._runs.get(side)
        return (
            run is not None
            and run.alarm_epoch is not None
            and run.alarm_epoch == self.alarm_due(side)
        )

    def alarm_lower_target(self, side: int) -> str:
        """Use only the backrest when the optional full rise is switched off."""
        settings = wake_settings(self.entry.options, side)
        return settings["rise_target"] if settings["full_rise"] else BACKREST

    def alarm_lower_frame(self, side: int) -> dict[int, int]:
        """Use the same complete top-to-flat times as Lower fully on this side."""
        down = self.motion.full_lower_frames(side)[side]
        if self.alarm_lower_target(side) == ALL_SECTIONS:
            return down
        return {2: down[2]}

    @callback
    def _rise_due(self, side: int, epoch: int) -> None:
        """Retain the timer as the cancellation token until the actual movement."""
        if (timer := self._rises.get(side)) and not self._closed:
            self.hass.async_create_task(
                self._unanswered_alarm(side, epoch, timer), "Auping unanswered alarm"
            )

    async def _unanswered_alarm(
        self, side: int, epoch: int, timer: asyncio.TimerHandle
    ) -> None:
        """Verify the same live alarm once. Never catch up a missed rise or retry."""
        settings = wake_settings(self.entry.options, side)

        def current() -> bool:
            return (
                self._rises.get(side) is timer
                and not self._closed
                and self._identity_ok
                and self.last_update_success
                and self.alarm_due(side) == epoch
                and settings["full_rise"]
                and settings == wake_settings(self.entry.options, side)
                and self.hass.loop.time() <= timer.when() + RISE_GRACE
                and -0.001 <= time.time() - epoch - settings["rise_delay"] <= RISE_GRACE
            )

        try:
            # Two independent alarms may mature together. Verify each separately
            # without blocking manual Stop, Snooze or Dismiss on the other side.
            async with self._rise_lock:
                if not current():
                    return
                await self._read_alarm()
                await self._wait_for_alarm_motor()
                if (
                    not current()
                    or not self.stationary(side)
                    or any(
                        slot not in (0, epoch)
                        for slot in self._alarm_slots(self.data, side)
                    )
                ):
                    return
                motors = {
                    motor: MAX_DURATION
                    for fitted_side, motor in fitted_motors(self.controls)
                    if fitted_side == side
                    and (motor == 2 or settings["rise_target"] == ALL_SECTIONS)
                }
                frames = self.motion.bounded_frames(side, motors)
                # The delay can span the entire original response window. Give
                # the user time to answer even if the target is already reached.
                self._open_response(side, epoch, time.time() + ALARM_WINDOW)
                if any(frames[side].values()):
                    await self._write(
                        frames,
                        reason="unanswered alarm",
                        guard=current,
                        alarm_epoch=epoch,
                    )
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not complete the unanswered alarm rise for side %s: %s",
                side,
                err,
            )
        finally:
            if self._rises.get(side) is timer:
                self._cancel_rise(side, notify=True)

    def user_adjusted(self, cbu: int) -> None:
        """A new movement or flat reference supersedes a pending alarm response."""
        changed = False
        for side in self.motion.sides(cbu):
            self._activity[side] += 1
            changed |= side in self._due
            self._end_response(side)
        if changed:
            self.async_update_listeners()

    @callback
    def _expire_alarm(self, side: int, epoch: int, expires: float) -> None:
        response = self._due.get(side)
        if response and response.epoch == epoch and response.expires == expires:
            self._end_response(side)
            self.async_update_listeners()

    def alarm_due(self, side: int) -> int | None:
        """Only offer explicit responses for this live wake-up session."""
        response = self._due.get(side)
        if response and time.time() < response.expires:
            return response.epoch
        return None

    @callback
    def _alarm_due(self, cbu: int, epoch: int) -> None:
        """Observe the native timer without sending a competing motor command."""
        if not (timer := self._alarm_timers.pop((cbu, epoch), None)):
            return
        timer.cancel()
        if self._closed or self._last_alarm.get(cbu) == epoch:
            return
        # A monotonic timer can mature too early after the host clock moves back.
        if (remaining := epoch - time.time()) > 0.001:
            self._alarm_timers[cbu, epoch] = self.hass.loop.call_later(
                remaining, self._alarm_due, cbu, epoch
            )
            return
        self._last_alarm[cbu] = epoch
        self._alarm_versions[cbu] += 1
        self._supersede(cbu)
        self._cancel_holds(cbu)
        self._forget(cbu)
        self._schedule_stop()
        self._native_lift.add(cbu)
        settings = wake_settings(self.entry.options, cbu)
        self.motion.invalidate_lift(
            cbu,
            self._pending_motors.get(cbu, ()),
            lift_ms=round(settings["lift_time"] * 1000),
        )
        self._end_response(cbu)
        window = ALARM_WINDOW
        if (
            settings["full_rise"]
            and self._identity_ok
            and self.last_update_success
            and time.time() - epoch <= RISE_GRACE
            and 0 < epoch - self._last_schedule_read <= ALARM_CHECK_LEAD + 1
            and all(slot == epoch for slot in self._alarm_slots(self.data, cbu))
            and cbu not in self._pending_motors
            and cbu not in self._unconfirmed_stops
            and not self._alarm_edits[cbu]
        ):
            # Count from observation so even the minimum setting leaves the
            # module its entire native lift. Never write a second native alarm.
            self._rises[cbu] = self.hass.loop.call_later(
                settings["rise_delay"], self._rise_due, cbu, epoch
            )
            window += RISE_GRACE
        self._open_response(cbu, epoch, epoch + window)
        self._motion_changed(all_entities=True)
        for listener in tuple(self._alarm_listeners.get(cbu, ())):
            listener(epoch)

    def _alarm_slots(self, config: ModuleConfig, cbu: int) -> tuple[int | None, ...]:
        if cbu == 1 or self.layout[CONF_SECOND_BASE] == "none":
            return (config.alarm_a_utc,)
        if cbu == 2:
            return (config.alarm_b_utc,)
        return (config.alarm_a_utc, config.alarm_b_utc)

    def _track_alarms(self, config: ModuleConfig) -> None:
        """Follow future slots only. Synchronized bases can report the same time twice."""
        now = time.time()
        wanted = set()
        for side in self.motion.sides(0):
            for epoch in self._alarm_slots(config, side):
                if epoch and epoch > now and epoch != self._last_alarm.get(side):
                    wanted.add((side, epoch))
                    self._end_response(side)
        for key, timer in tuple(self._alarm_timers.items()):
            if key[1] <= now:
                # A readback can complete while the due callback is queued.
                self._alarm_due(*key)
            elif key not in wanted:
                timer.cancel()
                self._alarm_timers.pop(key)
        for side, epoch in wanted:
            # Re-anchor the monotonic timer to UTC on each poll in case the
            # host clock was corrected. A stale callback checks its slot again.
            if timer := self._alarm_timers.get((side, epoch)):
                timer.cancel()
            self._alarm_timers[side, epoch] = self.hass.loop.call_later(
                epoch - now, self._alarm_due, side, epoch
            )
        self._last_schedule_read = now
        self._schedule_alarm_check()

    def _schedule_alarm_check(self) -> None:
        """One shared refresh for simultaneous alarms, only for opted-in sides."""
        if self._alarm_check:
            self._alarm_check.cancel()
            self._alarm_check = None
        upcoming = [
            epoch
            for side, epoch in self._alarm_timers
            if epoch - self._last_schedule_read > ALARM_CHECK_LEAD + 1
            and wake_settings(self.entry.options, side)["full_rise"]
        ]
        if upcoming:
            self._alarm_check = self.hass.loop.call_later(
                max(0, min(upcoming) - time.time() - ALARM_CHECK_LEAD),
                self._verify_upcoming,
            )

    @callback
    def _verify_upcoming(self) -> None:
        self._alarm_check = None
        if not self._closed:
            self.hass.async_create_task(
                self.async_refresh(), "Verify upcoming Auping wake-up"
            )

    def _identity_changed(self) -> None:
        """Fence old callbacks and writes if the host now identifies another bed."""
        self._identity_ok = False
        for side in self._alarm_versions:
            self._alarm_versions[side] += 1
        self._supersede(0)
        self._cancel_holds(0)
        self.motion.invalidate(0)
        self._runs.clear()
        self._unconfirmed_stops.clear()
        self._schedule_stop()
        self._cancel_alarms()

    def _connection_lost(self) -> None:
        """Cancel pending moves and renewals but preserve release and final Stop."""
        self._supersede(0)
        self.motion.invalidate(0)
        for side, lease in self._held.items():
            self._held[side] = replace(lease, renew_until=0)

    async def _async_update_data(self) -> ModuleConfig:
        try:
            config = await self.client.get_config()
        except AupingAuthError as err:
            self._connection_lost()
            raise ConfigEntryAuthFailed("The module rejected its sharing code") from err
        except AupingError as err:
            self._connection_lost()
            raise UpdateFailed(str(err)) from err
        if config.mac != self.entry.unique_id:
            self._identity_changed()
            raise UpdateFailed("The address now belongs to a different Connect module")
        detected = detect_layout(config)
        if detected is None:
            changed = [
                config.cbu_type,
                config.bed_type,
                config.sync,
            ] != self.entry.data.get(CONF_LAYOUT_CODES)
        else:
            changed = detected != self.layout
        if changed:
            self._identity_changed()
            raise UpdateFailed("The bed layout changed. Reconfigure Auping Connect.")
        if not self._closed:
            self._identity_ok = True
            self._track_alarms(config)
        return config

    @callback
    def _schedule_stop(self) -> None:
        """One final zero frame per side, after its last channel has expired."""
        if self._stop_timer is not None:
            self._stop_timer.cancel()
            self._stop_timer = None
        if self._closed or not self._runs:
            return
        deadline = min(run.deadline for run in self._runs.values())
        self._stop_timer = self.hass.loop.call_later(
            max(0, deadline - time.monotonic()), self._stop_due, dict(self._runs)
        )

    @callback
    def _stop_due(self, expected) -> None:
        self._stop_timer = None
        if not self._closed:
            self.hass.async_create_task(self._finish_due(expected), "Auping motor stop")

    def _forget(self, cbu: int) -> None:
        for side in self.motion.sides(cbu):
            self._runs.pop(side, None)

    async def _send(
        self,
        cbu: int,
        times: dict[int, int],
        *,
        reason: str = "movement",
        use_full_duration: bool = False,
        full_lower: bool = False,
        alarm_epoch: int | None = None,
    ) -> None:
        """One acknowledged frame replaces every motor on its physical side(s)."""
        started = time.monotonic()
        sides = self.motion.sides(cbu)
        owners = self._alarm_versions.copy()
        if not self._identity_ok:
            raise HomeAssistantError("The module identity or layout changed")
        motors = {motor: ms for motor, ms in times.items() if ms}
        run = _Run(started, motors, full_lower, alarm_epoch) if motors else None
        if run and alarm_epoch is not None:
            # The automatic continuation belongs to the alarm. Retire only
            # the pending rise, leaving Snooze and Dismiss available.
            self._cancel_rise(cbu)
        elif run:
            self.user_adjusted(cbu)
        if not run and reason in {
            "explicit stop",
            "timed stop",
            "hold release",
        }:
            self._ending.update(sides)
        _LOGGER.debug("Motor request %s side=%s signed_ms=%s", reason, cbu, times)
        # A wake-up may start after the module has received this movement,
        # before its acknowledgement has updated the position model.
        self._pending_motors = dict.fromkeys(sides, tuple(motors))
        try:
            await self.client.move_signed(cbu, times, channel_count=self._widths[cbu])
        except (AupingError, asyncio.CancelledError) as err:
            if run and not isinstance(err, AupingAuthError):
                # The motor request may have arrived. Keep a final zero deadline
                # in case even the immediate recovery Stop cannot reach the hub.
                for side in sides:
                    if owners[side] == self._alarm_versions[side]:
                        self._runs[side] = run
            raise
        finally:
            self._pending_motors.clear()
            self._ending.difference_update(sides)
        if not self._identity_ok:
            raise HomeAssistantError("The module identity or layout changed")
        if run and full_lower:
            # The module times each motor itself. Network delivery must not
            # consume any of the stroke before our final Stop. An explicit
            # Stop still interrupts immediately and a failed send keeps the
            # original recovery deadline. Holds retain their press deadline.
            started = time.monotonic()
            run = replace(run, started=started)
            _LOGGER.debug(
                "Full descent confirmed for %s side=%s signed_ms=%s, final Stop in %.3f s",
                reason,
                cbu,
                motors,
                run.deadline - started,
            )
        for side in sides:
            if owners[side] != self._alarm_versions[side]:
                # The native wake-up took over during the HTTP round trip.
                continue
            self.motion.apply_frame(
                side, times, started, use_full_duration=use_full_duration or full_lower
            )
            if run:
                self._runs[side] = run
            else:
                previous = self._runs.pop(side, None)
                self._native_lift.discard(side)
                self._unconfirmed_stops.discard(side)
                self._last_stopped[side] = time.monotonic()
                if previous and previous.full_lower:
                    self._lower_ready_at[side] = (
                        self._last_stopped[side] + LOWER_SETTLE_SECONDS
                    )

    async def _finish_due(self, expected) -> None:
        """A stale callback may never stop its successor, even after waiting on I/O."""
        async with self._command_lock:
            if self._closed:
                return
            now = time.monotonic()
            due = {
                side: run
                for side, run in expected.items()
                if self._runs.get(side) is run and run.deadline <= now
            }
            if len(due) == 2 and due[1] is due[2]:
                due = {0: due[1]}
            try:
                for cbu, run in due.items():
                    if not self._identity_ok or any(
                        self._runs.get(s) is not run for s in self.motion.sides(cbu)
                    ):
                        continue
                    try:
                        await self._send(cbu, {}, reason="timed stop")
                        self._cancel_holds(cbu)
                    except (AupingError, asyncio.CancelledError) as err:
                        self._forget(cbu)
                        self._unconfirmed_stops.update(self.motion.sides(cbu))
                        self._cancel_holds(cbu)
                        self.motion.invalidate(cbu)
                        if isinstance(err, asyncio.CancelledError):
                            raise
                        _LOGGER.error(
                            "The Connect module did not confirm a timed stop for side %s: %s",
                            cbu,
                            err,
                        )
            finally:
                self._schedule_stop()
                self._motion_changed(
                    *due,
                    all_entities=any(
                        run.alarm_epoch is not None for run in due.values()
                    ),
                )

    async def _best_effort_stop(self, cbu: int) -> None:
        """Never retry a failed movement. Try a zero frame after an uncertain write."""
        try:
            await self._send(cbu, {}, reason="recovery stop")
        except AupingError:
            _LOGGER.warning("Could not confirm a stop after a failed movement")

    async def _interrupt_lower(
        self, control: Control, token: str | None = None
    ) -> bool:
        """Stop a full descent once, then allow the new control to take over.

        A motor can have expired while its siblings are still lowering. Look at
        ownership of the physical side, independent of direction or channel.
        """
        sides = self.motion.sides(control.cbu, control.motors)
        for side in sides:
            self._takeovers.pop(side, None)
        stop = {
            side: {}
            for side in sides
            if side in self._starting_lower
            or ((run := self._runs.get(side)) is not None and run.full_lower)
        }
        if not stop and not any(
            self._lower_ready_at.get(side, 0) > time.monotonic() for side in sides
        ):
            return True

        # A Stop can queue behind a full descent still awaiting its first reply.
        # Fence any unsent half before waiting. A later press owns its own turn.
        for side in stop:
            self._supersede(side)
        owner = (control.cbu, control.section, token)
        for side in sides:
            self._takeovers[side] = owner

        def current() -> bool:
            return all(self._takeovers.get(side) is owner for side in sides)

        try:
            if stop:
                await self._write(self.motion.combine(stop), reason="explicit stop")
            if not current():
                return False
            ready = max(self._lower_ready_at.get(side, 0) for side in sides)
            remaining = ready - time.monotonic()
            if remaining > 0:
                # Do not lock out release, Stop, or the other side's deadline.
                _LOGGER.debug(
                    "Waiting %.3fs after full descent on %s", remaining, sides
                )
                await asyncio.sleep(remaining)
                if current() and self._ending:
                    await self._wait_for_stop(control)
            return current()
        finally:
            for side in sides:
                if self._takeovers.get(side) is owner:
                    self._takeovers.pop(side)

    async def async_command(self, control: Control, duration_ms: int) -> None:
        """Run up to the calibrated end, or explicitly stop the addressed motor bank."""
        if not control.action:
            # A user Stop during the settling pause only has to cancel the
            # pending start if every requested side has already confirmed Stop.
            stopped = not self.command_pending and all(
                side in self._takeovers
                and side not in self._runs
                and side not in self._unconfirmed_stops
                and self._lower_ready_at.get(side, 0) > time.monotonic()
                for side in self.motion.sides(control.cbu)
            )
            self._supersede(control.cbu)
            if not stopped:
                await self._write({control.cbu: {}}, reason="explicit stop")
            return
        await self._wait_for_stop(control)
        requested = time.monotonic()
        if not await self._interrupt_lower(control):
            return
        signed = -duration_ms if control.action == 2 else duration_ms
        times = dict.fromkeys(control.motors, signed)

        def plan(cbu: int) -> dict[int, dict[int, int]]:
            return self.motion.bounded_frames(cbu, times)

        await self._write(plan(control.cbu), replan=plan, requested=requested)

    async def async_set_position(self, up: Control, target: int) -> None:
        """Use actual elapsed travel on every affected motor, never a group mean."""
        if type(target) is not int or not 0 <= target <= 100:
            raise ServiceValidationError("Enter a percentage from 0 to 100")
        await self._wait_for_stop(up)
        requested = time.monotonic()

        def plan(cbu: int) -> dict[int, dict[int, int]]:
            if target in (0, 100):
                signed = MAX_DURATION if target else -MAX_DURATION
                return self.motion.bounded_frames(cbu, dict.fromkeys(up.motors, signed))
            try:
                return self.motion.plan(cbu, up.motors, target)
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err

        # Validate partial targets before interrupting an unreferenced descent.
        if target not in (0, 100) and self.motion.percent(up.cbu, up.motors) is None:
            raise ServiceValidationError(
                "Fully lower or raise this section, or confirm the bed is flat first."
            )
        if not await self._interrupt_lower(up):
            return
        frames = plan(up.cbu)
        if frames:
            await self._write(frames, replan=plan, requested=requested)

    async def async_sync(self, target: int) -> None:
        """Match shared motor percentages with one movement on the chosen side."""
        if (
            self.command_pending
            or self._runs
            or self._takeovers
            or self.motion.moving(0)
        ):
            raise ServiceValidationError(
                "Wait until both sides have stopped before syncing"
            )
        if self._unconfirmed_stops:
            raise ServiceValidationError("Confirm Stop on both sides before syncing")
        try:
            times = self.motion.sync_plan(target)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        if times:
            await self._write({target: times}, reason="sync")

    async def async_hold(self, control: Control, token: str, renew: bool) -> None:
        """Extend only a matching, unexpired hold, for at most 30 seconds total."""
        requested = time.monotonic()
        if self._ending and not self._waiting_move:
            self._waiting_hold = (control.cbu, control.section, token)
            try:
                await self._wait_for_stop(control)
                if self._waiting_hold is None:
                    return
            finally:
                self._waiting_hold = None
        if not renew and not await self._interrupt_lower(control, token):
            return
        now = time.monotonic()
        if not renew and now - requested >= PULSE_MS / 1000:
            raise HomeAssistantError("Hold ended. Press the control again.")
        deadline = requested + MAX_DURATION / 1000
        sides = self.motion.sides(control.cbu, control.motors)
        if renew:
            sides = tuple(
                side
                for side in sides
                if (lease := self._held.get(side))
                and side in self._runs
                and lease.token == token
                and lease.control == control
                and now < lease.renew_until
            )
            if not sides:
                raise HomeAssistantError("Hold ended. Press the control again.")
            deadline = self._held[sides[0]].deadline
        duration = min(PULSE_MS, int((deadline - now) * 1000))
        if duration < 1:
            raise HomeAssistantError("Hold ended. Press the control again.")
        held = HeldControl(token, control, deadline, now + duration / 1000)
        signed = -duration if control.action == 2 else duration
        frames = {
            side: self.motion.hold_frame(side, control.motors, signed) for side in sides
        }
        if frames:
            await self._write(
                self.motion.combine(frames),
                held=held,
                reason="hold renewal" if renew else "hold start",
            )

    async def async_release(self, up: Control, token: str) -> None:
        """End only the still-active side(s) owned by this exact browser press."""
        for side in self.motion.sides(up.cbu, up.motors):
            if self._takeovers.get(side) == (up.cbu, up.section, token):
                self._takeovers.pop(side)
        if self._waiting_hold == (up.cbu, up.section, token):
            self._waiting_hold = None
        if (sending := self._sending_hold) and (
            sending.control.cbu,
            sending.control.section,
            sending.token,
        ) == (up.cbu, up.section, token):
            self._sending_hold = None
        async with self._command_lock:
            if self._closed:
                return
            stops = {}
            for side in self.motion.sides(up.cbu, up.motors):
                lease = self._held.get(side)
                if (
                    lease
                    and lease.token == token
                    and lease.control.cbu == up.cbu
                    and lease.control.section == up.section
                ):
                    self._held.pop(side, None)
                    if side in self._runs:
                        stops[side] = {}
            if not stops:
                _LOGGER.debug(
                    "Ignored release for superseded or completed hold on %s", up.section
                )
                return
            try:
                for cbu in self.motion.combine(stops):
                    await self._send(cbu, {}, reason="hold release")
            except (AupingError, asyncio.CancelledError) as err:
                self._unconfirmed_stops.update(self.motion.sides(cbu))
                self.motion.invalidate(cbu)
                if isinstance(err, asyncio.CancelledError):
                    raise
                raise HomeAssistantError(str(err)) from err
            finally:
                self._schedule_stop()
                self._motion_changed(*stops)

    async def async_lower_fully(self, cbu: int) -> None:
        """Run all fitted motors down once to re-establish their reference."""
        self._starting_lower = self.motion.sides(cbu)
        try:
            await self._write(
                self.motion.full_lower_frames(cbu),
                full_lower=True,
                reason="lower fully",
            )
        finally:
            self._starting_lower = ()

    async def async_recall(
        self, cbu: int, times: dict[int, int] | dict[str, dict[int, int]]
    ) -> None:
        """Use saved upward run times as absolute targets on each physical side."""
        if "left" in times:
            profiles = {1: times["left"], 2: times["right"]}
        else:
            profiles = dict.fromkeys(self.motion.sides(cbu), times)
        try:
            frames = self.motion.recall_plan(profiles)
        except ValueError as err:
            raise ServiceValidationError(
                "Fully raise or lower each unknown section before recalling. "
                "If the selected bed is already flat, use Mark flat."
            ) from err
        if frames:
            await self._write(frames, reason="favourite")

    def _needs_stop(self, cbu: int, times: dict[int, int]) -> bool:
        """Separate incompatible frames with an acknowledged all-zero command."""
        # A new frame already contains zeroes for omitted channels.
        # Stop first on reversal, uncertain ownership or a possible native lift.
        return bool(
            (self._unconfirmed_stops | self._native_lift).intersection(
                self.motion.sides(cbu)
            )
        ) or any(
            ms * times.get(motor, 0) < 0
            and run.started + abs(ms) / 1000 > time.monotonic()
            for side in self.motion.sides(cbu)
            if (run := self._runs.get(side)) is not None
            for motor, ms in run.signed_ms.items()
        )

    async def _write(
        self,
        frames: dict[int, dict[int, int]],
        *,
        held: HeldControl | None = None,
        replan: Callable[[int], dict[int, dict[int, int]]] | None = None,
        full_lower: bool = False,
        reason: str = "movement",
        requested: float | None = None,
        guard: Callable[[], bool] | None = None,
        alarm_epoch: int | None = None,
    ) -> None:
        """Allow Stop behind in-flight writes, never queue a second movement."""
        # A takeover may already have sent the only Stop an endpoint needs.
        if requested is None:
            requested = time.monotonic()
        explicit_stop = reason == "explicit stop"
        if not explicit_stop and self.command_pending:
            raise HomeAssistantError("The module is handling another command")
        versions = self._stop_versions.copy()
        owners = self._alarm_versions.copy()

        def stale(cbu: int) -> bool:
            """Check cancellation again across each network round trip."""
            if explicit_stop:
                return False
            return (
                self._closed
                or (guard is not None and not guard())
                or not self._identity_ok
                or not self.last_update_success
                or any(
                    self._stop_versions[s] != versions[s]
                    for s in self.motion.sides(cbu)
                )
                or (
                    held is not None
                    and (
                        self._sending_hold is not held
                        or time.monotonic() >= held.renew_until
                    )
                )
            )

        async with self._command_lock:
            if (
                self._closed
                or not self._identity_ok
                or (not explicit_stop and not self.last_update_success)
            ):
                raise HomeAssistantError("The Connect module is unavailable")
            sending_movement = False
            update_alarm = alarm_epoch is not None or any(
                self.full_rise_active(side)
                for cbu in frames
                for side in self.motion.sides(cbu)
            )
            self._sending_hold = held
            try:
                for index, (cbu, times) in enumerate(frames.items()):
                    if stale(cbu):
                        continue
                    if guard is None:
                        for side in self.motion.sides(cbu):
                            self._cancel_rise(side, notify=True)
                    if index and replan is not None and cbu in self._runs:
                        # The second side can cross its requested target while
                        # the module is acknowledging the first side's request.
                        times = replan(cbu).get(cbu, {})
                    self._cancel_holds(cbu)
                    if not any(times.values()) and all(
                        self._last_stopped.get(side, 0) >= requested
                        and side not in self._runs
                        for side in self.motion.sides(cbu)
                    ):
                        continue
                    if any(times.values()) and self._needs_stop(cbu, times):
                        # A reversal never starts until the stop was acknowledged.
                        await self._send(cbu, {}, reason="before reversal")
                        if stale(cbu):
                            continue
                    if held:
                        remaining = int((held.deadline - time.monotonic()) * 1000)
                        if remaining < 1:
                            continue
                        times = {
                            m: max(-remaining, min(ms, remaining))
                            for m, ms in times.items()
                        }
                    sending_movement = any(times.values())
                    await self._send(
                        cbu,
                        times,
                        reason=reason,
                        use_full_duration=held is not None,
                        full_lower=full_lower,
                        alarm_epoch=alarm_epoch,
                    )
                    sending_movement = False
                    if held:
                        for side in self.motion.sides(cbu):
                            if self._stop_versions[side] == versions[side]:
                                self._held[side] = held
                            elif (
                                self._alarm_versions[side] == owners[side]
                                and side in self._runs
                            ):
                                # An outage or pending Stop superseded this press
                                # during the write. A release must still reach it.
                                self._held[side] = replace(held, renew_until=0)
            except (AupingError, asyncio.CancelledError) as err:
                affected = 0 if len(frames) > 1 else cbu
                remaining_sides = [
                    s
                    for s in self.motion.sides(affected)
                    if self._alarm_versions[s] == owners[s]
                ]
                if not remaining_sides:
                    if isinstance(err, asyncio.CancelledError):
                        raise
                    raise HomeAssistantError(str(err)) from err
                if len(remaining_sides) == 1:
                    affected = remaining_sides[0]
                # Preserve the original hardware deadline after a rejected Stop.
                # If a replacement move failed its result is unknown. Stop it once.
                self._unconfirmed_stops.update(self.motion.sides(affected))
                self._cancel_holds(affected)
                self.motion.invalidate(affected)
                if (
                    self._identity_ok
                    and (sending_movement or len(frames) > 1)
                    and not isinstance(err, AupingAuthError)
                ):
                    await self._best_effort_stop(affected)
                if isinstance(err, asyncio.CancelledError):
                    raise
                if isinstance(err, AupingAuthError):
                    self.entry.async_start_reauth(self.hass)
                raise HomeAssistantError(str(err)) from err
            finally:
                self._sending_hold = None
                self._schedule_stop()
                self._motion_changed(*frames, all_entities=update_alarm)

    def snooze_minutes(self, side: int) -> int:
        return self.entry.options.get(CONF_SNOOZE, {}).get(str(side), DEFAULT_SNOOZE)

    async def _read_alarm(self) -> None:
        if self._closed:
            raise HomeAssistantError("The Connect module is unloading")
        await self.async_refresh()
        if self._closed or not self._identity_ok or not self.last_update_success:
            raise HomeAssistantError(
                "Could not verify the module identity and alarm slots"
            )

    async def _program_alarm(self, cbu: int, alarm_utc: int) -> None:
        """Write once and reconcile the reported slots even if the reply was lost."""
        failure = None
        try:
            await self.client.set_alarm(cbu, alarm_utc)
        except AupingAuthError as err:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError("The module rejected its sharing code") from err
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        except AupingError as err:
            failure = err
        sides = self.motion.sides(cbu)
        for key in tuple(self._alarm_timers):
            if key[0] in sides:
                self._alarm_timers.pop(key).cancel()
        await self._read_alarm()
        if failure is not None:
            raise HomeAssistantError(
                "The alarm change was not acknowledged. Check the reported wake-up time"
            ) from failure
        if any(slot != alarm_utc for slot in self._alarm_slots(self.data, cbu)):
            raise HomeAssistantError(
                "The module did not confirm the requested alarm time. Check the reported wake-up time"
            )
        # Clearing an already consumed slot can end a session without changing
        # module data. A normal refresh then skips notifying entities.
        if any(side in self._due for side in sides):
            for side in sides:
                self._end_response(side)
            self.async_update_listeners()

    async def async_alarm(self, cbu: int, alarm_utc: int) -> None:
        """Serialize alarm edits separately so a slow write cannot block a motor Stop."""
        sides = self.motion.sides(cbu)
        for side in sides:
            self._alarm_edits[side] += 1
            self._cancel_rise(side, notify=True)
        try:
            async with self._alarm_lock:
                await self._read_alarm()
                await self._program_alarm(cbu, alarm_utc)
        finally:
            for side in sides:
                self._alarm_edits[side] -= 1

    async def _wait_for_alarm_motor(self) -> None:
        """Let an in-flight write finish before rechecking this alarm's ownership."""
        if self.command_pending:
            # The other side may be submitting a move or its final Stop. Do not
            # hold the motor lock across a configuration read or alarm write.
            async with self._command_lock:
                pass

    async def async_respond_alarm(self, side: int, *, snooze: bool) -> None:
        """Reserve just this side, even when both alarms have the same timestamp."""
        epoch = self.alarm_due(side)
        if epoch is None:
            raise ServiceValidationError("No recent alarm is due on this side")
        if side in self._responding or self._alarm_edits[side]:
            raise ServiceValidationError(
                "This side is already handling an alarm change"
            )
        self._responding.add(side)
        try:
            await self._respond_alarm(side, epoch, snooze)
        finally:
            self._responding.discard(side)

    async def _respond_alarm(self, side: int, epoch: int, snooze: bool) -> None:
        """Cancel the rise at press time, then serialize access to the shared module."""
        self._cancel_rise(side, notify=True)
        version = self._stop_versions[side]
        activity = self._activity[side]
        settings = wake_settings(self.entry.options, side)
        down = self.alarm_lower_frame(side)
        next_epoch = (
            int(time.time()) + self.snooze_minutes(side) * 60 if snooze else None
        )

        def current(*, rearmed: bool = False) -> bool:
            return (
                version == self._stop_versions[side]
                and activity == self._activity[side]
                and not self._alarm_edits[side]
                and (rearmed or self.alarm_due(side) == epoch)
                and down == self.alarm_lower_frame(side)
                and (not snooze or settings == wake_settings(self.entry.options, side))
                and not self._closed
            )

        async def check_unchanged(*, rearmed: bool = False) -> None:
            await self._wait_for_alarm_motor()
            if not current(rearmed=rearmed) or not self.stationary(
                side, allow_native=True
            ):
                raise ServiceValidationError(
                    "A newer command cancelled lowering. Check the wake-up time"
                )

        # A rise can already be on the wire when the button is pressed. Stop
        # only that exact run, before waiting for either side's alarm reads or
        # snooze writes. A timed Stop or newer move may have replaced it.
        await self._wait_for_alarm_motor()
        run = self._runs.get(side)
        if run and run.alarm_epoch == epoch and current():
            await self._write(
                {side: {}},
                reason="alarm response stop",
                guard=lambda: self._runs.get(side) is run and current(),
            )

        async with self._alarm_lock:
            # Stop, a manual move, an edit, or a new alarm may have superseded
            # this press while the first side's response was being verified.
            await check_unchanged()
            await self._read_alarm()
            await check_unchanged()
            if any(
                slot not in (0, epoch) for slot in self._alarm_slots(self.data, side)
            ):
                raise ServiceValidationError(
                    "The wake-up time changed or could not be verified"
                )
            if next_epoch is not None:
                await self._program_alarm(side, next_epoch)
                await check_unchanged(rearmed=True)
            # Use full calibrated strokes even when an estimate already reads
            # zero. Keep the motors in one frame so the last one owns the Stop.
            self._starting_lower = (side,)
            try:
                await self._write(
                    {side: down},
                    full_lower=True,
                    guard=lambda: current(rearmed=next_epoch is not None),
                    reason="alarm snooze" if snooze else "alarm dismiss",
                )
            finally:
                self._starting_lower = ()
