"""Check explicit stop frames and stop-before-reverse sequencing on the wire."""

import asyncio
import json
from dataclasses import dataclass

import pytest
import pytest_asyncio
from aiohttp import web
from homeassistant.exceptions import HomeAssistantError
from test_cover import cover_action, cover_for, hold
from test_integration import (
    DOMAIN,
    BedModule,
    add_bed,
    button_id,
    hass_config_dir,
    press,
)

__all__ = ["hass_config_dir"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def decode_frame(raw):
    """Keep the addressed CBU and actual nonzero signed motor durations."""
    payload = json.loads(raw)
    bounded = {}
    for key, command in payload.items():
        if key == "CBU":
            continue
        action, duration = command["Action"], command["TimeInMs"]
        if action == 0:
            assert duration == 0
        else:
            assert action in (1, 2) and 0 < duration <= 30000
            bounded[int(key.removeprefix("motor_"))] = (
                duration if action == 1 else -duration
            )
    return payload["CBU"], bounded


@dataclass
class StopTestModule(BedModule):
    """Allow the test to delay the module's actual HTTP acknowledgement of Stop."""

    allow_stop_response: asyncio.Event | None = None
    allow_move_response: asyncio.Event | None = None

    @property
    def frames(self):
        return [decode_frame(raw) for raw in self.commands]

    async def move(self, request):
        response = await super().move(request)
        gate = (
            self.allow_move_response if self.frames[-1][1] else self.allow_stop_response
        )
        if gate is not None:
            await gate.wait()
        return response

    async def wait_for_frames(self, count):
        async with asyncio.timeout(3):
            while len(self.commands) < count:
                await asyncio.sleep(0.005)
        return self.frames


@pytest_asyncio.fixture
async def bed(hass, aiohttp_server, socket_enabled):
    module = StopTestModule()
    app = web.Application()
    app.router.add_get("/api/config", module.config)
    app.router.add_post("/api/cbu/motor/extended", module.move)
    server = await aiohttp_server(app, host="127.0.0.1")
    module.host = server.make_url("/").authority
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, "duration_ms": 75},
        options={
            "travel_ms": {"2": [400, 600], "3": [800, 900]},
            "start_delay_ms": {"2": 0, "3": 0},
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return module


async def wait_for_acknowledgement(hass):
    """The simulator receives the body just before HA processes its reply."""
    [entry] = hass.config_entries.async_entries(DOMAIN)
    async with asyncio.timeout(3):
        while entry.runtime_data.command_pending:
            await asyncio.sleep(0.001)


async def timed_move(hass, cbu, duration):
    await hass.services.async_call(
        DOMAIN,
        "move_for",
        {"entity_id": button_id(hass, f"{cbu}_back_up"), "duration_ms": duration},
        blocking=True,
    )


async def test_endpoint_and_partial_position_use_remaining_stroke_and_stop(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    assert hass.states.get(back).state == "unknown"
    await cover_action(hass, back, "open_cover")
    assert await bed.wait_for_frames(2) == [(1, {2: 400}), (1, {})]
    await wait_for_acknowledgement(hass)
    await cover_action(hass, back, "open_cover")
    assert bed.frames[-1] == (1, {})
    await cover_action(hass, back, "set_cover_position", position=50)
    assert (await bed.wait_for_frames(5))[-2:] == [(1, {2: -300}), (1, {})]
    await wait_for_acknowledgement(hass)
    await cover_action(hass, back, "close_cover")
    assert (await bed.wait_for_frames(7))[-2:] == [(1, {2: -300}), (1, {})]
    assert len(bed.commands) == 7


async def test_nudge_and_overlapping_independent_sides_stop_separately(hass, bed):
    await press(hass, button_id(hass, "1_back_up"))
    await timed_move(hass, 2, 220)
    assert await bed.wait_for_frames(4) == [
        (1, {2: 75}),
        (2, {2: 220}),
        (1, {}),
        (2, {}),
    ]


async def test_pre_stop_acknowledged_before_reversing(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, back, "open_cover")
    bed.allow_stop_response = asyncio.Event()
    reverse = asyncio.create_task(cover_action(hass, back, "close_cover"))
    try:
        assert await bed.wait_for_frames(2) == [(1, {2: 400}), (1, {})]
        # The HTTP request is still in flight. Its pending response gates the next write.
        assert not reverse.done()
        await asyncio.sleep(0.025)
        assert len(bed.commands) == 2
    finally:
        bed.allow_stop_response.set()
        await reverse
    side, times = bed.frames[2]
    assert side == 1 and -600 <= times[2] < 0
    assert (await bed.wait_for_frames(4))[3] == (1, {})


async def test_rejected_pre_stop_prevents_reverse(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, back, "open_cover")
    bed.acknowledge = False
    try:
        with pytest.raises(HomeAssistantError):
            await cover_action(hass, back, "close_cover")
        assert bed.frames[:2] == [(1, {2: 400}), (1, {})]
        assert all(not commands for _, commands in bed.frames[1:])
    finally:
        bed.acknowledge = True


async def test_group_uses_hardware_per_motor_timers_and_one_final_stop(hass, bed):
    group = cover_for(hass, 1, "all").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": group}, blocking=True
    )
    await cover_action(hass, group, "set_cover_position", position=50)
    # The module itself stops motor 2 after 200 ms. Reissuing the same frame
    # while motor 3 is still running would restart the remaining stroke.
    await asyncio.sleep(0.27)
    assert bed.frames == [(1, {2: 200, 3: 400})]
    assert await bed.wait_for_frames(2) == [(1, {2: 200, 3: 400}), (1, {})]
    await wait_for_acknowledgement(hass)
    assert hass.states.get(group).attributes["current_position"] == 50


async def test_hold_renewal_extends_the_deadline_and_lost_release_stops(
    hass, bed, monkeypatch
):
    monkeypatch.setattr("custom_components.auping_connect.coordinator.PULSE_MS", 180)
    back = cover_for(hass, 1, "back").entity_id
    await hold(hass, back, "up", "held-arrow")
    await asyncio.sleep(0.085)
    await hold(hass, back, "up", "held-arrow", renew=True)
    await asyncio.sleep(0.115)  # Past the original expiry, still within the renewal.
    assert bed.frames == [(1, {2: 180}), (1, {2: 180})]
    assert (await bed.wait_for_frames(3))[-1] == (1, {})
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "up", "held-arrow", renew=True)
    assert len(bed.commands) == 3


