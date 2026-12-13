"""Scheduled wake-up times reported by the separate Connect module."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_timestamp
from .api import ModuleConfig
from .const import CONF_SECOND_BASE
from .entity import AupingEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Keep the layout's slots available even if the first read was incomplete."""
    slots = ("a",) if entry.data[CONF_SECOND_BASE] == "none" else ("a", "b")
    async_add_entities(AupingAlarmSensor(entry, slot) for slot in slots)


class AupingAlarmSensor(AupingEntity, SensorEntity):
    """Read the UTC instant stored in one module alarm slot."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry: ConfigEntry, slot: str) -> None:
        super().__init__(entry.runtime_data)
        self._slot = slot
        self._attr_unique_id = f"{entry.unique_id}_alarm_{slot}"
        self._attr_name = f"Alarm {slot.upper()}"

    @property
    def native_value(self) -> datetime | None:
        """Return the next wake-up time when the slot contains an alarm."""
        config: ModuleConfig = self.coordinator.data
        value = config.alarm_a_utc if self._slot == "a" else config.alarm_b_utc
        return alarm_timestamp(value)
