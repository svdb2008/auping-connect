"""Translate the standalone module's configured bed layout into motor controls."""

from __future__ import annotations

from dataclasses import dataclass

from .api import ModuleConfig

_PROFILES = {
    "1m": (2,),
    "2m": (2, 3),
    "3m": (1, 2, 3),
    "royal2": (2, 3),
    "royal5": (1, 2, 3, 4, 5),
}
_STANDARD = ("1m", "2m", "3m")
_ROYAL = ("royal2", "royal5")
_SECTIONS = {1: "head", 2: "back", 3: "legs", 4: "lumbar", 5: "feet"}


def detect_layout(config: ModuleConfig) -> dict[str, str | bool] | None:
    """Decode known bed/CBU combinations, leaving unknown layouts for manual setup."""
    code = config.bed_type
    cbu = config.cbu_type
    if code is None:
        return None
    if cbu == 31 and 30 <= code <= 32:
        return {
            "base": _STANDARD[code - 30],
            "second_base": "none",
            "synchronized": False,
        }
    if cbu in (21, 22) and 20 <= code <= 21:
        return {"base": _ROYAL[code - 20], "second_base": "none", "synchronized": False}
    if cbu == 33 and 33 <= code <= 41:
        profiles, offset = _STANDARD, code - 33
    elif cbu == 23 and 22 <= code <= 25:
        profiles, offset = _ROYAL, code - 22
    else:
        return None
    if config.sync not in (0, 1):
        return None
    left, right = divmod(offset, len(profiles))
    return {
        "base": profiles[left],
        "second_base": profiles[right],
        "synchronized": config.sync == 1,
    }


def validate_layout(base: str, second_base: str, synchronized: bool) -> None:
    """Check that the configured bed has a supported combination of bases."""
    if base not in _PROFILES or (
        second_base != "none" and second_base not in _PROFILES
    ):
        raise ValueError("Unknown bed base")
    if type(synchronized) is not bool:
        raise ValueError("Invalid synchronization setting")
    if second_base == "none":
        if synchronized:
            raise ValueError("Synchronization requires two bases")
    elif (base in _ROYAL) != (second_base in _ROYAL):
        raise ValueError("Both bases must belong to the same bed family")


@dataclass(frozen=True)
class Control:
    """One user-facing operation and the corresponding on-wire target."""

    cbu: int
    section: str
    action: int
    motors: tuple[int, ...]
    channel_count: int
    label: str

    @property
    def unique_id_suffix(self) -> str:
        """Identify the action independently of its name or model display labels."""
        if self.action == 0:
            return f"{self.cbu}_stop"
        direction = "up" if self.action == 1 else "down"
        return f"{self.cbu}_{self.section}_{direction}"


def controls_for_layout(
    base: str, second_base: str, synchronized: bool
) -> tuple[Control, ...]:
    """Build individual and synchronized controls for the selected layout."""
    validate_layout(base, second_base, synchronized)
    if second_base == "none":
        targets = [(0, "", (base,))]
    elif synchronized:
        targets = [(0, "", (base, second_base))]
    else:
        targets = [
            (1, "Left ", (base,)),
            (2, "Right ", (second_base,)),
            (0, "Both ", (base, second_base)),
        ]
    controls = []
    for cbu, prefix, profiles in targets:
        motor_sets = [set(_PROFILES[profile]) for profile in profiles]
        shared = tuple(sorted(set.intersection(*motor_sets)))
        # With one mattress, every movement must have a matching motor on each side.
        all_motors = shared if synchronized else tuple(sorted(set.union(*motor_sets)))
        sections = [(_SECTIONS[motor], (motor,)) for motor in all_motors]
        if len(all_motors) > 1:
            sections.append(("all", all_motors))
        channels = 5 if "royal5" in profiles else 3
        for section, motors in sections:
            name = {"all": "all sections", "lumbar": "lower back"}.get(section, section)
            if section == "legs" and all(profile == "royal5" for profile in profiles):
                name = "upper legs"
            for action, verb in ((1, "raise"), (2, "lower")):
                label = f"{prefix}{verb} {name}".capitalize()
                controls.append(Control(cbu, section, action, motors, channels, label))
        controls.append(
            Control(cbu, "stop", 0, (), channels, f"{prefix}stop".capitalize())
        )
    return tuple(controls)