async def test_partial_target_ignores_visual_delay_and_still_stops(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "start_delay_ms": {"2": 100, "3": 0}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    back = cover_for(hass, 1, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": back}, blocking=True
    )
    await cover_action(hass, back, "set_cover_position", position=50)
    # A 50% target is 200 ms into the 400-ms motor stroke, including take-up.
    assert await bed.wait_for_frames(2) == [(1, {2: 200}), (1, {})]
    await wait_for_acknowledgement(hass)
    assert hass.states.get(back).attributes["current_position"] == 50


async def test_reversal_from_other_button_and_retry_after_failed_stop(hass, bed):
    up = button_id(hass, "1_back_up")
    down = button_id(hass, "1_back_down")
    await press(hass, up)
    await press(hass, down)
    assert bed.frames == [(1, {2: 75}), (1, {}), (1, {2: -75})]
    bed.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await press(hass, up)
    assert bed.frames[-1] == (1, {})
    bed.acknowledge = True
    await press(hass, up)
    assert bed.frames[-2:] == [(1, {}), (1, {2: 75})]
    assert (await bed.wait_for_frames(7))[-1] == (1, {})


async def test_manual_stop_during_pre_stop_cancels_reverse_and_reuses_ack(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, back, "open_cover")
    bed.allow_stop_response = asyncio.Event()
    reverse = asyncio.create_task(cover_action(hass, back, "close_cover"))
    try:
        assert await bed.wait_for_frames(2) == [(1, {2: 400}), (1, {})]
        stop = asyncio.create_task(cover_action(hass, back, "stop_cover"))
        await asyncio.sleep(0.035)
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(reverse, stop)
    assert bed.frames == [(1, {2: 400}), (1, {})]


async def test_unload_stops_active_section_and_cancels_deadline(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await timed_move(hass, 1, 200)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert bed.frames == [(1, {2: 200}), (1, {})]
    await asyncio.sleep(0.25)
    assert len(bed.frames) == 2


async def release(hass, cover, token):
    await hass.services.async_call(
        DOMAIN, "release", {"entity_id": cover, "token": token}, blocking=True
    )


@pytest.mark.parametrize("delay_stop_ack", [False, True])
async def test_explicit_stop_then_down_survives_old_browser_release(
    hass, bed, delay_stop_ack
):
    back = cover_for(hass, 1, "back").entity_id
    await hold(hass, back, "up", "previous-press")
    if delay_stop_ack:
        bed.allow_stop_response = asyncio.Event()
        stop = asyncio.create_task(cover_action(hass, back, "stop_cover"))
        try:
            assert await bed.wait_for_frames(2) == [(1, {2: 1200}), (1, {})]
            down = asyncio.create_task(hold(hass, back, "down", "current-press"))
            await asyncio.sleep(0.035)
            assert not down.done(), repr(down.exception())
            assert len(bed.commands) == 2
        finally:
            bed.allow_stop_response.set()
            await stop
        await down
    else:
        await cover_action(hass, back, "stop_cover")
        await hold(hass, back, "down", "current-press")
    assert bed.frames == [(1, {2: 1200}), (1, {}), (1, {2: -1200})]

    await release(hass, back, "previous-press")
    await release(hass, cover_for(hass, 1, "legs").entity_id, "current-press")
    assert len(bed.frames) == 3
    assert hass.states.get(back).state == "closing"
    await release(hass, back, "current-press")
    await release(hass, back, "current-press")
    assert bed.frames == [(1, {2: 1200}), (1, {}), (1, {2: -1200}), (1, {})]
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "down", "current-press", renew=True)
    assert len(bed.frames) == 4


async def test_release_before_pending_stop_ack_cancels_fresh_press(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await hold(hass, back, "up", "first")
    bed.allow_stop_response = asyncio.Event()
    stop = asyncio.create_task(cover_action(hass, back, "stop_cover"))
    try:
        await bed.wait_for_frames(2)
        down = asyncio.create_task(hold(hass, back, "down", "quick-tap"))
        await asyncio.sleep(0.02)
        released = asyncio.create_task(release(hass, back, "quick-tap"))
        await asyncio.sleep(0.02)
        assert bed.frames == [(1, {2: 1200}), (1, {})]
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(stop, down, released)
    with pytest.raises(HomeAssistantError):
        await hold(hass, back, "down", "quick-tap", renew=True)
    assert bed.frames == [(1, {2: 1200}), (1, {})]


async def test_native_close_waits_for_stop_ack_and_ignores_old_release(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await hold(hass, back, "up", "old-hold")
    bed.allow_stop_response = asyncio.Event()
    stop = asyncio.create_task(cover_action(hass, back, "stop_cover"))
    try:
        await bed.wait_for_frames(2)
        down = asyncio.create_task(cover_action(hass, back, "close_cover"))
        await asyncio.sleep(0.025)
        assert not down.done(), repr(down.exception())
        assert bed.frames == [(1, {2: 1200}), (1, {})]
    finally:
        bed.allow_stop_response.set()
    await asyncio.gather(stop, down)
    await release(hass, back, "old-hold")
    assert bed.frames == [(1, {2: 1200}), (1, {}), (1, {2: -600})]
    assert (await bed.wait_for_frames(4))[-1] == (1, {})


async def test_unconfirmed_stop_rejects_waiting_down(hass, bed):
    back = cover_for(hass, 1, "back").entity_id
    await cover_action(hass, back, "open_cover")
    bed.acknowledge = False
    bed.allow_stop_response = asyncio.Event()
    stop = asyncio.create_task(cover_action(hass, back, "stop_cover"))
    try:
        await bed.wait_for_frames(2)
        down = asyncio.create_task(cover_action(hass, back, "close_cover"))
        await asyncio.sleep(0.025)
    finally:
        bed.allow_stop_response.set()
    try:
        with pytest.raises(HomeAssistantError):
            await stop
        with pytest.raises(HomeAssistantError):
            await down
        assert bed.frames == [(1, {2: 400}), (1, {})]
    finally:
        bed.acknowledge = True


async def test_queued_old_deadline_cannot_stop_new_acknowledged_frame(hass, bed):
    await timed_move(hass, 1, 100)
    bed.allow_move_response = asyncio.Event()
    newer = asyncio.create_task(timed_move(hass, 1, 350))
    try:
        await bed.wait_for_frames(2)
        # The previous 100-ms stop task wakes up behind the pending HTTP response.
        await asyncio.sleep(0.14)
        assert len(bed.frames) == 2
    finally:
        bed.allow_move_response.set()
        await newer
    await asyncio.sleep(0.045)
    assert bed.frames == [(1, {2: 100}), (1, {2: 350})]
    assert (await bed.wait_for_frames(3))[2] == (1, {})


async def test_group_release_and_expiry_do_not_steal_superseded_side(hass, bed):
    both = cover_for(hass, 0, "back").entity_id
    left = cover_for(hass, 1, "back").entity_id
    await hold(hass, both, "up", "old-group")
    await hold(hass, left, "down", "new-left")
    assert bed.frames == [(0, {2: 1200}), (1, {}), (1, {2: -1200})]
    # The group press still owns the right side. The current press owns the left.
    await release(hass, both, "old-group")
    assert bed.frames[-1] == (2, {})
    await release(hass, both, "old-group")
    await release(hass, both, "new-left")  # The token alone does not grant ownership.
    assert len(bed.frames) == 4
    await asyncio.sleep(0.425)
    assert len(bed.frames) == 4
    assert hass.states.get(left).state == "closing"
    assert await bed.wait_for_frames(5) == [
        (0, {2: 1200}),
        (1, {}),
        (1, {2: -1200}),
        (2, {}),
        (1, {}),
    ]
    await release(hass, left, "new-left")
    assert len(bed.frames) == 5
