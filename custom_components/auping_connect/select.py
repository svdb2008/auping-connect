"""Choose which sections move after an unanswered alarm."""

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_targets
from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .wake_settings import (
    ALL_SECTIONS,
    BACKREST,
    RISE_TARGET,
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
    """Expose one target selection per independently schedulable alarm."""
    coordinator = entry.runtime_data
    async_add_entities(
        FullRiseTarget(coordinator, side) for side in alarm_targets(coordinator)
    )


class FullRiseTarget(AupingEntity, SelectEntity):
    """Choose the backrest alone or all fitted sections on the alarm side."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:bed"

    def __init__(self, coordinator: AupingCoordinator, side: int) -> None:
        super().__init__(coordinator)
        self.side = side
        self._attr_options = [BACKREST, ALL_SECTIONS]
        self._attr_name = wake_name(side, RISE_TARGET)
        self._attr_unique_id = (
            f"{coordinator.entry.unique_id}_{side}_alarm_{RISE_TARGET}"
        )
        self._attr_extra_state_attributes = wake_attributes(
            coordinator.entry.entry_id, side, RISE_TARGET
        )

    @property
    def current_option(self) -> str:
        return wake_settings(self.coordinator.entry.options, self.side)[RISE_TARGET]

    async def async_select_option(self, option: str) -> None:
        await async_change_wake_setting(
            self.coordinator, self.side, RISE_TARGET, option, self._context
        )
