"""Common Auping device information."""

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AupingCoordinator


class AupingEntity(CoordinatorEntity[AupingCoordinator]):
    """An entity belonging to the external Connect module."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AupingCoordinator) -> None:
        super().__init__(coordinator)
        config = coordinator.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, config.mac)},
            connections={(CONNECTION_NETWORK_MAC, config.mac)},
            manufacturer="Auping",
            name=config.name,
            model="Standalone Connect module",
            sw_version=config.firmware,
        )


class AupingMotionEntity(AupingEntity):
    """Receive both normal module updates and position updates for this target."""

    def __init__(self, coordinator: AupingCoordinator, cbu: int) -> None:
        super().__init__(coordinator)
        self.cbu = cbu

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_listen_motion(self.cbu, self.async_write_ha_state)
        )
