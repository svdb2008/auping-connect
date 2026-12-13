"""Native raise, lower and stop controls for each adjustable bed section."""

from typing import Any

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MAX_DURATION
from .coordinator import AupingCoordinator
from .entity import AupingMotionEntity
from .favourites import FAVOURITE_SLOTS, favourite_name, saved_favourite
from .layout import Control

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[AupingCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Group the existing actions for each target without duplicating motor mappings."""
    coordinator = entry.runtime_data
    actions = {
        (control.cbu, control.section, control.action): control
        for control in coordinator.controls
    }
    async_add_entities(
        AupingCover(
            coordinator,
            up,
            actions[up.cbu, up.section, 2],
            actions[_motor_target(coordinator, up), "stop", 0],
        )
        for up in coordinator.controls
        if up.action == 1
    )


def _motor_target(coordinator: AupingCoordinator, up: Control) -> int:
    """A one-sided section in Both must stop only the fitted side."""
    sides = coordinator.motion.sides(up.cbu, up.motors)
    return sides[0] if len(sides) == 1 else up.cbu


class AupingCover(AupingMotionEntity, CoverEntity):
    """Represent a section with the standard Home Assistant directional controls."""

    _attr_assumed_state = True
    _attr_icon = "mdi:bed"
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
    )

    def __init__(
        self,
        coordinator: AupingCoordinator,
        up: Control,
        down: Control,
        stop_control: Control,
    ) -> None:
        super().__init__(coordinator, up.cbu)
        self.section = up.section
        self.up = up
        self.down = down
        self.stop_control = stop_control
        self._split = any(control.cbu for control in coordinator.controls)
        self._options = None
        self._favourites: list[dict[str, Any]] = []
        self._attr_unique_id = (
            f"{coordinator.entry.unique_id}_{self.cbu}_{self.section}_cover"
        )
        self._attr_name = up.label.lower().replace("raise ", "", 1).capitalize()

    @property
    def current_cover_position(self) -> int | None:
        """Return the estimated percentage for this section or group."""
        return self.coordinator.motion.percent(self.cbu, self.up.motors)

    @property
    def is_closed(self) -> bool | None:
        """Use the unrounded estimate so a partly raised section remains open."""
        return self.coordinator.motion.is_flat(self.cbu, self.up.motors)

    @property
    def is_opening(self) -> bool:
        """Report an acknowledged, ongoing raise for these motors."""
        return self.coordinator.motion.direction(self.cbu, self.up.motors) == 1

    @property
    def is_closing(self) -> bool:
        """Report an acknowledged, ongoing lower for these motors."""
        return self.coordinator.motion.direction(self.cbu, self.down.motors) == 2

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Identify the target and report estimates relative to the marked flat position."""
        motion = self.coordinator.motion
        motor = 0 if self.section == "all" else self.up.motors[0]
        pairs = motion.paired_positions() if self._split and self.cbu == 0 else {}
        compared = bool(pairs) and all(None not in pair for pair in pairs.values())
        differ = (
            any(left != right for left, right in pairs.values()) if compared else None
        )
        known = motion.positions_known(self.cbu)
        # Cover updates run on every motion tick. Profiles need validating
        # only when the immutable config entry options have been replaced.
        if self._options is not self.coordinator.entry.options:
            self._options = self.coordinator.entry.options
            self._favourites = [
                {
                    "slot": slot,
                    "name": favourite_name(self.coordinator, self.cbu, slot),
                    "saved": bool(saved_favourite(self.coordinator, self.cbu, slot)),
                }
                for slot in FAVOURITE_SLOTS
            ]
        return {
            "cbu": self.cbu,
            "section": self.section,
            "auping_module": self.coordinator.entry.entry_id,
            "auping_device_id": self.device_entry.id if self.device_entry else None,
            "motor": motor,
            "motor_target": self.stop_control.cbu,
            "remaining_ms": self.coordinator.motion.remaining_ms(self.cbu, motor),
            "split": self._split,
            "side_positions": pairs,
            "sides_differ": differ,
            "alarm_a_utc": self.coordinator.data.alarm_a_utc,
            "alarm_b_utc": self.coordinator.data.alarm_b_utc,
            "estimated_ms": motion.motor_ms(self.cbu, motor) if motor else None,
            "start_delay_ms": motion.start_delay_ms(motor, self.cbu) if motor else None,
            "motor_travel": motion.visual_travel(self.cbu, motor) if motor else None,
            "travel_up_ms": motion.travel_ms(motor, 1, self.cbu) if motor else None,
            "travel_down_ms": motion.travel_ms(motor, 2, self.cbu) if motor else None,
            "favourites": self._favourites,
            "favourite_saved": self._favourites[0]["saved"],
            "favourite_ready": known and not differ,
            "favourite_recall_ready": known,
            "moving": self.coordinator.motion.moving(self.cbu),
        }

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Run towards the raised end stop for one bounded full-travel command."""
        await self.coordinator.async_command(self.up, MAX_DURATION)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Run towards flat for one bounded full-travel command."""
        await self.coordinator.async_command(self.down, MAX_DURATION)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move the selected sections to the requested timed percentage."""
        await self.coordinator.async_set_position(self.up, kwargs[ATTR_POSITION])

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop all motors on the addressed CBU."""
        await self.coordinator.async_command(self.stop_control, 0)
