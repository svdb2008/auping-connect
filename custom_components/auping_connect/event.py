"""Notify Home Assistant when a scheduled Connect alarm is due."""

from typing import ClassVar

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_targets
from .coordinator import AupingCoordinator
from .entity import AupingEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose one due event for each independently addressable wake-up alarm."""
    coordinator = entry.runtime_data
    async_add_entities(
        AlarmDueEvent(coordinator, cbu) for cbu in alarm_targets(coordinator)
    )


class AlarmDueEvent(AupingEntity, EventEntity):
    """Publish the occurrence of a scheduled time on the Home Assistant clock."""

    _attr_event_types: ClassVar[list[str]] = ["alarm_due"]
    _attr_icon = "mdi:alarm-check"

    def __init__(self, coordinator: AupingCoordinator, cbu: int) -> None:
        super().__init__(coordinator)
        self._cbu = cbu
        self._attr_name = ("Alarm due", "Left alarm due", "Right alarm due")[cbu]
        self._attr_unique_id = f"{coordinator.data.mac}_{cbu}_alarm_due"

    @property
    def available(self) -> bool:
        """The last local due event stays readable while the module is offline."""
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_listen_alarm(self._cbu, self._alarm_due)
        )

    @callback
    def _alarm_due(self, epoch: int) -> None:
        self._trigger_event(
            "alarm_due",
            {"scheduled_utc": epoch, "side": ("bed", "left", "right")[self._cbu]},
        )
        self.async_write_ha_state()
