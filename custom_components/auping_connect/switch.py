"""Opt in to a full rise after an unanswered alarm."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_targets
from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .wake_settings import (
    FULL_RISE,
    async_change_wake_setting,
    wake_attributes,
    wake_name,
    wake_settings,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose one switch per independently schedulable alarm."""
    coordinator = entry.runtime_data
    async_add_entities(
        FullRiseSwitch(coordinator, side) for side in alarm_targets(coordinator)
    )


class FullRiseSwitch(AupingEntity, SwitchEntity):
    """Allow automatic movement only after explicit calibration and opt-in."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:alarm-check"

    def __init__(self, coordinator: AupingCoordinator, side: int) -> None:
        super().__init__(coordinator)
        self.side = side
        self._attr_name = wake_name(side, FULL_RISE)
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{side}_alarm_{FULL_RISE}"
        self._attr_extra_state_attributes = wake_attributes(
            coordinator.entry.entry_id, side, FULL_RISE
        )

    @property
    def is_on(self) -> bool:
        return wake_settings(self.coordinator.entry.options, self.side)[FULL_RISE]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await async_change_wake_setting(
            self.coordinator, self.side, FULL_RISE, True, self._context
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await async_change_wake_setting(
            self.coordinator, self.side, FULL_RISE, False, self._context
        )
