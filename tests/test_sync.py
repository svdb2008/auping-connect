"""Use the directional sync buttons on real Home Assistant entities and a loopback bed."""

import asyncio
import json

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from test_integration import (
    DOMAIN,
    MAC,
    add_bed,
    button_id,
    hass_config_dir,
    module,
    press,
)

__all__ = ["hass_config_dir", "module"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def cover(hass, side, section):
    entity_id = er.async_get(hass).async_get_entity_id(
        "cover", DOMAIN, f"{MAC}_{side}_{section}_cover"
    )
    assert entity_id is not None
    return entity_id


async def set_position(hass, side, section, percent):
    await hass.services.async_call(
        "cover",
        "set_cover_position",
        {"entity_id": cover(hass, side, section), "position": percent},
        blocking=True,
    )


async def install_bed(hass, module, bed_type):
    module.bed_type = bed_type
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "travel_ms": {
                "1_2": [200, 200],
                "1_3": [200, 300],
                "2_1": [200, 200],
                "2_2": [400, 200],
                "2_3": [200, 400],
            },
            "start_delay_ms": {"1": 0, "2": 0, "3": 0, "2_2": 100},
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def frames(module, start):
    return [json.loads(frame) for frame in module.commands[start:]]


def assert_stopped(frame, side):
    assert frame["CBU"] == side
    assert all(
        v == {"Action": 0, "TimeInMs": 0}
        for k, v in frame.items()
        if k.startswith("motor_")
    )


@pytest.mark.parametrize(
    ("cbu_type", "bed_type", "synchronized", "count"),
    [(31, 30, 0, 0), (33, 37, 1, 0), (33, 34, 0, 2), (23, 24, 0, 2)],
)
async def test_sync_discovery(hass, module, cbu_type, bed_type, synchronized, count):
    module.cbu_type, module.bed_type, module.sync = cbu_type, bed_type, synchronized
    entry = await add_bed(hass, module)
    buttons = [
        item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "button" and item.unique_id.startswith(f"{MAC}_sync_")
    ]
    assert len(buttons) == count
    if count:
        for side, name in ((2, "Sync right to left"), (1, "Sync left to right")):
            button = er.async_get(hass).async_get(
                button_id(hass, name.lower().replace(" ", "_"))
            )
            assert button.original_name == name
            attrs = hass.states.get(button.entity_id).attributes
            assert (
                attrs["auping_module"] == entry.entry_id
                and attrs["sync_target"] == side
            )
            assert attrs["icon"] == (
                "mdi:arrow-right" if side == 2 else "mdi:arrow-left"
            )
    assert not module.commands


async def test_sync_uses_destination_calibration_and_does_not_move_unpaired_motor(
    hass, module
):
    await install_bed(hass, module, 38)  # Two motors on the left, three on the right.
    await press(hass, button_id(hass, "0_mark_flat"))
    await set_position(hass, 1, "back", 50)
    await set_position(hass, 2, "legs", 50)
    await asyncio.sleep(0.15)
    await set_position(hass, 2, "head", 25)
    await asyncio.sleep(0.09)
    both = cover(hass, 0, "back")
    attrs = hass.states.get(both).attributes
    assert attrs["sides_differ"] is True
    assert attrs["side_positions"] == {"back": (50, 0), "legs": (0, 50)}
    start = len(module.commands)
    to_right = button_id(hass, "sync_right_to_left")
    await press(hass, to_right)
    await asyncio.sleep(0.31)
    [move, stop] = frames(module, start)
    assert move == {
        "CBU": 2,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        # 50% of the destination's 400 ms calibrated raise.
        "motor_2": {"Action": 1, "TimeInMs": 200},
        "motor_3": {"Action": 2, "TimeInMs": 200},
    }
    assert_stopped(stop, 2)
    assert hass.states.get(both).attributes["sides_differ"] is False
    assert hass.states.get(cover(hass, 2, "head")).attributes["current_position"] == 25
    for section, percent in (("back", 50), ("legs", 0)):
        assert all(
            hass.states.get(cover(hass, side, section)).attributes["current_position"]
            == percent
            for side in (1, 2)
        )
    start = len(module.commands)
    await press(hass, to_right)
    assert not frames(module, start)

    await set_position(hass, 2, "back", 75)
    await asyncio.sleep(0.12)
    start = len(module.commands)
    await press(hass, button_id(hass, "sync_left_to_right"))
    await asyncio.sleep(0.09)
    [move, stop] = frames(module, start)
    assert move == {
        "CBU": 1,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 1, "TimeInMs": 50},
        "motor_3": {"Action": 0, "TimeInMs": 0},
    }
    assert_stopped(stop, 1)
    assert hass.states.get(cover(hass, 1, "back")).attributes["current_position"] == 75


