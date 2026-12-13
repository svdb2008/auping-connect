"""Editable bed section positions and calibration times."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_targets
from .calibration import fitted_motors, timing
from .const import CONF_SNOOZE, MAX_DURATION
from .coordinator import AupingCoordinator
from .entity import AupingEntity, AupingMotionEntity
from .layout import Control
from .wake_settings import (
    LIFT_TIME,
    MAX_LIFT_TIME,
    MAX_RISE_DELAY,
    RISE_DELAY,
    STEP,
    async_change_wake_setting,
    wake_attributes,
    wake_name,
    wake_settings,
)

PARALLEL_UPDATES = 0

_TIMINGS = {
    "up": (0, "total raise time"),
    "down": (1, "full lower time"),
    "delay": (2, "upward start delay"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose a position for each cover and timings for each fitted motor."""
    coordinator = entry.runtime_data
    targets = [up for up in coordinator.controls if up.action == 1]
    motors = {(up.cbu, up.motors[0]): up for up in targets if up.section != "all"}
    positions = [AupingPositionNumber(coordinator, up) for up in targets]
    settings = [
        AupingTimingNumber(coordinator, motors[side, motor], key)
        for side, motor in fitted_motors(coordinator.controls)
        for key in _TIMINGS
    ]
    alarm_numbers: list[NumberEntity] = []
    for side in alarm_targets(coordinator):
        alarm_numbers.append(SnoozeDuration(coordinator, side))
        alarm_numbers.extend(
            WakeTimeNumber(coordinator, side, key) for key in (LIFT_TIME, RISE_DELAY)
        )
    async_add_entities([*positions, *settings, *alarm_numbers])


class WakeTimeNumber(AupingEntity, NumberEntity):
    """Set native lift calibration and the total response window in seconds."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:timer-outline"
    _attr_mode = NumberMode.BOX
    _attr_native_step = STEP
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator: AupingCoordinator, side: int, key: str) -> None:
        super().__init__(coordinator)
        self.side = side
        self.key = key
        self._attr_name = wake_name(side, key)
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{side}_alarm_{key}"
        self._attr_native_max_value = (
            MAX_LIFT_TIME if key == LIFT_TIME else MAX_RISE_DELAY
        )
        self._attr_extra_state_attributes = wake_attributes(
            coordinator.entry.entry_id, side, key
        )

    @property
    def native_min_value(self) -> float:
        """The response window must cover the module's own lift."""
        if self.key == LIFT_TIME:
            return 0.0
        return max(
            STEP, wake_settings(self.coordinator.entry.options, self.side)[LIFT_TIME]
        )

    @property
    def native_value(self) -> float:
        settings = wake_settings(self.coordinator.entry.options, self.side)
        return settings[LIFT_TIME] if self.key == LIFT_TIME else settings[RISE_DELAY]

    async def async_set_native_value(self, value: float) -> None:
        await async_change_wake_setting(
            self.coordinator, self.side, self.key, value, self._context
        )


class SnoozeDuration(AupingEntity, NumberEntity):
    """Minutes until the next hardware wake-up after an explicit snooze."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:alarm-snooze"
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1
    _attr_native_max_value = 60
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, coordinator: AupingCoordinator, side: int) -> None:
        super().__init__(coordinator)
        self.side = side
        self._attr_name = (
            "Snooze duration",
            "Left snooze duration",
            "Right snooze duration",
        )[side]
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{side}_snooze_minutes"
        self._attr_extra_state_attributes = {
            "auping_module": coordinator.entry.entry_id,
            "cbu": side,
            "alarm_setting": "snooze_minutes",
        }

    @property
    def native_value(self) -> int:
        return self.coordinator.snooze_minutes(self.side)

    async def async_set_native_value(self, value: float) -> None:
        if not (1 <= value <= 60 and value.is_integer()):
            raise ServiceValidationError(
                "Enter a whole number of minutes between 1 and 60"
            )
        entry = self.coordinator.entry
        settings = {**entry.options.get(CONF_SNOOZE, {}), str(self.side): int(value)}
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_SNOOZE: settings}
        )
        self.coordinator.async_update_listeners()


def _section_name(up: Control) -> str:
    """Keep side and section labels consistent with the corresponding cover."""
    return up.label.lower().replace("raise ", "", 1).capitalize()


class AupingPositionNumber(AupingMotionEntity, NumberEntity):
    """Read and set a section's estimated percentage with one slider."""

    _attr_assumed_state = True
    _attr_icon = "mdi:bed"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: AupingCoordinator, up: Control) -> None:
        super().__init__(coordinator, up.cbu)
        self.up = up
        self._attr_name = f"{_section_name(up)} position"
        self._attr_unique_id = (
            f"{coordinator.entry.unique_id}_{up.cbu}_{up.section}_position"
        )

    @property
    def native_value(self) -> int | None:
        """Return the same estimate as this section's cover."""
        return self.coordinator.motion.percent(self.up.cbu, self.up.motors)

    async def async_set_native_value(self, value: float) -> None:
        """Move the selected section or group to a whole-number percentage."""
        if not value.is_integer():
            raise ServiceValidationError("Enter a whole-number percentage")
        await self.coordinator.async_set_position(self.up, int(value))


class AupingTimingNumber(AupingEntity, NumberEntity):
    """Edit a physical section's timing in the device Configuration panel."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:timer-outline"
    _attr_mode = NumberMode.BOX
    _attr_native_max_value = MAX_DURATION / 1000
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(
        self, coordinator: AupingCoordinator, control: Control, key: str
    ) -> None:
        super().__init__(coordinator)
        self.side = control.cbu
        self.motor = control.motors[0]
        self.key = key
        self.index, label = _TIMINGS[key]
        self._attr_name = f"{_section_name(control)} {label}"
        self._attr_unique_id = (
            f"{coordinator.entry.unique_id}_{self.side}_{self.motor}_{key}_seconds"
        )
        self._attr_native_min_value = 0.0 if key == "delay" else 0.1
        self._attr_extra_state_attributes = {
            "auping_module": coordinator.entry.entry_id,
            "cbu": self.side,
            "motor": self.motor,
            "timing_key": key,
        }

    @property
    def native_value(self) -> float:
        """Return the effective setting, including shared values from older entries."""
        values = timing(self.coordinator.entry.options, self.side, self.motor)
        return values[self.index] / 1000

    async def async_set_native_value(self, value: float) -> None:
        """Apply the local calibration to this motor without commanding movement."""
        await self.coordinator.async_set_timing(self.side, self.motor, self.key, value)
