"""Reproduce split-side and unconfirmed-write races through Home Assistant."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from test_calibration_numbers import entity, set_value
from test_cover import cover_action, cover_for, hold
from test_integration import DOMAIN, hass_config_dir
from test_stops import bed, release, timed_move

__all__ = ["bed", "hass_config_dir"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def test_right_stop_does_not_remove_ownership_of_inflight_left_hold(hass, bed):
    left = cover_for(hass, 1, "back").entity_id
    right = cover_for(hass, 2, "back").entity_id
    bed.allow_move_response = asyncio.Event()
    move = asyncio.create_task(hold(hass, left, "up", "left-press"))
    try:
        await bed.wait_for_frames(1)
        stop = asyncio.create_task(cover_action(hass, right, "stop_cover"))
        await asyncio.sleep(0.02)
    finally:
        bed.allow_move_response.set()
    await asyncio.gather(move, stop)
    await release(hass, left, "left-press")
    assert bed.frames == [(1, {2: 1200}), (2, {}), (1, {})]


async def test_right_stop_does_not_cancel_pending_left_reversal(hass, bed):
    left = cover_for(hass, 1, "back").entity_id
    right = cover_for(hass, 2, "back").entity_id
    await cover_action(hass, left, "open_cover")
    bed.allow_stop_response = asyncio.Event()
    reverse = asyncio.create_task(cover_action(hass, left, "close_cover"))
    try:
        await bed.wait_for_frames(2)
        stop = asyncio.create_task(cover_action(hass, right, "stop_cover"))
        await asyncio.sleep(0.02)
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(reverse, stop)
    assert (1, {2: -600}) in bed.frames
    assert (2, {}) in bed.frames
    await cover_action(hass, left, "stop_cover")


async def test_right_stop_failure_does_not_block_left_followup_move(hass, bed):
    right = cover_for(hass, 2, "back").entity_id
    left = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, right, "open_cover")
    bed.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await cover_action(hass, right, "stop_cover")
    bed.acknowledge = True
    await cover_action(hass, left, "open_cover")
    previous = len(bed.commands)
    bed.allow_stop_response = asyncio.Event()
    stop_left = asyncio.create_task(cover_action(hass, left, "stop_cover"))
    try:
        await bed.wait_for_frames(previous + 1)
        lower_left = asyncio.create_task(cover_action(hass, left, "close_cover"))
        await asyncio.sleep(0.02)
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(stop_left, lower_left)
    assert bed.frames[previous:] == [(1, {}), (1, {2: -600})]
    await cover_action(hass, left, "stop_cover")


async def test_unload_stops_a_side_whose_previous_stop_was_unconfirmed(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    left = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, left, "open_cover")
    bed.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await cover_action(hass, left, "stop_cover")
    bed.acknowledge = True
    previous = len(bed.commands)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert bed.frames[previous:] == [(1, {})]


@pytest.mark.parametrize("operation", ["explicit_stop", "hold_release"])
async def test_failed_early_stop_keeps_a_final_stop_attempt(
    hass, bed, monkeypatch, operation
):
    left = cover_for(hass, 1, "back").entity_id
    if operation == "explicit_stop":
        await timed_move(hass, 1, 200)
    else:
        monkeypatch.setattr(
            "custom_components.auping_connect.coordinator.PULSE_MS", 200
        )
        await hold(hass, left, "up", "released")
    bed.acknowledge = False
    with pytest.raises(HomeAssistantError):
        if operation == "explicit_stop":
            await cover_action(hass, left, "stop_cover")
        else:
            await release(hass, left, "released")
    previous = len(bed.commands)
    bed.acknowledge = True
    await bed.wait_for_frames(previous + 1)
    assert bed.frames[previous:] == [(1, {})]


@pytest.mark.parametrize("operation", ["mark_flat", "change_calibration"])
async def test_uncertain_stop_does_not_count_as_stationary(hass, bed, operation):
    left = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, left, "open_cover")
    bed.acknowledge = False
    try:
        with pytest.raises(HomeAssistantError):
            await cover_action(hass, left, "stop_cover")
        with pytest.raises(HomeAssistantError):
            if operation == "mark_flat":
                await hass.services.async_call(
                    DOMAIN, "mark_flat", {"entity_id": left}, blocking=True
                )
            else:
                await set_value(hass, entity(hass, "number", "1_2_up_seconds"), 0.6)
    finally:
        bed.acknowledge = True
    assert "current_position" not in hass.states.get(left).attributes
    assert float(hass.states.get(entity(hass, "number", "1_2_up_seconds")).state) == 0.4


async def test_lost_first_move_ack_and_unsent_recovery_stop_still_get_final_zero(
    hass, bed, monkeypatch
):
    from custom_components.auping_connect.api import AupingConnectionError

    [entry] = hass.config_entries.async_entries(DOMAIN)
    original = entry.runtime_data.client.move_signed
    attempts = 0

    async def lose_ack_then_drop_stop(cbu, times, *, channel_count):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            assert not any(times.values())
            raise AupingConnectionError("Recovery Stop could not reach the module")
        await original(cbu, times, channel_count=channel_count)
        if attempts == 1:
            raise AupingConnectionError("Movement reached the module, reply was lost")

    monkeypatch.setattr(
        entry.runtime_data.client, "move_signed", lose_ack_then_drop_stop
    )
    with pytest.raises(HomeAssistantError):
        await timed_move(hass, 1, 200)
    # Recovery sends only a zero. The nonzero command never gets replayed.
    assert await bed.wait_for_frames(2) == [(1, {2: 200}), (1, {})]


async def test_replacement_at_same_address_never_receives_old_timed_stop(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await timed_move(hass, 1, 120)
    bed.mac = "02:11:22:33:44:99"
    await entry.runtime_data.async_refresh()
    assert not entry.runtime_data.last_update_success
    await asyncio.sleep(0.18)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert bed.frames == [(1, {2: 120})]


async def test_module_replaced_during_reversal_never_receives_reverse_frame(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    left = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, left, "open_cover")
    bed.allow_stop_response = asyncio.Event()
    reverse = asyncio.create_task(cover_action(hass, left, "close_cover"))
    try:
        await bed.wait_for_frames(2)
        bed.mac = "02:11:22:33:44:99"
        await entry.runtime_data.async_refresh()
        assert not entry.runtime_data.last_update_success
    finally:
        bed.allow_stop_response.set()
    # A rejected or superseded request may return without an additional command.
    (result,) = await asyncio.gather(reverse, return_exceptions=True)
    assert result is None or isinstance(result, HomeAssistantError)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert bed.frames == [(1, {2: 400}), (1, {})]


async def test_expired_unrenewed_press_never_starts_after_slow_pre_stop(
    hass, bed, monkeypatch
):
    monkeypatch.setattr("custom_components.auping_connect.coordinator.PULSE_MS", 100)
    left = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, left, "open_cover")
    bed.allow_stop_response = asyncio.Event()
    reverse = asyncio.create_task(hold(hass, left, "down", "expired-before-start"))
    try:
        await bed.wait_for_frames(2)
        await asyncio.sleep(0.16)
    finally:
        bed.allow_stop_response.set()
    (result,) = await asyncio.gather(reverse, return_exceptions=True)
    assert result is None or isinstance(result, HomeAssistantError)
    assert bed.frames == [(1, {2: 400}), (1, {})]
    with pytest.raises(HomeAssistantError):
        await hold(hass, left, "down", "expired-before-start", renew=True)


async def mixed_group(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    bed.bed_type = 38  # Left has two motors, right has three.
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "second_base": "3m", "layout_codes": [33, 38, 0]}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    return cover_for(hass, 0, "all").entity_id


async def test_released_mixed_group_never_starts_second_side(hass, bed):
    both = await mixed_group(hass, bed)
    bed.allow_move_response = asyncio.Event()
    start = asyncio.create_task(hold(hass, both, "up", "both-press"))
    try:
        await bed.wait_for_frames(1)
        released = asyncio.create_task(release(hass, both, "both-press"))
        await asyncio.sleep(0.02)
    finally:
        bed.allow_move_response.set()
    await asyncio.gather(start, released)
    assert [frame for frame in bed.frames if frame[1]] == [(1, {2: 1200, 3: 1200})]
    assert any(side in (0, 1) and not commands for side, commands in bed.frames[1:])


async def test_delayed_second_bank_respects_absolute_hold_deadline(
    hass, bed, monkeypatch
):
    both = await mixed_group(hass, bed)
    monkeypatch.setattr("custom_components.auping_connect.coordinator.PULSE_MS", 400)
    monkeypatch.setattr(
        "custom_components.auping_connect.coordinator.MAX_DURATION", 500
    )
    await hold(hass, both, "up", "long-press")
    await asyncio.sleep(0.18)
    bed.allow_move_response = asyncio.Event()
    renewal = asyncio.create_task(hold(hass, both, "up", "long-press", renew=True))
    try:
        await bed.wait_for_frames(3)
        await asyncio.sleep(0.1)
    finally:
        bed.allow_move_response.set()
    await renewal
    left, right = bed.frames[2:]
    assert left[0] == 1 and right[0] == 2
    # Both banks share the same absolute deadline measured from the first press.
    # Time spent awaiting the left acknowledgement is no longer available to the right.
    assert 0 < right[1][2] <= left[1][2] - 80
    await release(hass, both, "long-press")
