"""Use Home Assistant cover targets to capture and recall bounded motor times."""

import asyncio
import json

import probatio as vol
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


def cover_id(hass, cbu, section="back"):
    entity_id = er.async_get(hass).async_get_entity_id(
        "cover", DOMAIN, f"{MAC}_{cbu}_{section}_cover"
    )
    assert entity_id is not None
    return entity_id


async def action(hass, name, target, **fields):
    await hass.services.async_call(
        DOMAIN, name, {"entity_id": target, **fields}, blocking=True
    )


def favourite_text_id(hass, cbu, slot):
    entity_id = er.async_get(hass).async_get_entity_id(
        "text", DOMAIN, f"{MAC}_{cbu}_favourite_{slot}_name"
    )
    assert entity_id is not None
    return entity_id


async def rename(hass, cbu, slot, value):
    await hass.services.async_call(
        "text",
        "set_value",
        {"entity_id": favourite_text_id(hass, cbu, slot), "value": value},
        blocking=True,
    )


async def raise_for(hass, cbu, section, ms):
    await hass.services.async_call(
        DOMAIN,
        "move_for",
        {"entity_id": button_id(hass, f"{cbu}_{section}_up"), "duration_ms": ms},
        blocking=True,
    )


async def test_three_named_slots_keep_legacy_positions_and_are_independent(
    hass, module
):
    """Names, captures and recalls use the same target and slot across reloads."""
    from custom_components.auping_connect.favourites import saved_favourite

    entry = await add_bed(hass, module)
    coordinator = entry.runtime_data
    legacy = {"2": 7, "3": 0}
    hass.config_entries.async_update_entry(
        entry,
        options={
            "other_option": 7,
            "favourites": {"layout": coordinator.layout, "positions": {"0": legacy}},
        },
    )
    both = cover_id(hass, 0)
    for cbu in (0, 1, 2):
        for slot in (1, 2, 3):
            entity = hass.states.get(favourite_text_id(hass, cbu, slot))
            assert entity.state == f"Favourite {slot}"
            assert entity.attributes["auping_module"] == entry.entry_id
            assert entity.attributes["cbu"] == cbu
            assert entity.attributes["favourite_slot"] == slot
            assert entity.attributes["min"] == 1
            assert entity.attributes["max"] == 32

    await rename(hass, 0, 1, "Reading")
    await rename(hass, 0, 2, " Breakfast ")
    await rename(hass, 1, 2, "Left only")
    assert not module.commands
    assert hass.states.get(both).attributes["favourites"] == [
        {"slot": 1, "name": "Reading", "saved": True},
        {"slot": 2, "name": "Breakfast", "saved": False},
        {"slot": 3, "name": "Favourite 3", "saved": False},
    ]

    await action(hass, "mark_flat", both)
    await raise_for(hass, 0, "back", 13)
    await asyncio.sleep(0.06)
    await press(hass, button_id(hass, "0_save_favourite_2"))
    await raise_for(hass, 0, "back", 17)
    await asyncio.sleep(0.06)
    await action(hass, "save_favourite", both, slot=3)
    await rename(hass, 0, 3, "Télévision")
    assert entry.options["other_option"] == 7
    assert entry.options["favourites"]["positions"]["0"] == legacy
    assert saved_favourite(coordinator, 0) == {2: 7, 3: 0}
    assert saved_favourite(coordinator, 0, 2) == {2: 13, 3: 0}
    assert saved_favourite(coordinator, 0, 3) == {2: 30, 3: 0}
    assert saved_favourite(coordinator, 1, 2) is None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    for section in ("back", "legs"):
        attrs = hass.states.get(cover_id(hass, 0, section)).attributes
        assert attrs["favourite_saved"] is True
        assert attrs["favourites"] == [
            {"slot": 1, "name": "Reading", "saved": True},
            {"slot": 2, "name": "Breakfast", "saved": True},
            {"slot": 3, "name": "Télévision", "saved": True},
        ]
    assert hass.states.get(favourite_text_id(hass, 1, 2)).state == "Left only"
    assert hass.states.get(favourite_text_id(hass, 2, 2)).state == "Favourite 2"
    await action(hass, "mark_flat", both)
    await press(hass, button_id(hass, "0_recall_favourite_3"))
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 1, "TimeInMs": 30}
    await asyncio.sleep(0.08)
    await action(hass, "recall_favourite", both, slot=2)
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 2, "TimeInMs": 17}
    await asyncio.sleep(0.06)
    await action(hass, "recall_favourite", both)
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 2, "TimeInMs": 6}
    await asyncio.sleep(0.05)


