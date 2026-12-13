"""Per-alarm calibration and opt-in movement after an unanswered wake-up."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, TypedDict

from homeassistant.auth.permissions.const import CAT_ENTITIES, POLICY_CONTROL
from homeassistant.const import Platform
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, MAX_DURATION

if TYPE_CHECKING:
    from homeassistant.auth.models import User
    from homeassistant.core import Context

    from .coordinator import AupingCoordinator

CONF_ALARM_SETTINGS = "alarm_settings"
LIFT_TIME: Final = "lift_time"
RISE_DELAY: Final = "rise_delay"
FULL_RISE: Final = "full_rise"
RISE_TARGET: Final = "rise_target"
BACKREST = "Backrest"
ALL_SECTIONS = "All sections"
MAX_LIFT_TIME = MAX_DURATION / 1000
MAX_RISE_DELAY = 1800
STEP = 0.1
_NAMES = {
    LIFT_TIME: "Native alarm lift time",
    RISE_DELAY: "Full rise delay",
    FULL_RISE: "Full rise if unanswered",
    RISE_TARGET: "Full rise target",
}


class WakeSettings(TypedDict):
    """Effective settings for one independently addressable alarm."""

    lift_time: float
    rise_delay: float
    full_rise: bool
    rise_target: str


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _seconds(value: Any, minimum: float, maximum: float) -> bool:
    return (
        type(value) in (float, int)
        and minimum <= value <= maximum
        and value == round(value, 1)
    )


def wake_settings(options: Mapping[str, Any], side: int) -> WakeSettings:
    """Read settings without enabling movement from invalid or missing calibration."""
    raw = _mapping(_mapping(options.get(CONF_ALARM_SETTINGS)).get(str(side)))
    lift = raw.get(LIFT_TIME, 0)
    delay = raw.get(RISE_DELAY, 300)
    target = raw.get(RISE_TARGET, BACKREST)
    if not _seconds(lift, 0, MAX_LIFT_TIME):
        lift = 0
    valid_delay = _seconds(delay, max(lift, STEP), MAX_RISE_DELAY)
    valid_target = target in (BACKREST, ALL_SECTIONS)
    return {
        LIFT_TIME: float(lift),
        RISE_DELAY: float(delay) if valid_delay else 300.0,
        FULL_RISE: raw.get(FULL_RISE) is True
        and lift > 0
        and valid_delay
        and valid_target,
        RISE_TARGET: target if valid_target else BACKREST,
    }


def wake_options(
    options: Mapping[str, Any], side: int, key: str, value: float | bool | str
) -> dict[str, Any]:
    """Validate an edit and return a fresh options tree, preserving other settings."""
    settings = wake_settings(options, side)
    if key == LIFT_TIME:
        if not _seconds(value, 0, MAX_LIFT_TIME):
            raise ServiceValidationError(
                f"Enter a lift time between 0 and {MAX_LIFT_TIME:g} seconds in tenths"
            )
        settings[LIFT_TIME] = float(value)
        settings[RISE_DELAY] = max(settings[RISE_DELAY], settings[LIFT_TIME])
        if value == 0:
            settings[FULL_RISE] = False
    elif key == RISE_DELAY:
        minimum = max(settings[LIFT_TIME], STEP)
        if not _seconds(value, minimum, MAX_RISE_DELAY):
            raise ServiceValidationError(
                f"Enter a delay between {minimum:g} and {MAX_RISE_DELAY} seconds in tenths"
            )
        settings[RISE_DELAY] = float(value)
    elif key == FULL_RISE and isinstance(value, bool):
        if value and not settings[LIFT_TIME]:
            raise ServiceValidationError(
                "Set the native alarm lift time before enabling full rise"
            )
        settings[FULL_RISE] = value
    elif key == RISE_TARGET and value in (BACKREST, ALL_SECTIONS):
        settings[RISE_TARGET] = str(value)
    else:
        raise ServiceValidationError("Invalid alarm setting or value")
    alarms = _mapping(options.get(CONF_ALARM_SETTINGS))
    updated = {**_mapping(alarms.get(str(side))), **settings}
    return {**options, CONF_ALARM_SETTINGS: {**alarms, str(side): updated}}


def wake_name(side: int, key: str) -> str:
    """Label settings consistently with the alarm's physical side."""
    return (("", "Left ", "Right ")[side] + _NAMES[key]).capitalize()


def wake_attributes(entry_id: str, side: int, key: str) -> dict[str, str | int]:
    """Identify a control to the card even when its entity ID is customized."""
    return {"auping_module": entry_id, "cbu": side, "alarm_setting": key}


def check_rise_permissions(
    coordinator: AupingCoordinator,
    side: int,
    user: User,
    context: Context,
    target: str | None = None,
) -> None:
    """Require rights to move each affected cover when arming an automatic rise."""
    if user.is_admin:
        return
    if target is None:
        settings = wake_settings(coordinator.entry.options, side)
        if not settings[FULL_RISE]:
            return
        target = settings[RISE_TARGET]
    registry = er.async_get(coordinator.hass)
    for control in coordinator.controls:
        if control.cbu != side or control.action != 1 or control.section == "all":
            continue
        if target == BACKREST and control.section != "back":
            continue
        entity_id = registry.async_get_entity_id(
            Platform.COVER,
            DOMAIN,
            f"{coordinator.entry.unique_id}_{side}_{control.section}_cover",
        )
        if not entity_id or not user.permissions.check_entity(
            entity_id, POLICY_CONTROL
        ):
            raise Unauthorized(
                context=context,
                entity_id=entity_id,
                perm_category=CAT_ENTITIES,
                permission=POLICY_CONTROL,
            )


async def async_change_wake_setting(
    coordinator: AupingCoordinator,
    side: int,
    key: str,
    value: float | bool | str,
    context: Context | None,
) -> None:
    """Check user permissions against the proposed target before applying edits."""
    if context and context.user_id:
        user = await coordinator.hass.auth.async_get_user(context.user_id)
        if user is None:
            raise UnknownUser(context=context)
        proposed = wake_options(coordinator.entry.options, side, key, value)
        settings = wake_settings(proposed, side)
        if settings[FULL_RISE]:
            check_rise_permissions(
                coordinator, side, user, context, settings[RISE_TARGET]
            )
    await coordinator.async_set_wake_setting(side, key, value)
