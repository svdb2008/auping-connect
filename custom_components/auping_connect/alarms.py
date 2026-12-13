"""Device actions for the Connect module's one-time wake-up alarm."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import probatio as vol
from homeassistant.auth.permissions.const import CAT_ENTITIES, POLICY_CONTROL
from homeassistant.components.button import ButtonEntity
from homeassistant.const import CONF_DEVICE_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.util import dt as dt_util

from .api import MAX_ALARM_UTC
from .const import CONF_SECOND_BASE, CONF_SYNCHRONIZED, DOMAIN
from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .wake_settings import check_rise_permissions

_SIDES = {"bed": 0, "left": 1, "right": 2}


def alarm_targets(coordinator: AupingCoordinator) -> tuple[int, ...]:
    """Return the independently addressable wake-up controls for this bed."""
    layout = coordinator.entry.data
    if layout[CONF_SECOND_BASE] == "none" or layout[CONF_SYNCHRONIZED]:
        return (0,)
    return (1, 2)


def alarm_timestamp(value: int | None) -> datetime | None:
    """Convert a reported module slot to an aware timestamp."""
    if value is None or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


async def alarm_epoch(hass: HomeAssistant, requested: datetime) -> int:
    """Resolve local time in HA's zone, checking DST transitions explicitly."""
    # HA's datetime.set_value attaches the local ZoneInfo to naive input.
    # A numeric offset supplied by the caller already determines an instant.
    if requested.tzinfo is None or isinstance(requested.tzinfo, ZoneInfo):
        zone = requested.tzinfo or await dt_util.async_get_time_zone(
            hass.config.time_zone
        )
        if zone is None:
            raise ServiceValidationError("Home Assistant has an unknown time zone")
        localized = requested.replace(tzinfo=zone)
        round_trip = localized.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
        if round_trip != requested.replace(tzinfo=None):
            raise ServiceValidationError(
                "This local time does not exist due to a clock change"
            )
        if localized.utcoffset() != localized.replace(fold=1).utcoffset():
            raise ServiceValidationError(
                "This local time occurs twice. Supply a UTC offset"
            )
        requested = localized
    timestamp = int(requested.timestamp())
    if not int(dt_util.utcnow().timestamp()) < timestamp <= MAX_ALARM_UTC:
        raise ServiceValidationError(
            "Choose a future alarm through 2038-01-19 03:14:07 UTC"
        )
    return timestamp


class ClearAlarmButton(AupingEntity, ButtonEntity):
    """Clear the native module wake-up alarm for one target."""

    _attr_icon = "mdi:alarm-off"

    def __init__(self, coordinator: AupingCoordinator, cbu: int) -> None:
        super().__init__(coordinator)
        self._cbu = cbu
        self._attr_name = ("Clear alarm", "Clear left alarm", "Clear right alarm")[cbu]
        self._attr_unique_id = f"{coordinator.data.mac}_{cbu}_clear_alarm"

    async def async_press(self) -> None:
        await self.coordinator.async_alarm(self._cbu, 0)


