"""Interrupt full descents using the physical-side Stop and the new press only."""

import asyncio
from time import monotonic

import pytest
from aiohttp import web
from homeassistant.exceptions import HomeAssistantError
from test_cover import cover_action, hold
from test_favourites import action, cover_id
from test_integration import DOMAIN, add_bed, button_id, hass_config_dir, press
from test_stops import StopTestModule, bed, release, wait_for_acknowledgement

__all__ = ["bed", "hass_config_dir"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


class SettlingModule(StopTestModule):
    """Simulate an ACK while the controller still treats a command as stop-only.

    The 200 ms interval is a test assumption, not a measured firmware value.
    """

    lowering = False
    ready = 0.0
    active = None
    ignored = 0

    async def move(self, request):
        result = await super().move(request)
        side, frame = self.frames[-1]
        assert side == 1
        if not frame:
            if self.lowering:
                self.ready = monotonic() + 0.2
            self.lowering = False
            self.active = None
        elif self.lowering or monotonic() < self.ready:
            self.ignored += 1
            self.active = None
        else:
            self.lowering = len(frame) == 2 and all(ms < 0 for ms in frame.values())
            self.active = frame
        return result


@pytest.mark.parametrize(("direction", "ms"), [("up", 1200), ("down", -1200)])
async def test_hold_after_full_descent_engages_controller(
    hass, aiohttp_server, socket_enabled, direction, ms
):
    """A positive response alone does not mean the requested motor started."""
    module = SettlingModule()
    app = web.Application()
    app.router.add_get("/api/config", module.config)
    app.router.add_post("/api/cbu/motor/extended", module.move)
    server = await aiohttp_server(app, host="127.0.0.1")
    module.host = server.make_url("/").authority
    await add_bed(hass, module)
    back = cover_id(hass, 1)
    await action(hass, "mark_flat", back)
    await action(hass, "lower_fully", back)
    await hold(hass, back, direction, "finger")
    assert module.active == {2: ms}
    assert module.ignored == 0
    await hold(hass, back, direction, "finger", renew=True)
    await release(hass, back, "finger")
    assert module.frames == [
        (1, {2: -12000, 3: -10000}),
        (1, {}),
        (1, {2: ms}),
        (1, {2: ms}),
        (1, {}),
    ]
    assert module.active is None


async def test_back_expired_while_legs_lower_and_old_deadline_does_not_stop_hold(
    hass, bed
):
    left = cover_id(hass, 1)
    await action(hass, "lower_fully", left)
    await asyncio.sleep(0.66)
    await hold(hass, left, "up", "finger")
    assert bed.frames == [(1, {2: -600, 3: -900}), (1, {}), (1, {2: 1200})]
    await asyncio.sleep(0.12)
    assert hass.states.get(left).state == "opening"
    await release(hass, left, "finger")
    assert 0 < hass.states.get(left).attributes["estimated_ms"] < 400
    assert bed.frames[3:] == [(1, {})]


@pytest.mark.parametrize("cancel", ["release", "stop", "outage", "unload"])
async def test_interruption_during_settle_does_not_restart(hass, bed, cancel):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data
    left = cover_id(hass, 1)
    await action(hass, "mark_flat", left)
    await action(hass, "lower_fully", left)
    takeover = asyncio.create_task(hold(hass, left, "up", "finger"))
    await bed.wait_for_frames(2)
    await wait_for_acknowledgement(hass)
    assert hass.states.get(left).attributes["estimated_ms"] == 0
    assert not hass.states.get(left).attributes["moving"]
    assert not entry.runtime_data.stationary(1)
    if cancel == "release":
        await release(hass, left, "finger")
    elif cancel == "stop":
        await cover_action(hass, left, "stop_cover")
    elif cancel == "outage":
        bed.config_status = 503
        await entry.runtime_data.async_refresh()
    else:
        await hass.config_entries.async_unload(entry.entry_id)
    await takeover
    assert bed.frames == [(1, {2: -600, 3: -900}), (1, {})]
    assert not coordinator._takeovers


async def test_unrelated_expiry_during_settle_has_no_effect_on_new_press(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    for motor in (2, 3):
        await entry.runtime_data.async_set_timing(2, motor, "down", 0.1)
    left = cover_id(hass, 1)
    await action(hass, "lower_fully", cover_id(hass, 0))
    await hold(hass, left, "up", "new")
    assert bed.frames[2:] == [(1, {}), (2, {}), (1, {2: 1200})]
    await release(hass, left, "new")
    assert bed.frames[-1] == (1, {})


async def test_broadcast_takeover_keeps_one_stop_and_honours_newer_press(hass, bed):
    both = cover_id(hass, 0)
    await action(hass, "lower_fully", both)
    early = asyncio.create_task(hold(hass, both, "up", "first"))
    await bed.wait_for_frames(2)
    await wait_for_acknowledgement(hass)
    await hold(hass, both, "down", "second")
    await early
    await release(hass, both, "first")
    assert bed.frames == [(0, {2: -600, 3: -900}), (0, {}), (0, {2: -1200})]
    await release(hass, both, "second")
    assert bed.frames[3:] == [(0, {})]


@pytest.mark.parametrize("lift_finger", [True, False])
async def test_press_during_unacknowledged_descent(hass, bed, lift_finger):
    left = cover_id(hass, 1)
    bed.allow_move_response = asyncio.Event()
    starting = asyncio.create_task(action(hass, "lower_fully", left))
    try:
        await bed.wait_for_frames(1)
        takeover = asyncio.create_task(hold(hass, left, "up", "finger"))
        await asyncio.sleep(0.02)
        if lift_finger:
            end = asyncio.create_task(release(hass, left, "finger"))
            await asyncio.sleep(0.02)
    finally:
        bed.allow_move_response.set()
    await asyncio.gather(starting, takeover)
    if lift_finger:
        await end
        assert bed.frames[1:] == [(1, {})]
    else:
        assert bed.frames[1:] == [(1, {}), (1, {2: 1200})]
        await release(hass, left, "finger")


async def test_pre_stop_failure_cancels_hold(hass, bed):
    left = cover_id(hass, 1)
    await action(hass, "lower_fully", left)
    bed.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await hold(hass, left, "down", "failed")
    bed.acknowledge = True
    assert bed.frames[1:] == [(1, {})]
    assert hass.states.get(left).attributes["estimated_ms"] is None
    with pytest.raises(HomeAssistantError):
        await hold(hass, left, "down", "failed", renew=True)
    await cover_action(hass, left, "stop_cover")


@pytest.mark.parametrize("kind", ["button", "cover", "percentage"])
async def test_native_movement_interrupts_once(hass, bed, kind):
    left = cover_id(hass, 1)
    await action(hass, "mark_flat", left)
    await action(hass, "lower_fully", left)
    if kind == "button":
        await press(hass, button_id(hass, "1_back_up"))
        duration = 75
    elif kind == "cover":
        await cover_action(hass, left, "open_cover")
        duration = 400
    else:
        await cover_action(hass, left, "set_cover_position", position=50)
        duration = 200
    assert await bed.wait_for_frames(4) == [
        (1, {2: -600, 3: -900}),
        (1, {}),
        (1, {2: duration}),
        (1, {}),
    ]


async def test_release_while_interrupt_stop_is_unacknowledged(hass, bed):
    left = cover_id(hass, 1)
    await action(hass, "lower_fully", left)
    bed.allow_stop_response = asyncio.Event()
    takeover = asyncio.create_task(hold(hass, left, "up", "finger"))
    try:
        await bed.wait_for_frames(2)
        cancel = asyncio.create_task(release(hass, left, "finger"))
        await asyncio.sleep(0.03)
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(takeover, cancel)
    assert bed.frames == [(1, {2: -600, 3: -900}), (1, {})]


@pytest.mark.parametrize("endpoint", ["close_cover", "set_cover_position"])
async def test_takeover_at_zero_does_not_duplicate_stop(hass, bed, endpoint):
    left = cover_id(hass, 1)
    await action(hass, "mark_flat", left)
    await action(hass, "lower_fully", left)
    data = {"position": 0} if endpoint == "set_cover_position" else {}
    await cover_action(hass, left, endpoint, **data)
    assert bed.frames == [(1, {2: -600, 3: -900}), (1, {})]


async def test_unrelated_stop_in_flight_does_not_break_renewal(hass, bed):
    left = cover_id(hass, 1)
    right = cover_id(hass, 2)
    await action(hass, "lower_fully", cover_id(hass, 0))
    await hold(hass, left, "up", "finger")
    bed.allow_stop_response = asyncio.Event()
    other_stop = asyncio.create_task(cover_action(hass, right, "stop_cover"))
    try:
        await bed.wait_for_frames(4)
        pulse = asyncio.create_task(hold(hass, left, "up", "finger", renew=True))
        await asyncio.sleep(0.03)
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(other_stop, pulse)
    await release(hass, left, "finger")
    assert bed.frames == [
        (0, {2: -600, 3: -900}),
        (1, {}),
        (1, {2: 1200}),
        (2, {}),
        (1, {2: 1200}),
        (1, {}),
    ]