async def test_invalid_favourite_slots_and_names_do_not_change_bed(hass, module):
    entry = await add_bed(hass, module)
    both = cover_id(hass, 0)
    await action(hass, "mark_flat", both)
    for service in ("save_favourite", "recall_favourite"):
        for slot in (0, 4, True, 1.5, "1"):
            with pytest.raises(vol.Invalid):
                await action(hass, service, both, slot=slot)
    for name in ("", "  ", "First\nSecond", "x" * 33):
        # HA 2026.10 raises ValueError for native text length violations.
        with pytest.raises((HomeAssistantError, ValueError)):
            await rename(hass, 0, 2, name)
    with pytest.raises(HomeAssistantError):
        await press(hass, button_id(hass, "0_recall_favourite_2"))
    assert not entry.options
    assert not module.commands


async def test_switch_to_single_bed_clears_obsolete_targets(hass, module):
    """A split-bed favourite must not operate a newly configured single bed."""
    entry = await add_bed(hass, module)
    await rename(hass, 0, 3, "Both raised")
    await action(hass, "mark_flat", cover_id(hass, 0))
    await raise_for(hass, 0, "back", 13)
    await asyncio.sleep(0.06)
    await press(hass, button_id(hass, "0_save_favourite_3"))
    old_name = favourite_text_id(hass, 1, 3)
    old_button = button_id(hass, "2_recall_favourite_2")
    module.cbu_type, module.bed_type = 31, 30
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    form = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": module.host}
    )
    await hass.config_entries.flow.async_configure(
        form["flow_id"], {"duration_ms": 600}
    )
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get(old_button) is None
    assert registry.async_get(old_name) is None
    cover = cover_id(hass, 0)
    assert hass.states.get(cover).attributes["favourites"] == [
        {"slot": slot, "name": f"Favourite {slot}", "saved": False}
        for slot in (1, 2, 3)
    ]
    await action(hass, "mark_flat", cover)
    with pytest.raises(HomeAssistantError):
        await press(hass, button_id(hass, "0_recall_favourite_3"))
    await rename(hass, 0, 3, "Single")
    assert hass.states.get(favourite_text_id(hass, 0, 3)).state == "Single"
    assert len(module.commands) == 2


async def test_capture_by_side_and_recall_after_reload(hass, module):
    from custom_components.auping_connect.favourites import saved_favourite

    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry, options={"other_option": 7, "start_delay_ms": {"2": 0, "3": 0}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    both, left, right = (cover_id(hass, side) for side in (0, 1, 2))
    await press(hass, button_id(hass, "0_mark_flat"))
    assert module.commands == []
    await raise_for(hass, 0, "back", 7)
    await asyncio.sleep(0.02)
    await raise_for(hass, 0, "legs", 9)
    await asyncio.sleep(0.02)
    await action(hass, "save_favourite", cover_id(hass, 0, "legs"))
    await press(hass, button_id(hass, "1_save_favourite"))
    await raise_for(hass, 2, "legs", 70)
    await asyncio.sleep(0.10)
    await action(hass, "save_favourite", right)
    await hass.async_block_till_done()
    assert entry.runtime_data is coordinator
    assert entry.options["other_option"] == 7
    assert len(module.commands) == 6
    for stop in module.commands[1::2]:
        assert all(
            value == {"Action": 0, "TimeInMs": 0}
            for key, value in json.loads(stop).items()
            if key.startswith("motor_")
        )
    assert saved_favourite(coordinator, 0) == {2: 7, 3: 9}
    assert saved_favourite(coordinator, 1) == {2: 7, 3: 9}
    assert saved_favourite(coordinator, 2) == {2: 7, 3: 79}
    assert hass.states.get(both).attributes["favourite_saved"] is True
    with pytest.raises(HomeAssistantError):
        await action(hass, "save_favourite", both)
    # Already at the left favourite. No motion or extra Stop needed.
    await action(hass, "recall_favourite", left)
    assert len(module.commands) == 6

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not coordinator
    assert hass.states.get(both).attributes["favourite_saved"] is True
    with pytest.raises(HomeAssistantError):
        await action(hass, "recall_favourite", both)
    await press(hass, button_id(hass, "2_mark_flat"))
    await press(hass, button_id(hass, "2_recall_favourite"))
    assert len(module.commands) == 7
    assert json.loads(module.commands[-1]) == {
        "CBU": 2,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 1, "TimeInMs": 7},
        "motor_3": {"Action": 1, "TimeInMs": 79},
    }
    await asyncio.sleep(0.12)
    # Only the last motor expiry sends an explicit Stop.
    assert len(module.commands) == 8
    assert all(
        v["Action"] == 0
        for k, v in json.loads(module.commands[-1]).items()
        if k.startswith("motor_")
    )