class AlarmResponseButton(AupingEntity, ButtonEntity):
    """Lower the selected sections in response to a recent alarm."""

    def __init__(self, coordinator: AupingCoordinator, cbu: int, action: str) -> None:
        super().__init__(coordinator)
        self._cbu = cbu
        self._action = action
        side = ("", "left ", "right ")[cbu]
        self._attr_name = f"{action.capitalize()} {side}alarm"
        self._attr_unique_id = f"{coordinator.data.mac}_{cbu}_{action}_alarm"
        self._attr_icon = (
            "mdi:alarm-snooze" if action == "snooze" else "mdi:alarm-check"
        )

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "auping_module": self.coordinator.entry.entry_id,
            "cbu": self._cbu,
            "alarm_action": self._action,
            "due_utc": self.coordinator.alarm_due(self._cbu),
            "full_rise_at": self.coordinator.full_rise_at(self._cbu),
            "full_rise_active": self.coordinator.full_rise_active(self._cbu),
            "lower_target": self.coordinator.alarm_lower_target(self._cbu),
            "lower_times_ms": {
                str(motor): -ms
                for motor, ms in self.coordinator.alarm_lower_frame(self._cbu).items()
            },
            "snooze_minutes": self.coordinator.snooze_minutes(self._cbu),
        }

    async def async_press(self) -> None:
        """Check every affected cover and, for Snooze, the replacement wake-up."""
        if self._context and self._context.user_id:
            user = await self.hass.auth.async_get_user(self._context.user_id)
            if user is None:
                raise UnknownUser(context=self._context)
            if not user.is_admin:
                check_rise_permissions(
                    self.coordinator,
                    self._cbu,
                    user,
                    self._context,
                    self.coordinator.alarm_lower_target(self._cbu),
                )
                if self._action == "snooze":
                    entity_id = er.async_get(self.hass).async_get_entity_id(
                        Platform.DATETIME,
                        DOMAIN,
                        f"{self.coordinator.entry.unique_id}_{self._cbu}_wake_up_time",
                    )
                    if not entity_id or not user.permissions.check_entity(
                        entity_id, POLICY_CONTROL
                    ):
                        raise Unauthorized(
                            context=self._context,
                            entity_id=entity_id,
                            perm_category=CAT_ENTITIES,
                            permission=POLICY_CONTROL,
                        )
        await self.coordinator.async_respond_alarm(
            self._cbu, snooze=self._action == "snooze"
        )


def alarm_buttons(coordinator: AupingCoordinator) -> list[ButtonEntity]:
    """Provide alarm controls for each independently schedulable side."""
    buttons: list[ButtonEntity] = []
    for cbu in alarm_targets(coordinator):
        buttons.append(ClearAlarmButton(coordinator, cbu))
        buttons.extend(
            AlarmResponseButton(coordinator, cbu, action)
            for action in ("snooze", "dismiss")
        )
    return buttons


@callback
def async_register_alarm_services(hass: HomeAssistant) -> None:
    """Register native set and clear operations for one selected module."""
    fields = {
        vol.Required(CONF_DEVICE_ID): cv.string,
        vol.Optional("side", default="bed"): vol.In(_SIDES),
    }

    async def change_alarm(call: ServiceCall) -> None:
        _, entry = service.async_get_device_and_config_entry(
            hass, DOMAIN, call.data[CONF_DEVICE_ID], include_child_devices=False
        )
        side = call.data["side"]
        if side != "bed" and (
            entry.data[CONF_SECOND_BASE] == "none" or entry.data[CONF_SYNCHRONIZED]
        ):
            raise ServiceValidationError(
                "Select the whole bed for a single or synchronized mattress"
            )
        cbu = _SIDES[side]
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is None:
                raise UnknownUser(context=call.context)
            if not user.is_admin:
                # Whole-bed actions on a split bed change both independent slots.
                targets = (cbu,) if cbu else alarm_targets(entry.runtime_data)
                platform, suffix = (
                    (Platform.DATETIME, "wake_up_time")
                    if call.service == "set_alarm"
                    else (Platform.BUTTON, "clear_alarm")
                )
                registry = er.async_get(hass)
                for target in targets:
                    if call.service == "set_alarm":
                        check_rise_permissions(
                            entry.runtime_data, target, user, call.context
                        )
                    entity_id = registry.async_get_entity_id(
                        platform, DOMAIN, f"{entry.unique_id}_{target}_{suffix}"
                    )
                    if not entity_id or not user.permissions.check_entity(
                        entity_id, POLICY_CONTROL
                    ):
                        raise Unauthorized(
                            context=call.context,
                            entity_id=entity_id,
                            perm_category=CAT_ENTITIES,
                            permission=POLICY_CONTROL,
                        )
        alarm_utc = 0
        if call.service == "set_alarm":
            alarm_utc = await alarm_epoch(hass, call.data["time"])
        await entry.runtime_data.async_alarm(cbu, alarm_utc)

    hass.services.async_register(
        DOMAIN,
        "set_alarm",
        change_alarm,
        schema=vol.Schema({**fields, vol.Required("time"): cv.datetime}),
    )
    hass.services.async_register(
        DOMAIN, "clear_alarm", change_alarm, schema=vol.Schema(fields)
    )
