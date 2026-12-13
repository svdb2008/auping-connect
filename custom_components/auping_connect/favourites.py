"""Whole-side controls, reference positions and saved favourites."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

import probatio as vol
from homeassistant.auth.permissions.const import CAT_ENTITIES, POLICY_CONTROL
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service

from .const import DOMAIN, MAX_DURATION
from .coordinator import AupingCoordinator

if TYPE_CHECKING:
    from .cover import AupingCover

FAVOURITE_SLOTS = (1, 2, 3)
FAVOURITE_NAME_MAX = 32
FAVOURITE_ACTIONS = ("save_favourite", "recall_favourite")
SIDE_ACTIONS = ("lower_fully", "mark_flat", *FAVOURITE_ACTIONS)
SIDE_BUTTONS = {
    action if slot == 1 else f"{action}_{slot}": (action, slot)
    for action in SIDE_ACTIONS
    for slot in (FAVOURITE_SLOTS if action in FAVOURITE_ACTIONS else (1,))
}


def _validate_slot(value: object) -> int:
    """Reject invalid inputs, including booleans that compare equal to 1."""
    if type(value) is not int or value not in FAVOURITE_SLOTS:
        raise vol.Invalid("Choose favourite 1, 2 or 3")
    return value


def _slot_key(cbu: int, slot: int) -> str:
    """Keep the original per-target position keys for slot one."""
    return str(cbu) if slot == 1 else f"{cbu}_{slot}"


def _favourites(coordinator: AupingCoordinator) -> Mapping:
    """Return saved data only for the current physical configuration."""
    data = coordinator.entry.options.get("favourites")
    if isinstance(data, Mapping) and data.get("layout") == coordinator.layout:
        return data
    return {}


def _entries(coordinator: AupingCoordinator, field: str) -> Mapping:
    values = _favourites(coordinator).get(field)
    return values if isinstance(values, Mapping) else {}


@callback
def async_store_favourite(
    coordinator: AupingCoordinator, cbu: int, slot: int, value: str | dict
) -> None:
    """Save a name or position without changing any other slot or option."""
    field = "names" if isinstance(value, str) else "positions"
    data = {
        **_favourites(coordinator),
        "layout": dict(coordinator.layout),
        field: {**_entries(coordinator, field), _slot_key(cbu, slot): value},
    }
    entry = coordinator.entry
    coordinator.hass.config_entries.async_update_entry(
        entry, options={**entry.options, "favourites": data}
    )
    coordinator.async_update_listeners()


def favourite_name(coordinator: AupingCoordinator, cbu: int, slot: int) -> str:
    """Read the name independently of whether a position has been saved."""
    name = _entries(coordinator, "names").get(_slot_key(cbu, slot))
    if isinstance(name, str):
        name = name.strip()
        if 1 <= len(name) <= FAVOURITE_NAME_MAX and name.isprintable():
            return name
    return f"Favourite {slot}"


def _parse_profile(
    coordinator: AupingCoordinator, cbu: int, times: Mapping
) -> dict[int, int] | None:
    """Read one bounded motor profile, including old combined favourites."""
    motors = {
        motor
        for control in coordinator.controls
        if control.cbu == cbu and control.action == 1
        for motor in control.motors
    }
    if set(times) != {str(motor) for motor in motors}:
        # Older combined favourites stored only the common motors of a split
        # bed. At capture time all side-specific motors had to be flat.
        if cbu != 0:
            return None
        left, right = [
            {
                motor
                for control in coordinator.controls
                if control.cbu == side and control.action == 1
                for motor in control.motors
            }
            for side in (1, 2)
        ]
        if not left or not right or set(times) != {str(m) for m in left & right}:
            return None
    if any(type(ms) is not int or not 0 <= ms <= MAX_DURATION for ms in times.values()):
        return None
    return {motor: times.get(str(motor), 0) for motor in motors}


def saved_favourite(
    coordinator: AupingCoordinator, cbu: int, slot: int = 1
) -> dict[int, int] | dict[str, dict[int, int]] | None:
    """Combined favourites can have different calibrated times for the same pose."""
    times = _entries(coordinator, "positions").get(_slot_key(cbu, slot))
    if not isinstance(times, Mapping):
        return None
    if cbu == 0 and set(times) == {"left", "right"}:
        profiles = {}
        for side, label in ((1, "left"), (2, "right")):
            if not isinstance(times[label], Mapping):
                return None
            profile = _parse_profile(coordinator, side, times[label])
            if not profile:
                return None
            profiles[label] = profile
        # A motor fitted only on one side may be the only section lifted.
        return profiles if any(any(p.values()) for p in profiles.values()) else None
    profile = _parse_profile(coordinator, cbu, times)
    return profile if profile and any(profile.values()) else None


async def _check_permissions(cover: AupingCover, call: ServiceCall) -> None:
    """A whole-side action operates on every ganged section of that target."""
    if not call.context.user_id:
        return
    user = await call.hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context)
    if user.is_admin:
        return
    registry = er.async_get(call.hass)
    coordinator = cover.coordinator
    for control in coordinator.controls:
        if control.action != 1 or control.section == "all":
            continue
        if cover.cbu and control.cbu != cover.cbu:
            continue
        entity_id = registry.async_get_entity_id(
            Platform.COVER,
            DOMAIN,
            f"{coordinator.entry.unique_id}_{control.cbu}_{control.section}_cover",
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


@callback
def async_register_side_services(hass: HomeAssistant) -> None:
    """Register actions on one section cover, addressing its entire bed side."""

    async def handle(covers: list[AupingCover], call: ServiceCall) -> None:
        if len(covers) != 1:
            raise ServiceValidationError("Select exactly one bed section cover")
        cover = covers[0]
        await _check_permissions(cover, call)
        coordinator = cover.coordinator
        cbu = cover.cbu
        if not coordinator.stationary(cbu):
            raise ServiceValidationError("Wait until the bed has stopped")
        if call.service == "lower_fully":
            await coordinator.async_lower_fully(cbu)
            return

        if call.service == "mark_flat":
            coordinator.user_adjusted(cbu)
            coordinator.motion.mark_flat(cbu)
            coordinator.async_update_listeners()
            return

        slot = call.data["slot"]
        if call.service == "recall_favourite":
            times = saved_favourite(coordinator, cbu, slot)
            if times is None:
                raise ServiceValidationError(
                    f"Save favourite {slot} for this bed target first"
                )
            await coordinator.async_recall(cbu, times)
            return

        frames = coordinator.motion.favourite_frames(cbu)
        if frames is None:
            raise ServiceValidationError(
                "Establish a position for each section before saving. "
                "For Both, the shared sections must match on the two sides."
            )
        if not any(any(profile.values()) for profile in frames.values()):
            raise ServiceValidationError("Raise a section before saving a favourite")
        position = coordinator.motion.position(cbu)
        profile: dict[str, int] | dict[str, dict[str, int]]
        if position is not None:
            profile = {str(motor): ms for motor, ms in position.items()}
        else:
            profile = {
                label: {str(motor): ms for motor, ms in frames[side].items()}
                for side, label in ((1, "left"), (2, "right"))
            }
        async_store_favourite(coordinator, cbu, slot, profile)

    for action in SIDE_ACTIONS:
        schema = (
            {vol.Optional("slot", default=1): _validate_slot}
            if action in FAVOURITE_ACTIONS
            else {}
        )
        service.async_register_batched_platform_entity_service(
            hass,
            DOMAIN,
            action,
            entity_domain=Platform.COVER,
            schema=schema,
            func=handle,
        )
