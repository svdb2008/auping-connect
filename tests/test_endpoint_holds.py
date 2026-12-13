"""Verify manual card holds at estimated endpoints using actual HA service calls."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from test_cover import cover_action, cover_for, hold
from test_integration import DOMAIN, add_bed, hass_config_dir, module
from test_stops import bed, decode_frame, release, wait_for_acknowledgement

__all__ = ["bed", "hass_config_dir", "module"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def mark_flat(hass, entity_id):
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": entity_id}, blocking=True
    )


@pytest.mark.parametrize(
    ("direction", "endpoint", "native_command", "signed_pulse"),
    [("down", 0, "close_cover", -1200), ("up", 100, "open_cover", 1200)],
)
async def test_manual_hold_moves_at_a_known_endpoint(
    hass, bed, direction, endpoint, native_command, signed_pulse
):
    back = cover_for(hass, 1, "back").entity_id
    await mark_flat(hass, back)
    if endpoint == 100:
        await cover_action(hass, back, "open_cover")
        assert await bed.wait_for_frames(2) == [(1, {2: 400}), (1, {})]
        await wait_for_acknowledgement(hass)
    assert hass.states.get(back).attributes["current_position"] == endpoint

    before = len(bed.frames)
    await cover_action(hass, back, native_command)
    assert bed.frames[before:] == [(1, {})]
    await hold(hass, back, direction, "press")
    await hold(hass, back, direction, "press", renew=True)
    assert hass.states.get(back).attributes["current_position"] == endpoint
    assert hass.states.get(back).attributes["moving"] is True
    await release(hass, back, "press")
    assert bed.frames[before:] == [
        (1, {}),
        (1, {2: signed_pulse}),
        (1, {2: signed_pulse}),
        (1, {}),
    ]
    assert hass.states.get(back).attributes["current_position"] == endpoint
    assert hass.states.get(back).attributes["moving"] is False


async def test_hold_crosses_estimated_endpoint_without_stopping(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await mark_flat(hass, back)
    await hold(hass, back, "up", "raise")
    # This motor is calibrated to reach the top after 400 ms. Its lease is 1200 ms.
    async with asyncio.timeout(1):
        while hass.states.get(back).attributes["current_position"] != 100:
            await asyncio.sleep(0.01)
    assert bed.frames == [(1, {2: 1200})]
    assert hass.states.get(back).attributes["moving"] is True
    await hold(hass, back, "up", "raise", renew=True)
    await release(hass, back, "raise")
    assert bed.frames == [(1, {2: 1200}), (1, {2: 1200}), (1, {})]
    assert hass.states.get(back).attributes["current_position"] == 100


async def test_reversing_an_endpoint_hold_stops_before_changing_direction(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await mark_flat(hass, back)
    await hold(hass, back, "down", "lower")
    await hold(hass, back, "up", "raise")
    assert bed.frames == [(1, {2: -1200}), (1, {}), (1, {2: 1200})]
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "down", "lower", renew=True)
    await release(hass, back, "lower")
    assert len(bed.frames) == 3
    await release(hass, back, "raise")
    assert bed.frames[3:] == [(1, {})]


async def test_endpoint_hold_expires_at_total_limit_and_requires_fresh_press(
    hass, bed, monkeypatch
):
    # Scale both constants to exercise the absolute limit within a fraction of a second.
    monkeypatch.setattr("custom_components.auping_connect.coordinator.PULSE_MS", 250)
    monkeypatch.setattr(
        "custom_components.auping_connect.coordinator.MAX_DURATION", 350
    )
    back = cover_for(hass, 2, "back").entity_id
    await mark_flat(hass, back)
    await hold(hass, back, "down", "expired")
    await asyncio.sleep(0.15)
    await hold(hass, back, "down", "expired", renew=True)
    first, renewed, stop = await bed.wait_for_frames(3)
    assert first == (2, {2: -250})
    assert renewed[0] == 2 and 0 < -renewed[1][2] <= 205
    assert stop == (2, {})
    await wait_for_acknowledgement(hass)
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "down", "expired", renew=True)
    await hold(hass, back, "down", "new")
    await release(hass, back, "expired")
    assert bed.frames[3:] == [(2, {2: -250})]
    await release(hass, back, "new")
    assert bed.frames[3:] == [(2, {2: -250}), (2, {})]


async def test_both_all_hold_drives_only_fitted_motors_on_unequal_halves(hass, module):
    module.bed_type = 38  # Left has back/legs, right has head/back/legs.
    await add_bed(hass, module)
    both = cover_for(hass, 0, "all").entity_id
    await mark_flat(hass, both)
    await hold(hass, both, "down", "both")
    expected = [(1, {2: -1200, 3: -1200}), (2, {1: -1200, 2: -1200, 3: -1200})]
    assert [decode_frame(raw) for raw in module.commands] == expected

    left = cover_for(hass, 1, "back").entity_id
    await hold(hass, left, "down", "left")
    await hold(hass, both, "down", "both", renew=True)
    await release(hass, both, "both")
    assert [decode_frame(raw) for raw in module.commands] == [
        *expected,
        (1, {2: -1200}),
        expected[1],
        (2, {}),
    ]
    assert hass.states.get(left).attributes["moving"] is True
    await release(hass, left, "left")
    assert decode_frame(module.commands[-1]) == (1, {})
