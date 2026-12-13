"""Home Assistant integration for the standalone Auping Connect module."""

from __future__ import annotations

from typing import TYPE_CHECKING

import probatio as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_HOST, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .alarms import alarm_targets, async_register_alarm_services
from .api import AupingClient
from .calibration import fitted_motors
from .const import CONF_DURATION, CONF_SECOND_BASE, DOMAIN, MAX_DURATION
from .coordinator import AupingCoordinator
from .favourites import FAVOURITE_SLOTS, SIDE_BUTTONS, async_register_side_services
from .frontend import async_setup_card

if TYPE_CHECKING:
    from .button import AupingButton
    from .cover import AupingCover

PLATFORMS = [
    Platform.BUTTON,
    Platform.COVER,
    Platform.SENSOR,
    Platform.DATETIME,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TEXT,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register dashboard controls and automation actions once per installation."""
    await async_setup_card(hass)

    async def hold(covers: list[AupingCover], call: ServiceCall) -> None:
        if len(covers) != 1:
            raise ServiceValidationError("Select exactly one bed section")
        cover = covers[0]
        control = cover.up if call.data["direction"] == "up" else cover.down
        await cover.coordinator.async_hold(
            control, call.data["token"], call.data["renew"]
        )

    service.async_register_batched_platform_entity_service(
        hass,
        DOMAIN,
        "hold",
        entity_domain=Platform.COVER,
        schema={
            vol.Required("direction"): vol.In(("up", "down")),
            vol.Required("token"): vol.All(str, vol.Length(min=1, max=64)),
            vol.Optional("renew", default=False): bool,
        },
        func=hold,
    )

    async def release(covers: list[AupingCover], call: ServiceCall) -> None:
        if len(covers) != 1:
            raise ServiceValidationError("Select exactly one bed section")
        cover = covers[0]
        await cover.coordinator.async_release(cover.up, call.data["token"])

    service.async_register_batched_platform_entity_service(
        hass,
        DOMAIN,
        "release",
        entity_domain=Platform.COVER,
        schema={vol.Required("token"): vol.All(str, vol.Length(min=1, max=64))},
        func=release,
    )

    async def move_for(buttons: list[AupingButton], call: ServiceCall) -> None:
        if (
            len(buttons) != 1
            or not getattr(buttons[0], "control", None)
            or not buttons[0].control.action
        ):
            raise ServiceValidationError("Select exactly one raise or lower button")
        if type(call.data[CONF_DURATION]) is not int:
            raise ServiceValidationError("Enter a whole number of milliseconds")
        button = buttons[0]
        await button.coordinator.async_command(button.control, call.data[CONF_DURATION])

    service.async_register_batched_platform_entity_service(
        hass,
        DOMAIN,
        "move_for",
        entity_domain=Platform.BUTTON,
        schema={
            vol.Required(CONF_DURATION): vol.All(
                int, vol.Range(min=1, max=MAX_DURATION)
            )
        },
        func=move_for,
    )
    async_register_alarm_services(hass)
    async_register_side_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry[AupingCoordinator]
) -> bool:
    """Identify the module before making any controls available."""
    client = AupingClient(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_API_KEY]
    )
    coordinator = AupingCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # Remove obsolete controls after the user changes the physical layout.
    current_buttons = {
        f"{entry.unique_id}_{control.unique_id_suffix}"
        for control in coordinator.controls
    }
    sides = {control.cbu for control in coordinator.controls}
    if {1, 2} <= sides:
        current_buttons.update(
            f"{entry.unique_id}_{action}"
            for action in ("sync_right_to_left", "sync_left_to_right")
        )
    alarm_sides = alarm_targets(coordinator)
    current_buttons.update(
        f"{entry.unique_id}_{side}_{suffix}"
        for side in sides
        for suffix in SIDE_BUTTONS
    )
    current_buttons.update(
        f"{entry.unique_id}_{side}_{action}_alarm"
        for side in alarm_sides
        for action in ("clear", "snooze", "dismiss")
    )
    current_dates = {f"{entry.unique_id}_{side}_wake_up_time" for side in alarm_sides}
    current_events = {f"{entry.unique_id}_{side}_alarm_due" for side in alarm_sides}
    current_covers = {
        f"{entry.unique_id}_{control.cbu}_{control.section}_cover"
        for control in coordinator.controls
        if control.action == 1
    }
    current_numbers = {
        f"{uid.removesuffix('_cover')}_position" for uid in current_covers
    }
    current_numbers.update(
        f"{entry.unique_id}_{side}_snooze_minutes" for side in alarm_sides
    )
    current_numbers.update(
        f"{entry.unique_id}_{side}_{motor}_{key}_seconds"
        for side, motor in fitted_motors(coordinator.controls)
        for key in ("up", "down", "delay")
    )
    current_numbers.update(
        f"{entry.unique_id}_{side}_alarm_{key}"
        for side in alarm_sides
        for key in ("lift_time", "rise_delay")
    )
    expected_ids = {
        Platform.TEXT: {
            f"{entry.unique_id}_{side}_favourite_{slot}_name"
            for side in sides
            for slot in FAVOURITE_SLOTS
        },
        Platform.SELECT: {
            f"{entry.unique_id}_{side}_alarm_rise_target" for side in alarm_sides
        },
        Platform.SWITCH: {
            f"{entry.unique_id}_{side}_alarm_full_rise" for side in alarm_sides
        },
        Platform.BUTTON: current_buttons,
        Platform.COVER: current_covers,
        Platform.EVENT: current_events,
        Platform.DATETIME: current_dates,
        Platform.NUMBER: current_numbers,
    }
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.platform != DOMAIN:
            continue
        if (
            entity.domain in expected_ids
            and entity.unique_id not in expected_ids[entity.domain]
        ) or (
            entity.domain == Platform.SENSOR
            and entry.data[CONF_SECOND_BASE] == "none"
            and entity.unique_id == f"{entry.unique_id}_alarm_b"
        ):
            registry.async_remove(entity.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ConfigEntry[AupingCoordinator]
) -> bool:
    """Unload platforms and their shared coordinator listeners."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop_before_unload()
    return True
