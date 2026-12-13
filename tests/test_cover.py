"""Exercise native HA cover controls through their registered domain actions."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from test_integration import DOMAIN, MAC, add_bed, expect_move, hass_config_dir, module

__all__ = ["hass_config_dir", "module"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def cover_for(hass, cbu, section):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "cover", DOMAIN, f"{MAC}_{cbu}_{section}_cover"
    )
    assert entity_id is not None
    return registry.async_get(entity_id)


async def cover_action(hass, entity_id, service, **data):
    await hass.services.async_call(
        "cover", service, {"entity_id": entity_id, **data}, blocking=True
    )


async def test_native_cover_open_close_stop(hass, module):
    entry = await add_bed(hass, module)
    registry_entry = cover_for(hass, 1, "back")
    entity_id = registry_entry.entity_id
    state = hass.states.get(entity_id)
    assert registry_entry.original_name == "Left back"
    assert state.state == "unknown"
    assert state.attributes["assumed_state"]
    assert state.attributes["supported_features"] == (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
    )
    assert "current_position" not in state.attributes
    assert state.attributes["auping_module"] == entry.entry_id
    assert state.attributes["auping_device_id"] == registry_entry.device_id
    assert state.attributes["section"] == "back"
    assert state.attributes["cbu"] == 1
    assert state.attributes["motor"] == 2
    assert state.attributes["split"] is True
    assert state.attributes["alarm_a_utc"] == 0
    assert state.attributes["alarm_b_utc"] == 0
    assert state.attributes["estimated_ms"] is None
    assert state.attributes["favourite_saved"] is False
    assert state.attributes["moving"] is False

    await cover_action(hass, entity_id, "open_cover")
    expect_move(module, 1, 2, 1, 12000)
    assert hass.states.get(entity_id).state == "opening"
    await cover_action(hass, entity_id, "stop_cover")
    expect_move(module, 1, None, 0, 0)
    assert hass.states.get(entity_id).state == "unknown"
    await cover_action(hass, entity_id, "close_cover")
    expect_move(module, 1, 2, 2, 12000)
    assert hass.states.get(entity_id).state == "closing"
    await cover_action(hass, entity_id, "stop_cover")
    assert len(module.commands) == 4


async def test_grouped_cover_targets_only_matching_motors(hass, module):
    entry = await add_bed(hass, module)
    sections = {
        (
            hass.states.get(entity.entity_id).attributes["cbu"],
            hass.states.get(entity.entity_id).attributes["section"],
        )
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "cover"
    }
    assert sections == {
        (cbu, part) for cbu in (0, 1, 2) for part in ("back", "legs", "all")
    }
    both = cover_for(hass, 0, "all")
    assert both.original_name == "Both all sections"
    assert hass.states.get(both.entity_id).attributes["motor"] == 0
    await cover_action(hass, both.entity_id, "open_cover")
    assert len(module.commands) == 1
    assert json.loads(module.commands[0]) == {
        "CBU": 0,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 1, "TimeInMs": 12000},
        "motor_3": {"Action": 1, "TimeInMs": 10000},
    }
    await cover_action(hass, both.entity_id, "stop_cover")
    expect_move(module, 0, None, 0, 0)


async def test_single_cover_for_one_motor_base(hass, module):
    module.cbu_type, module.bed_type = 31, 30
    entry = await add_bed(hass, module)
    [cover] = [
        entity
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "cover"
    ]
    assert cover.original_name == "Back"
    assert cover.unique_id == f"{MAC}_0_back_cover"
    assert hass.states.get(cover.entity_id).attributes["split"] is False
    assert module.commands == []


async def hold(hass, entity_id, direction, token, renew=False):
    await hass.services.async_call(
        DOMAIN,
        "hold",
        {
            "entity_id": entity_id,
            "direction": direction,
            "token": token,
            "renew": renew,
        },
        blocking=True,
    )


async def test_hold_renewal_targets_and_release(hass, module):
    await add_bed(hass, module)
    back = cover_for(hass, 1, "back").entity_id
    legs = cover_for(hass, 1, "legs").entity_id
    for direction, action in (("up", 1), ("down", 2)):
        token = f"arrow-{direction}"
        await hold(hass, back, direction, token)
        expect_move(module, 1, 2, action, 1200)
        count = len(module.commands)
        with pytest.raises(HomeAssistantError):
            await hold(hass, legs, direction, token, renew=True)
        with pytest.raises(HomeAssistantError):
            await hold(hass, back, direction, "unrelated-token", renew=True)
        assert len(module.commands) == count
        await hold(hass, back, direction, token, renew=True)
        expect_move(module, 1, 2, action, 1200)
        await cover_action(hass, back, "stop_cover")
        expect_move(module, 1, None, 0, 0)
        with pytest.raises(HomeAssistantError):
            await hold(hass, back, direction, token, renew=True)
        assert len(module.commands) == count + 2


async def test_hold_expiry_restores_idle_and_rejects_late_renewal(
    hass, module, monkeypatch
):
    await add_bed(hass, module)
    back = cover_for(hass, 2, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    assert hass.states.get(back).attributes["estimated_ms"] == 0
    assert hass.states.get(back).state == "closed"
    monkeypatch.setattr("custom_components.auping_connect.coordinator.PULSE_MS", 50)
    await hold(hass, back, "up", "held-arrow")
    expect_move(module, 2, 2, 1, 50)
    await asyncio.sleep(0.1)
    assert hass.states.get(back).state == "open"
    # A very short pulse rounds to 0% even though the motor has moved.
    assert hass.states.get(back).attributes["current_position"] == 0
    assert hass.states.get(back).attributes["estimated_ms"] == 50
    assert hass.states.get(back).attributes["moving"] is False
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "up", "held-arrow", renew=True)
    assert len(module.commands) == 2
    expect_move(module, 2, None, 0, 0)


async def test_native_alarm_invalidates_only_its_side(hass, module, monkeypatch):
    entry = await add_bed(hass, module)
    both = cover_for(hass, 0, "back").entity_id
    left = cover_for(hass, 1, "back").entity_id
    right = cover_for(hass, 2, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": both}, blocking=True
    )
    assert hass.states.get(left).attributes["estimated_ms"] == 0
    module.alarm_a_utc = 1893481200
    start = time.monotonic()
    clock = SimpleNamespace(
        monotonic=time.monotonic,
        time=lambda: module.alarm_a_utc - 0.05 + (time.monotonic() - start),
    )
    monkeypatch.setattr("custom_components.auping_connect.coordinator.time", clock)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(left).attributes["alarm_a_utc"] == module.alarm_a_utc
    await asyncio.sleep(0.1)
    assert hass.states.get(left).attributes["estimated_ms"] is None
    assert hass.states.get(right).attributes["estimated_ms"] == 0
    assert hass.states.get(both).attributes["estimated_ms"] is None
    assert module.commands == []


async def test_set_position_uses_calibrated_up_down_times_and_group_average(
    hass, module
):
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry, options={"travel_ms": {"2": [200, 300]}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    back = cover_for(hass, 1, "back").entity_id
    group = cover_for(hass, 1, "all").entity_id
    state = hass.states.get(back)
    assert state.attributes["travel_up_ms"] == 200
    assert state.attributes["travel_down_ms"] == 300
    assert "current_position" not in state.attributes
    assert hass.states.get(group).attributes["travel_up_ms"] is None
    with pytest.raises(HomeAssistantError):
        await cover_action(hass, back, "set_cover_position", position=50)
    assert module.commands == []

    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    assert hass.states.get(back).attributes["current_position"] == 0
    await cover_action(hass, back, "set_cover_position", position=50)
    expect_move(module, 1, 2, 1, 100)
    await asyncio.sleep(0.15)
    assert hass.states.get(back).attributes["current_position"] == 50
    assert hass.states.get(group).attributes["current_position"] == 25
    await cover_action(hass, back, "set_cover_position", position=25)
    expect_move(module, 1, 2, 2, 75)
    await asyncio.sleep(0.12)
    assert hass.states.get(back).attributes["current_position"] == 25
    assert len(module.commands) == 4
    expect_move(module, 1, None, 0, 0)


async def test_open_close_respects_estimated_endpoint(hass, module):
    await add_bed(hass, module)
    back = cover_for(hass, 2, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    assert hass.states.get(back).state == "closed"
    await cover_action(hass, back, "close_cover")
    expect_move(module, 2, None, 0, 0)
    await cover_action(hass, back, "stop_cover")
    await cover_action(hass, back, "open_cover")
    expect_move(module, 2, 2, 1, 12000)
    await cover_action(hass, back, "stop_cover")
    assert len(module.commands) == 4


@pytest.mark.parametrize(("position", "action"), [(0, 2), (100, 1)])
async def test_set_endpoint_allowed_without_reference(hass, module, position, action):
    await add_bed(hass, module)
    back = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, back, "set_cover_position", position=position)
    [command] = module.commands
    payload = json.loads(command)
    assert payload["CBU"] == 1
    assert payload["motor_2"]["Action"] == action
    assert 0 < payload["motor_2"]["TimeInMs"] <= 30000
    await cover_action(hass, back, "stop_cover")


async def test_stop_interrupts_timed_target_and_retains_partial_position(hass, module):
    await add_bed(hass, module)
    back = cover_for(hass, 1, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    await cover_action(hass, back, "set_cover_position", position=50)
    assert hass.states.get(back).state == "opening"
    await asyncio.sleep(0.08)
    await cover_action(hass, back, "stop_cover")
    expect_move(module, 1, None, 0, 0)
    state = hass.states.get(back)
    assert state.state == "open"  # The motor moved during take-up.
    assert state.attributes["moving"] is False
    assert 0 < state.attributes["estimated_ms"] < 6000
    assert state.attributes["current_position"] == round(
        state.attributes["estimated_ms"] / 120
    )
    await asyncio.sleep(0.05)
    assert (
        hass.states.get(back).attributes["estimated_ms"]
        == state.attributes["estimated_ms"]
    )
    assert len(module.commands) == 2


async def test_group_slider_calibrates_each_motor_in_one_frame(hass, module):
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry, options={"travel_ms": {"2": [400, 600], "3": [800, 900]}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    both = cover_for(hass, 0, "all").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": both}, blocking=True
    )
    await cover_action(hass, both, "set_cover_position", position=25)
    [command] = module.commands
    assert json.loads(command) == {
        "CBU": 0,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 1, "TimeInMs": 100},
        "motor_3": {"Action": 1, "TimeInMs": 200},
    }
    await asyncio.sleep(0.25)
    assert hass.states.get(both).attributes["current_position"] == 25


async def test_live_position_progress_and_stop(hass, module):
    """Report movement before a long native command finishes, then freeze on Stop."""
    await add_bed(hass, module)
    back = cover_for(hass, 1, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    await cover_action(hass, back, "open_cover")
    await asyncio.sleep(0.35)
    early = hass.states.get(back)
    assert (
        early.attributes["current_position"]
        == round(early.attributes["estimated_ms"] / 120)
        > 0
    )
    assert 0 < early.attributes["estimated_ms"] < 1500
    assert early.attributes["start_delay_ms"] == 1500
    await asyncio.sleep(1.6)
    progress = hass.states.get(back).attributes["current_position"]
    assert 0 < progress < 100
    assert len(module.commands) == 1
    await cover_action(hass, back, "stop_cover")
    stopped = hass.states.get(back).attributes["current_position"]
    assert progress <= stopped < 100
    await asyncio.sleep(0.3)
    assert hass.states.get(back).attributes["current_position"] == stopped
    assert len(module.commands) == 2


async def test_split_target_and_second_side_failure(hass, module, monkeypatch):
    """Independent offsets require opposite directions. Stop both if only one succeeds."""
    entry = await add_bed(hass, module)
    coordinator = entry.runtime_data
    combined = cover_for(hass, 0, "back").entity_id
    tracker = coordinator.motion
    tracker.mark_flat(0)
    for side, raised in ((1, 9000), (2, 3000)):
        tracker.apply_frame(side, {2: raised}, time.monotonic() - 10)
    coordinator.async_update_listeners()
    assert hass.states.get(combined).attributes["current_position"] == 50
    assert not hass.states.get(combined).attributes["favourite_ready"]
    original = coordinator.client.move_signed

    async def simulate_failure(cbu, times, *, channel_count):
        module.acknowledge = cbu != 2
        await original(cbu, times, channel_count=channel_count)

    monkeypatch.setattr(coordinator.client, "move_signed", simulate_failure)
    with pytest.raises(HomeAssistantError):
        await cover_action(hass, combined, "set_cover_position", position=50)
    left, right, stop = map(json.loads, module.commands)
    assert left["CBU"] == 1 and left["motor_2"] == {"Action": 2, "TimeInMs": 3000}
    assert right["CBU"] == 2 and right["motor_2"] == {"Action": 1, "TimeInMs": 3000}
    assert stop["CBU"] == 0
    expect_move(module, 0, None, 0, 0)
    assert "current_position" not in hass.states.get(combined).attributes


async def test_both_exposes_unpaired_head_without_disturbing_left(hass, module):
    """Raise and stop a Both control that exists only on the right half."""
    module.bed_type = 38  # Left 2M, right 3M
    await add_bed(hass, module)
    combined = cover_for(hass, 0, "head").entity_id
    left = cover_for(hass, 1, "back").entity_id
    assert hass.states.get(combined).attributes["motor_target"] == 2
    assert (
        er.async_get(hass).async_get_entity_id("cover", DOMAIN, f"{MAC}_1_head_cover")
        is None
    )
    await cover_action(hass, left, "open_cover")
    await hold(hass, combined, "up", "one-sided-head")
    expect_move(module, 2, 1, 1, 1200)
    await cover_action(hass, combined, "stop_cover")
    expect_move(module, 2, None, 0, 0)
    assert hass.states.get(left).state == "opening"
    await cover_action(hass, left, "stop_cover")
    expect_move(module, 1, None, 0, 0)


async def test_both_position_averages_motor_travel_even_during_take_up(hass, module):
    """The card can interpolate both halves with different take-up progress."""
    entry = await add_bed(hass, module)
    bed = entry.runtime_data.motion
    bed.mark_flat(0)
    now = time.monotonic()
    bed.apply_frame(1, {2: 1000}, now - 5)
    bed.apply_frame(2, {2: 3600}, now - 5)
    entry.runtime_data.async_update_listeners()
    both = hass.states.get(cover_for(hass, 0, "back").entity_id)
    assert both.attributes["motor_travel"] == [
        {
            "direction": 0,
            "ms": 1000,
            "remaining": 0,
            "up": 12000,
            "down": 12000,
            "delay": 1500,
        },
        {
            "direction": 0,
            "ms": 3600,
            "remaining": 0,
            "up": 12000,
            "down": 12000,
            "delay": 1500,
        },
    ]
    assert both.attributes["current_position"] == 19  # Mean of 8.33% and 30%.
