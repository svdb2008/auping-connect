"""Recall saved motor targets directly from arbitrary known positions."""

import asyncio

import pytest
from custom_components.auping_connect.layout import controls_for_layout
from custom_components.auping_connect.motion import MotionTracker
from homeassistant.exceptions import HomeAssistantError
from test_cover import cover_action
from test_favourites import action, cover_id, raise_for
from test_integration import DOMAIN, button_id, hass_config_dir, press
from test_motion import clock
from test_stops import bed, wait_for_acknowledgement

__all__ = ["bed", "clock", "hass_config_dir"]


@pytest.mark.parametrize("synchronized", [False, True])
def test_absolute_targets_include_endpoints_and_sub_percent_positions(
    clock, synchronized
):
    base = "royal5"
    tracker = MotionTracker(
        controls_for_layout(base, base if synchronized else "none", synchronized),
        {"1": [5000, 8000], "2": [10000, 12000], "3": [6000, 9000]},
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {1: 5000, 2: 10000, 3: 10, 4: 456, 5: 1}, clock.now)
    clock.now += 12
    # Motor 3's target and starting point both display 0%. Motor 4 already matches.
    # Motor 5's old favourite exceeds the current full travel and must be capped.
    saved = {0: {1: 0, 2: 6250, 3: 27, 4: 456, 5: 12000}}
    frames = tracker.recall_plan(saved)
    assert frames == {0: {1: -8000, 2: -4500, 3: 17, 4: 0, 5: 9999}}
    tracker.apply_frame(0, frames[0], clock.now)
    clock.now += 12
    assert tracker.position(0) == {1: 0, 2: 6250, 3: 27, 4: 456, 5: 10000}
    assert tracker.recall_plan(saved) == {}


def test_recall_from_fractional_position_does_not_nudge_just_saved_pose(clock):
    tracker = MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [100, 10000]}
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 75}, clock.now)
    clock.now += 1
    tracker.apply_frame(0, {2: -60}, clock.now)
    clock.now += 1
    saved = tracker.favourite_frames(0)
    assert saved == {0: {2: 74}}  # Internal position is 74.4 ms.
    assert tracker.recall_plan(saved) == {}
    assert tracker.recall_plan({0: {2: 50}}) == {0: {2: -2440}}