async def test_invalid_favourite_actions_do_not_move_bed(hass, module):
    await add_bed(hass, module)
    left = cover_id(hass, 1)
    right = cover_id(hass, 2)
    for service in ("mark_flat", "save_favourite", "recall_favourite"):
        with pytest.raises(HomeAssistantError):
            await action(hass, service, [left, right])
    with pytest.raises(HomeAssistantError):
        await action(hass, "save_favourite", left)
    await action(hass, "mark_flat", left)
    for service in ("save_favourite", "recall_favourite"):
        with pytest.raises(HomeAssistantError):
            await action(hass, service, left)
    assert module.commands == []
    await raise_for(hass, 1, "back", 30000)
    for service in ("mark_flat", "save_favourite", "recall_favourite"):
        with pytest.raises(HomeAssistantError):
            await action(hass, service, left)
    assert len(module.commands) == 1
    await hass.services.async_call(
        "cover", "stop_cover", {"entity_id": left}, blocking=True
    )


async def test_favourite_can_save_motor_travel_within_start_delay(hass, module):
    await add_bed(hass, module)
    await press(hass, button_id(hass, "1_mark_flat"))
    await raise_for(hass, 1, "back", 20)
    await asyncio.sleep(0.06)
    await press(hass, button_id(hass, "1_save_favourite"))
    await press(hass, button_id(hass, "1_mark_flat"))
    await press(hass, button_id(hass, "1_recall_favourite"))
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 1, "TimeInMs": 20}


async def test_invalid_or_obsolete_stored_positions(hass, module):
    from custom_components.auping_connect.favourites import saved_favourite

    entry = await add_bed(hass, module)
    coordinator = entry.runtime_data
    left = cover_id(hass, 1)
    await action(hass, "mark_flat", left)
    for layout, profile in (
        (coordinator.layout, {"2": True, "3": 0}),
        (coordinator.layout, {"2": -1, "3": 0}),
        (coordinator.layout, {"2": 1, "3": 30001}),
        (coordinator.layout, {"1": 500}),
        (coordinator.layout, {"2": 0, "3": 0}),
        ({"base": "1m"}, {"2": 500, "3": 0}),
    ):
        hass.config_entries.async_update_entry(
            entry,
            options={"favourites": {"layout": layout, "positions": {"1": profile}}},
        )
        assert saved_favourite(coordinator, 1) is None
        with pytest.raises(HomeAssistantError):
            await action(hass, "recall_favourite", left)
    assert module.commands == []


async def test_user_needs_permission_for_each_affected_section(
    hass, module, hass_read_only_user
):
    entry = await add_bed(hass, module)
    left = cover_id(hass, 1)
    both = cover_id(hass, 0)
    mark_button = button_id(hass, "1_mark_flat")
    recall_button = button_id(hass, "0_recall_favourite_3")
    allowed = (left, both, cover_id(hass, 0, "legs"), mark_button, recall_button)
    hass_read_only_user.groups = [
        Group(
            "Selected covers",
            {"entities": {"entity_ids": dict.fromkeys(allowed, True)}},
        )
    ]
    for service in ("mark_flat", "save_favourite", "recall_favourite"):
        for target in (left, both):
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN,
                    service,
                    {"entity_id": target},
                    context=Context(user_id=hass_read_only_user.id),
                    blocking=True,
                )
    for button in (mark_button, recall_button):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": button},
                context=Context(user_id=hass_read_only_user.id),
                blocking=True,
            )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "text",
            "set_value",
            {"entity_id": favourite_text_id(hass, 0, 2), "value": "No access"},
            context=Context(user_id=hass_read_only_user.id),
            blocking=True,
        )
    assert entry.runtime_data.motion.position(1) is None
    assert not entry.options
    assert not module.commands


