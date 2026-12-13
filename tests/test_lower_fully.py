"""Verify whole-side lowering over HTTP on standalone, shared and split bases."""

import asyncio

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from test_cover import cover_action
from test_favourites import action, cover_id
from test_integration import DOMAIN, add_bed, button_id, hass_config_dir, module, press
from test_stops import bed, decode_frame, wait_for_acknowledgement

__all__ = ["bed", "hass_config_dir", "module"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


@pytest.mark.parametrize("side", [0, 1, 2])
async def test_lower_from_unknown_to_referenced_flat(hass, bed, side):
    cover = cover_id(hass, side)
    assert hass.states.get(cover).attributes["estimated_ms"] is None
    button = button_id(hass, f"{side}_lower_fully")
    await press(hass, button)
    assert bed.frames == [(side, {2: -600, 3: -900})]
    with pytest.raises(HomeAssistantError, match="stopped"):
        await press(hass, button)
    # Each motor has its own hardware deadline. Only the last needs a Stop.
    assert await bed.wait_for_frames(2) == [(side, {2: -600, 3: -900}), (side, {})]
    await wait_for_acknowledgement(hass)
    for physical in (1, 2):
        state = hass.states.get(cover_id(hass, physical, "all"))
        assert state.attributes.get("current_position") == (
            0 if side in (0, physical) else None
        )
        assert not state.attributes["moving"]


async def test_recover_stale_zero_without_renewals(hass, bed):
    left = cover_id(hass, 1, "legs")
    await action(hass, "mark_flat", left)
    assert not bed.frames
    await action(hass, "lower_fully", left)
    assert hass.states.get(left).attributes["moving"]
    assert bed.frames == [(1, {2: -600, 3: -900})]
    await cover_action(hass, left, "stop_cover")
    assert not hass.states.get(left).attributes["moving"]
    await asyncio.sleep(0.95)
    assert bed.frames == [(1, {2: -600, 3: -900}), (1, {})]


async def test_stop_interrupted_descent_never_invents_zero(hass, bed):
    left = cover_id(hass, 1)
    await action(hass, "lower_fully", left)
    await cover_action(hass, left, "stop_cover")
    assert hass.states.get(left).attributes["estimated_ms"] is None
    await cover_action(hass, left, "open_cover")
    await bed.wait_for_frames(4)
    await wait_for_acknowledgement(hass)
    await action(hass, "lower_fully", left)
    await asyncio.sleep(0.06)
    await cover_action(hass, left, "stop_cover")
    assert 0 < hass.states.get(left).attributes["current_position"] < 100
    assert bed.frames[-2:] == [(1, {2: -600, 3: -900}), (1, {})]


async def test_stop_supersedes_unsent_second_side(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.async_set_timing(2, 2, "down", 1.2)
    both = cover_id(hass, 0)
    bed.allow_move_response = asyncio.Event()
    lower = asyncio.create_task(action(hass, "lower_fully", both))
    try:
        assert await bed.wait_for_frames(1) == [(1, {2: -600, 3: -900})]
        stop = asyncio.create_task(cover_action(hass, both, "stop_cover"))
        await asyncio.sleep(0.03)
    finally:
        bed.allow_move_response.set()
    await asyncio.gather(lower, stop)
    assert bed.frames == [(1, {2: -600, 3: -900}), (0, {})]


async def test_mixed_layout_per_side_times(hass, module):
    module.bed_type = 38  # Left 2M, right 3M.
    entry = await add_bed(hass, module)
    for side, motor, seconds in (
        (1, 2, 0.1),
        (1, 3, 0.2),
        (2, 1, 0.3),
        (2, 2, 0.4),
        (2, 3, 0.5),
    ):
        await entry.runtime_data.async_set_timing(side, motor, "down", seconds)
    # Even a right-only section selected on Both addresses the whole bed.
    await action(hass, "lower_fully", cover_id(hass, 0, "head"))
    async with asyncio.timeout(3):
        while not entry.runtime_data.stationary(0):
            await asyncio.sleep(0.01)
    assert [decode_frame(raw) for raw in module.commands] == [
        (1, {2: -100, 3: -200}),
        (2, {1: -300, 2: -400, 3: -500}),
        (1, {}),
        (2, {}),
    ]
    assert entry.runtime_data.motion.is_flat(0, (1, 2, 3))


@pytest.mark.parametrize(
    ("cbu", "layout", "sync", "channels"),
    [
        (31, 30, 0, {2: -12000}),
        (33, 38, 1, {2: -12000, 3: -10000}),
        (22, 21, 0, {1: -8000, 2: -12000, 3: -10000, 4: -6000, 5: -10000}),
    ],
)
async def test_single_or_synchronized_layout(hass, module, cbu, layout, sync, channels):
    module.cbu_type, module.bed_type, module.sync = cbu, layout, sync
    await add_bed(hass, module)
    await press(hass, button_id(hass, "0_lower_fully"))
    await press(hass, button_id(hass, "0_stop"))
    assert [decode_frame(raw) for raw in module.commands] == [(0, channels), (0, {})]


async def test_requires_all_section_permissions(hass, bed, hass_read_only_user):
    left = cover_id(hass, 1)
    button = button_id(hass, "1_lower_fully")
    hass_read_only_user.groups = [
        Group("Only back", {"entities": {"entity_ids": {left: True, button: True}}})
    ]
    for domain, operation, target in (
        (DOMAIN, "lower_fully", left),
        ("button", "press", button),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                domain,
                operation,
                {"entity_id": target},
                blocking=True,
                context=Context(user_id=hass_read_only_user.id),
            )
    with pytest.raises(HomeAssistantError):
        await action(hass, "lower_fully", [left, cover_id(hass, 2)])
    assert not bed.frames