def test_unpaired_motor_and_legacy_flat_target_on_both(clock):
    tracker = MotionTracker(controls_for_layout("1m", "2m", False))
    tracker.mark_flat(0)
    tracker.apply_frame(1, {2: 3000}, clock.now)
    tracker.apply_frame(2, {2: 3000, 3: 6000}, clock.now)
    clock.now += 10
    common = {2: 3000, 3: 0}
    assert tracker.recall_plan({1: common, 2: common}) == {2: {2: 0, 3: -6000}}
    # The unpaired motor must never be broadcast to the left.
    common[3] = 8000
    assert tracker.recall_plan({1: common, 2: common}) == {2: {2: 0, 3: 2000}}


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_button_recall_mixed_directions_one_frame_one_stop(hass, bed):
    back, legs = (cover_id(hass, 1, section) for section in ("back", "legs"))
    await action(hass, "mark_flat", back)
    await cover_action(hass, back, "set_cover_position", position=25)
    await bed.wait_for_frames(2)
    await wait_for_acknowledgement(hass)
    await cover_action(hass, legs, "set_cover_position", position=50)
    await bed.wait_for_frames(4)
    await wait_for_acknowledgement(hass)
    await action(hass, "save_favourite", back)
    await cover_action(
        hass, cover_id(hass, 1, "all"), "set_cover_position", position=75
    )
    await bed.wait_for_frames(6)
    await wait_for_acknowledgement(hass)
    await cover_action(hass, legs, "set_cover_position", position=25)
    await bed.wait_for_frames(8)
    await wait_for_acknowledgement(hass)
    # 75% -> 25% of 600 ms down, 25% -> 50% of 800 ms up.
    await press(hass, button_id(hass, "1_recall_favourite"))
    assert (await bed.wait_for_frames(10))[8:] == [(1, {2: -300, 3: 200}), (1, {})]
    await wait_for_acknowledgement(hass)
    assert hass.states.get(back).attributes["current_position"] == 25
    assert hass.states.get(legs).attributes["current_position"] == 50
    await action(hass, "recall_favourite", legs)
    assert len(bed.frames) == 10


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_both_recalls_different_poses_and_skips_an_idle_side(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.async_set_timing(2, 2, "up", 0.8)
    both, left, right = (cover_id(hass, cbu) for cbu in (0, 1, 2))
    await action(hass, "mark_flat", both)
    await cover_action(hass, both, "set_cover_position", position=50)
    await bed.wait_for_frames(4)
    await wait_for_acknowledgement(hass)
    await action(hass, "save_favourite", both)
    await cover_action(hass, left, "set_cover_position", position=25)
    await cover_action(hass, right, "set_cover_position", position=75)
    await bed.wait_for_frames(8)
    await wait_for_acknowledgement(hass)
    attrs = hass.states.get(both).attributes
    assert attrs["current_position"] == 50 and attrs["sides_differ"]
    assert attrs["favourite_recall_ready"] and not attrs["favourite_ready"]
    await action(hass, "recall_favourite", both)
    assert (await bed.wait_for_frames(12))[8:] == [
        (1, {2: 100}),
        (2, {2: -150}),
        (1, {}),
        (2, {}),
    ]
    await wait_for_acknowledgement(hass)
    assert hass.states.get(both).attributes["side_positions"]["back"] == (50, 50)
    await raise_for(hass, 2, "back", 80)
    await bed.wait_for_frames(14)
    await wait_for_acknowledgement(hass)
    await action(hass, "recall_favourite", both)
    assert (await bed.wait_for_frames(16))[14:] == [(2, {2: -60}), (2, {})]


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_both_checks_unknown_second_side_before_moving_first(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    both = cover_id(hass, 0)
    await action(hass, "mark_flat", both)
    await raise_for(hass, 0, "back", 75)
    await bed.wait_for_frames(2)
    await wait_for_acknowledgement(hass)
    await action(hass, "save_favourite", both)
    await action(hass, "mark_flat", both)
    entry.runtime_data.motion.invalidate_lift(2)
    entry.runtime_data.async_update_listeners()
    assert not hass.states.get(both).attributes["favourite_recall_ready"]
    with pytest.raises(HomeAssistantError, match="unknown section"):
        await action(hass, "recall_favourite", both)
    assert len(bed.frames) == 2
    # A fully raised endpoint alone can restore this section's reference.
    await cover_action(hass, cover_id(hass, 2), "open_cover")
    await bed.wait_for_frames(4)
    await wait_for_acknowledgement(hass)
    assert hass.states.get(both).attributes["favourite_recall_ready"]
    await action(hass, "recall_favourite", both)
    assert (await bed.wait_for_frames(8))[4:] == [
        (1, {2: 75}),
        (2, {2: -488}),
        (1, {}),
        (2, {}),
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_interrupt_recall_then_resume_from_partial_position(hass, bed):
    both = cover_id(hass, 0)
    await action(hass, "mark_flat", both)
    await raise_for(hass, 0, "back", 300)
    await bed.wait_for_frames(2)
    await wait_for_acknowledgement(hass)
    await action(hass, "save_favourite", both)
    await action(hass, "mark_flat", both)
    await action(hass, "recall_favourite", both)
    await asyncio.sleep(0.08)
    with pytest.raises(HomeAssistantError, match="stopped"):
        await action(hass, "recall_favourite", both)
    await cover_action(hass, both, "stop_cover")
    partial = hass.states.get(both).attributes["estimated_ms"]
    assert 0 < partial < 300
    await action(hass, "recall_favourite", both)
    assert (await bed.wait_for_frames(6))[2:] == [
        (0, {2: 300}),
        (0, {}),
        (0, {2: 300 - partial}),
        (0, {}),
    ]
    await wait_for_acknowledgement(hass)
    assert hass.states.get(both).attributes["estimated_ms"] == 300