async def test_combined_favourite_includes_unpaired_motors(hass, module):
    from custom_components.auping_connect.favourites import saved_favourite

    module.bed_type = 34  # Left 1M (back), right 2M (back and legs).
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry, options={"start_delay_ms": {"2": 0, "3": 0}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    await press(hass, button_id(hass, "0_mark_flat"))
    await raise_for(hass, 2, "legs", 8)
    await asyncio.sleep(0.04)
    await press(hass, button_id(hass, "0_save_favourite"))
    assert saved_favourite(coordinator, 0) == {2: 0, 3: 8}
    await press(hass, button_id(hass, "0_mark_flat"))
    await press(hass, button_id(hass, "0_recall_favourite"))
    # A right-only movement does not send an idle-side Stop to the left.
    assert all(json.loads(frame)["CBU"] == 2 for frame in module.commands)
    assert json.loads(module.commands[-1]) == {
        "CBU": 2,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 0, "TimeInMs": 0},
        "motor_3": {"Action": 1, "TimeInMs": 8},
    }

    # Older captures omitted the unmatched, necessarily flat motor.
    hass.config_entries.async_update_entry(
        entry,
        options={
            "favourites": {"layout": coordinator.layout, "positions": {"0": {"2": 7}}}
        },
    )
    assert saved_favourite(coordinator, 0) == {2: 7, 3: 0}


async def test_combined_favourite_with_separate_calibrations(hass, module):
    """Both at 50% can have completely different elapsed motor times."""
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "travel_ms": {"1_2": [400, 600], "2_2": [600, 800]},
            "start_delay_ms": {"1_2": 0, "2_2": 100},
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    both = cover_id(hass, 0)
    await action(hass, "mark_flat", both)
    await hass.services.async_call(
        "cover",
        "set_cover_position",
        {"entity_id": both, "position": 50},
        blocking=True,
    )
    await asyncio.sleep(0.45)
    frames = [json.loads(command) for command in module.commands]
    assert [(f["CBU"], f["motor_2"]["TimeInMs"]) for f in frames] == [
        (1, 200),
        (2, 300),
        (1, 0),
        (2, 0),
    ]
    attrs = hass.states.get(both).attributes
    assert attrs["current_position"] == 50 and attrs["favourite_ready"]
    assert attrs["travel_up_ms"] is None
    assert [m["up"] for m in attrs["motor_travel"]] == [400, 600]
    assert [m["delay"] for m in attrs["motor_travel"]] == [0, 100]
    await action(hass, "save_favourite", both)
    assert hass.states.get(both).attributes["favourite_saved"]
    await action(hass, "mark_flat", both)
    await action(hass, "recall_favourite", both)
    assert module.commands[-2:] == module.commands[:2]
    await asyncio.sleep(0.45)
    assert module.commands[4:] == module.commands[:4]


async def test_combined_favourite_with_one_idle_side_and_different_delays(hass, module):
    """A right-only leg lift can coexist with invisible right back take-up."""
    module.bed_type = 34  # Left back, right back and legs.
    entry = await add_bed(hass, module)
    await entry.runtime_data.async_set_timing(2, 2, "delay", 1.8)
    await entry.runtime_data.async_set_timing(2, 3, "delay", 0.0)
    both = cover_id(hass, 0)
    await action(hass, "mark_flat", both)
    await raise_for(hass, 2, "back", 20)
    await asyncio.sleep(0.06)
    await raise_for(hass, 2, "legs", 20)
    await asyncio.sleep(0.06)
    await action(hass, "save_favourite", both)
    assert hass.states.get(both).attributes["favourite_saved"]
    await action(hass, "mark_flat", both)
    await action(hass, "recall_favourite", both)
    await asyncio.sleep(0.06)
    assert all(json.loads(frame)["CBU"] == 2 for frame in module.commands)
    last_move = json.loads(module.commands[-2])
    assert last_move["motor_2"]["TimeInMs"] == last_move["motor_3"]["TimeInMs"] == 20