async def test_unknown_shared_sections_and_moving_sides_abort_without_partial_write(
    hass, module
):
    await install_bed(hass, module, 37)
    to_right = button_id(hass, "sync_right_to_left")
    to_left = button_id(hass, "sync_left_to_right")
    await press(hass, button_id(hass, "1_mark_flat"))
    await set_position(hass, 2, "back", 100)
    await asyncio.sleep(0.46)
    assert hass.states.get(cover(hass, 2, "back")).attributes["current_position"] == 100
    assert "current_position" not in hass.states.get(cover(hass, 2, "legs")).attributes
    assert hass.states.get(cover(hass, 0, "back")).attributes["sides_differ"] is None
    start = len(module.commands)
    for button in (to_right, to_left):
        with pytest.raises(HomeAssistantError):
            await press(hass, button)
    assert not frames(module, start)

    await press(hass, button_id(hass, "0_mark_flat"))
    for side in (1, 2):
        await press(hass, button_id(hass, f"{side}_back_up"))
        start = len(module.commands)
        for button in (to_right, to_left):
            with pytest.raises(HomeAssistantError):
                await press(hass, button)
        assert not frames(module, start)
        await press(hass, button_id(hass, f"{side}_stop"))


async def test_only_shared_motors_require_reference_and_permission(
    hass, module, hass_read_only_user
):
    await install_bed(hass, module, 34)  # Left has back only, right also has legs.
    await press(hass, button_id(hass, "1_mark_flat"))
    await set_position(hass, 1, "back", 50)
    await set_position(hass, 2, "back", 0)
    await asyncio.sleep(0.26)
    assert "current_position" not in hass.states.get(cover(hass, 2, "legs")).attributes
    source = cover(hass, 1, "back")
    destination = cover(hass, 2, "back")
    button = button_id(hass, "sync_right_to_left")
    context = Context(user_id=hass_read_only_user.id)
    start = len(module.commands)
    for rights, denied_cover in (
        ({destination: {"control": True}}, source),
        ({source: {"read": True}, destination: {"read": True}}, destination),
    ):
        hass_read_only_user.groups = [
            Group(
                "Some sections", {"entities": {"entity_ids": {button: True, **rights}}}
            )
        ]
        with pytest.raises(Unauthorized) as error:
            await hass.services.async_call(
                "button", "press", {"entity_id": button}, blocking=True, context=context
            )
        assert error.value.entity_id == denied_cover
    assert not frames(module, start)

    rights = {button: True, source: {"read": True}, destination: {"control": True}}
    hass_read_only_user.groups = [
        Group("Sync shared back", {"entities": {"entity_ids": rights}})
    ]
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True, context=context
    )
    await asyncio.sleep(0.30)
    [move, stop] = frames(module, start)
    assert move["CBU"] == 2 and move["motor_2"] == {"Action": 1, "TimeInMs": 200}
    assert move["motor_3"] == {"Action": 0, "TimeInMs": 0}
    assert_stopped(stop, 2)


async def test_sync_permission_checks_include_every_shared_section(
    hass, module, hass_read_only_user
):
    await add_bed(hass, module)
    await press(hass, button_id(hass, "0_mark_flat"))
    button = button_id(hass, "sync_left_to_right")
    right_legs = cover(hass, 2, "legs")
    left_legs = cover(hass, 1, "legs")
    context = Context(user_id=hass_read_only_user.id)
    rights = {
        button: True,
        cover(hass, 2, "back"): {"read": True},
        cover(hass, 1, "back"): {"control": True},
    }
    for missing, permission in ((right_legs, "read"), (left_legs, "control")):
        hass_read_only_user.groups = [
            Group("Part of bed", {"entities": {"entity_ids": dict(rights)}})
        ]
        with pytest.raises(Unauthorized) as error:
            await hass.services.async_call(
                "button", "press", {"entity_id": button}, blocking=True, context=context
            )
        assert error.value.entity_id == missing
        rights[missing] = {permission: True}
    hass_read_only_user.groups = [
        Group("All shared sections", {"entities": {"entity_ids": rights}})
    ]
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True, context=context
    )
    assert not module.commands
