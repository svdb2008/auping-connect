"""Momentary controls for the sections and sides fitted to the bed."""

from homeassistant.auth.permissions.const import (
    CAT_ENTITIES,
    POLICY_CONTROL,
    POLICY_READ,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alarms import alarm_buttons
from .const import CONF_DURATION, DOMAIN
from .coordinator import AupingCoordinator
from .entity import AupingEntity
from .favourites import FAVOURITE_ACTIONS, SIDE_BUTTONS
from .layout import Control

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    buttons = [AupingButton(coordinator, control) for control in coordinator.controls]
    side_buttons = [
        AupingSideButton(coordinator, control, suffix)
        for control in coordinator.controls
        if control.action == 0
        for suffix in SIDE_BUTTONS
    ]
    shared = tuple(coordinator.motion.shared)
    sync = (
        [AupingSyncButton(coordinator, target, shared) for target in (2, 1)]
        if shared
        else []
    )
    async_add_entities([*buttons, *side_buttons, *sync, *alarm_buttons(coordinator)])


class AupingButton(AupingEntity, ButtonEntity):
    """Send one hardware-timed command when pressed."""

    def __init__(self, coordinator: AupingCoordinator, control: Control) -> None:
        super().__init__(coordinator)
        self.control = control
        self._attr_name = control.label
        self._attr_unique_id = f"{coordinator.data.mac}_{control.unique_id_suffix}"
        self._attr_icon = {0: "mdi:stop", 1: "mdi:arrow-up", 2: "mdi:arrow-down"}[
            control.action
        ]

    async def async_press(self) -> None:
        duration = (
            self.coordinator.entry.data[CONF_DURATION] if self.control.action else 0
        )
        await self.coordinator.async_command(self.control, duration)


class AupingSideButton(AupingEntity, ButtonEntity):
    """Run the corresponding whole-side action as the button's caller."""

    control = None

    def __init__(
        self, coordinator: AupingCoordinator, stop: Control, suffix: str
    ) -> None:
        super().__init__(coordinator)
        self.cbu = stop.cbu
        self.action, self.slot = SIDE_BUTTONS[suffix]
        side = stop.label.lower().removesuffix("stop")
        self._attr_name = (side + suffix.replace("_", " ")).capitalize()
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{self.cbu}_{suffix}"
        self._attr_icon = {
            "lower_fully": "mdi:arrow-collapse-down",
            "mark_flat": "mdi:bed-empty",
            "save_favourite": "mdi:star-plus-outline",
            "recall_favourite": "mdi:star",
        }[self.action]
        if self.action in FAVOURITE_ACTIONS:
            self._attr_extra_state_attributes = {
                "auping_module": coordinator.entry.entry_id,
                "cbu": self.cbu,
                "favourite_slot": self.slot,
            }

    async def async_press(self) -> None:
        registry = er.async_get(self.hass)
        for up in self.coordinator.controls:
            if up.cbu != self.cbu or up.action != 1:
                continue
            entity_id = registry.async_get_entity_id(
                Platform.COVER,
                DOMAIN,
                f"{self.coordinator.entry.unique_id}_{self.cbu}_{up.section}_cover",
            )
            if not entity_id or not (state := self.hass.states.get(entity_id)):
                continue
            if state.state != STATE_UNAVAILABLE:
                data: dict[str, str | int] = {"entity_id": entity_id}
                if self.action in FAVOURITE_ACTIONS:
                    data["slot"] = self.slot
                await self.hass.services.async_call(
                    DOMAIN,
                    self.action,
                    data,
                    blocking=True,
                    context=self._context,
                )
                return
        raise ServiceValidationError("Enable a bed section cover for this target")


class AupingSyncButton(AupingEntity, ButtonEntity):
    """Move the destination's common sections to the other side's estimated pose."""

    control = None

    def __init__(
        self,
        coordinator: AupingCoordinator,
        target: int,
        shared_sections: tuple[str, ...],
    ) -> None:
        super().__init__(coordinator)
        self.target = target
        self.shared_sections = shared_sections
        self._attr_name = "Sync right to left" if target == 2 else "Sync left to right"
        suffix = "sync_right_to_left" if target == 2 else "sync_left_to_right"
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{suffix}"
        self._attr_icon = "mdi:arrow-right" if target == 2 else "mdi:arrow-left"
        self._attr_extra_state_attributes = {
            "auping_module": coordinator.entry.entry_id,
            "sync_target": target,
        }

    async def async_press(self) -> None:
        """Check rights on the source readings and destination movements before sync."""
        context = self._context
        if context and context.user_id:
            user = await self.hass.auth.async_get_user(context.user_id)
            if user is None:
                raise UnknownUser(context=context)
            if not user.is_admin:
                source = 1 if self.target == 2 else 2
                registry = er.async_get(self.hass)
                for side, permission in (
                    (source, POLICY_READ),
                    (self.target, POLICY_CONTROL),
                ):
                    for section in self.shared_sections:
                        entity_id = registry.async_get_entity_id(
                            Platform.COVER,
                            DOMAIN,
                            f"{self.coordinator.entry.unique_id}_{side}_{section}_cover",
                        )
                        if not entity_id or not user.permissions.check_entity(
                            entity_id, permission
                        ):
                            raise Unauthorized(
                                context=context,
                                entity_id=entity_id,
                                perm_category=CAT_ENTITIES,
                                permission=permission,
                            )
        await self.coordinator.async_sync(self.target)
