"""Editable one-time wake-up times stored by the separate Connect module."""

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import UnknownUser
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_epoch, alarm_targets, alarm_timestamp
from .const import CONF_SECOND_BASE
from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .wake_settings import check_rise_permissions

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose one editable date and time for each independently settable alarm."""
    coordinator = entry.runtime_data
    async_add_entities(
        WakeUpTime(coordinator, cbu) for cbu in alarm_targets(coordinator)
    )


class WakeUpTime(AupingEntity, DateTimeEntity):
    """Read the stored wake-up time and write changes to the addressed bed."""

    _attr_icon = "mdi:alarm"

    def __init__(self, coordinator: AupingCoordinator, cbu: int) -> None:
        super().__init__(coordinator)
        self._cbu = cbu
        self._attr_unique_id = f"{coordinator.data.mac}_{cbu}_wake_up_time"
        self._attr_name = ("Wake-up time", "Left wake-up time", "Right wake-up time")[
            cbu
        ]

    @property
    def native_value(self) -> datetime | None:
        """Report module readback, including an empty or inconsistent alarm."""
        config = self.coordinator.data
        if self._cbu == 2:
            return alarm_timestamp(config.alarm_b_utc)
        if (
            self._cbu == 0
            and self.coordinator.entry.data[CONF_SECOND_BASE] != "none"
            and config.alarm_b_utc is not None
            and config.alarm_a_utc != config.alarm_b_utc
        ):
            return None
        return alarm_timestamp(config.alarm_a_utc)

    async def async_set_value(self, value: datetime) -> None:
        if self._context and self._context.user_id:
            user = await self.hass.auth.async_get_user(self._context.user_id)
            if user is None:
                raise UnknownUser(context=self._context)
            check_rise_permissions(self.coordinator, self._cbu, user, self._context)
        await self.coordinator.async_alarm(
            self._cbu, await alarm_epoch(self.hass, value)
        )
