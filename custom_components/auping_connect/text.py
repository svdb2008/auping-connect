"""Editable names for the saved positions of each bed target."""

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .favourites import (
    FAVOURITE_NAME_MAX,
    FAVOURITE_SLOTS,
    async_store_favourite,
    favourite_name,
)
from .layout import Control

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create one editable name per favourite, even before the first capture."""
    coordinator = entry.runtime_data
    async_add_entities(
        AupingFavouriteName(coordinator, stop, slot)
        for stop in coordinator.controls
        if stop.action == 0
        for slot in FAVOURITE_SLOTS
    )


class AupingFavouriteName(AupingEntity, TextEntity):
    """An editable label independent of the slot's motor times."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:star-outline"
    _attr_native_min = 1
    _attr_native_max = FAVOURITE_NAME_MAX

    def __init__(
        self, coordinator: AupingCoordinator, stop: Control, slot: int
    ) -> None:
        super().__init__(coordinator)
        self.cbu = stop.cbu
        self.slot = slot
        side = stop.label.lower().removesuffix("stop")
        self._attr_name = f"{side}favourite {slot} name".capitalize()
        self._attr_unique_id = (
            f"{coordinator.entry.unique_id}_{self.cbu}_favourite_{slot}_name"
        )
        self._attr_extra_state_attributes = {
            "auping_module": coordinator.entry.entry_id,
            "cbu": self.cbu,
            "favourite_slot": slot,
        }

    @property
    def native_value(self) -> str:
        """Return the saved label or a numbered default."""
        return favourite_name(self.coordinator, self.cbu, self.slot)

    async def async_set_value(self, value: str) -> None:
        """Rename this slot without moving the bed or saving a new position."""
        name = value.strip()
        if not 1 <= len(name) <= FAVOURITE_NAME_MAX or not name.isprintable():
            raise ServiceValidationError(
                f"Enter a favourite name of 1 to {FAVOURITE_NAME_MAX} printable characters"
            )
        async_store_favourite(self.coordinator, self.cbu, self.slot, name)
