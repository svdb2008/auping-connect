"""Answer alarms through HA buttons during and after the automatic full rise."""

import asyncio
import time

import pytest
from homeassistant.exceptions import HomeAssistantError
from test_alarm_events import EPOCH, set_clock
from test_integration import button_id, hass_config_dir, press
from test_split_responses import (
    LOWER_FRAMES,
    SNOOZE,
    delay_first_read,
    pending_button,
    ring_both,
    wait_for_stops,
)
from test_unanswered_alarm import prepare, ring
from test_wake_response import hub, trace

__all__ = ["hass_config_dir", "hub"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def wait_for_rises(coordinator, hub, sides):
    """Wait for each pre-rise Stop and acknowledged upward command."""
    async with asyncio.timeout(2):
        while (
            len(hub.commands) < 2 * len(sides)
            or coordinator.command_pending
            or any(coordinator.full_rise_at(side) for side in sides)
        ):
            await asyncio.sleep(0.005)
    for side in sides:
        assert coordinator.motion.moving(side)


def check_buttons(hass, side, due, *, active=False):
    for action in ("snooze", "dismiss"):
        state = hass.states.get(button_id(hass, f"{side}_{action}_alarm"))
        assert state.attributes["due_utc"] == due
        assert state.attributes["full_rise_at"] is None
        assert state.attributes["full_rise_active"] is active


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
@pytest.mark.parametrize("stage", ["backrest", "legs_only", "completed"])
async def test_answer_automatic_rise(hass, hub, monkeypatch, action, stage):
    """Stop a live rise once or reuse its timed Stop, then lower the chosen sections."""
    if stage == "backrest":
        hub.cbu_type, hub.bed_type = 31, 30  # Single backrest
        target, up = "Backrest", {2: 400}
    else:
        hub.sync = 1
        target = "All sections"
        up = {3: 500} if stage == "legs_only" else {2: 400, 3: 500}
    coordinator = await prepare(hass, hub, (0,), target=target)
    # Keep the descent active across the original rise's Stop deadline.
    await coordinator.async_set_timing(0, 2, "down", 0.6)
    if stage == "legs_only":
        # A reversal check on the backrest alone would miss this active rise.
        coordinator.motion.apply_frame(0, {2: 500}, time.monotonic() - 1)
    await ring(coordinator, hub, monkeypatch, (0,))
    await wait_for_rises(coordinator, hub, (0,))
    check_buttons(hass, 0, EPOCH, active=True)
    control = button_id(hass, f"0_{action}_alarm")
    assert hass.states.get(control).attributes["lower_target"] == target
    before = [(0, {}), (0, up)]
    if stage == "completed":
        await wait_for_stops(coordinator)
        check_buttons(hass, 0, EPOCH)
        before.append((0, {}))
        assert coordinator.motion.percent(0, (2,)) == 100
        hub.alarm_a_utc = hub.alarm_b_utc = 0  # One-shot slot consumed by firmware.
        await coordinator.async_refresh()
        check_buttons(hass, 0, EPOCH)
    assert trace(hub) == before
    await press(hass, control)
    await wait_for_stops(coordinator)
    check_buttons(hass, 0, None)
    with pytest.raises(HomeAssistantError):
        await press(hass, control)
    down = {2: -600} if stage == "backrest" else {2: -600, 3: -300}
    assert trace(hub) == [(0, {}), (0, up), (0, {}), (0, down), (0, {})]
    assert coordinator.motion.is_flat(0, tuple(down))
    if action == "snooze":
        [query] = hub.alarm_calls
        assert query["cbu"] == "0"
        assert (0, int(query["time"])) in coordinator._alarm_timers
    else:
        assert not hub.alarm_calls


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
@pytest.mark.parametrize(
    ("cbu_type", "bed_type", "side", "down"),
    [
        (33, 38, 2, {1: -400, 2: -200, 3: -300}),  # Right 3M, left 2M
        (22, 21, 0, {1: -400, 2: -200, 3: -300, 4: -100, 5: -500}),  # Royal 5M
    ],
)
async def test_all_fitted_sections_after_full_rise(
    hass, hub, monkeypatch, action, cbu_type, bed_type, side, down
):
    """Include auxiliary motors and wait for the slowest section before Stop."""
    hub.cbu_type, hub.bed_type = cbu_type, bed_type
    coordinator = await prepare(hass, hub, (side,), target="All sections", known=False)
    for motor, ms in down.items():
        await coordinator.async_set_timing(side, motor, "down", -ms / 1000)
    await ring(coordinator, hub, monkeypatch, (side,))
    await wait_for_rises(coordinator, hub, (side,))
    await wait_for_stops(coordinator)
    assert all(coordinator.motion.percent(side, (motor,)) == 100 for motor in down)
    await press(hass, button_id(hass, f"{side}_{action}_alarm"))
    await wait_for_stops(coordinator)
    assert trace(hub) == [
        (side, {}),
        (side, dict.fromkeys(down, 500)),
        (side, {}),
        (side, down),
        (side, {}),
    ]
    assert coordinator.motion.is_flat(side, tuple(down))
    assert [query["cbu"] for query in hub.alarm_calls] == (
        [str(side)] if action == "snooze" else []
    )


@pytest.mark.parametrize("together", [False, True])
async def test_answer_two_active_rises(hass, hub, monkeypatch, together):
    """A split wake-up keeps independent controls and settings after both rises start."""
    coordinator = await ring_both(hass, hub, monkeypatch)
    await wait_for_rises(coordinator, hub, (1, 2))
    for side in (1, 2):
        check_buttons(hass, side, EPOCH, active=True)
    left = button_id(hass, "1_snooze_alarm")
    right = button_id(hass, "2_snooze_alarm" if together else "2_dismiss_alarm")
    if together:
        await asyncio.gather(press(hass, right), press(hass, left))
    else:
        await press(hass, left)
        check_buttons(hass, 1, None)
        check_buttons(hass, 2, EPOCH, active=True)
        assert coordinator.motion.moving(2)
        assert hub.alarm_b_utc == EPOCH
        assert sum(cbu == 2 for cbu, _ in trace(hub)) == 2
        await press(hass, right)
    await wait_for_stops(coordinator)
    assert len(trace(hub)) == 10
    for side in (1, 2):
        check_buttons(hass, side, None)
        frames = [frame for cbu, frame in trace(hub) if cbu == side]
        assert set(frames[1]) == ({2} if side == 1 else {2, 3})
        assert all(ms > 0 for ms in frames[1].values())
        assert frames == [{}, frames[1], {}, LOWER_FRAMES[side], {}]
        assert coordinator.motion.is_flat(side, tuple(LOWER_FRAMES[side]))
    assert sorted(int(q["cbu"]) for q in hub.alarm_calls) == (
        [1, 2] if together else [1]
    )
    for query in hub.alarm_calls:
        side, slot = int(query["cbu"]), int(query["time"])
        assert 0 <= slot - EPOCH - SNOOZE[side] * 60 <= 2
        assert (side, slot) in coordinator._alarm_timers


@pytest.mark.parametrize("delayed_frame", [2, 3], ids=["rising", "timed_stop"])
async def test_response_crosses_motor_ack(hass, hub, monkeypatch, delayed_frame):
    """Wait for a rise or its Stop to be confirmed without sending a second Stop."""
    coordinator = await prepare(hass, hub)
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.move_signed

    async def delayed_ack(*args, **kwargs):
        await real(*args, **kwargs)
        if len(hub.commands) == delayed_frame:
            started.set()
            await gate.wait()

    monkeypatch.setattr(coordinator.client, "move_signed", delayed_ack)
    await ring(coordinator, hub, monkeypatch)
    try:
        async with asyncio.timeout(3):
            await started.wait()
            press_task = asyncio.create_task(
                press(hass, button_id(hass, "1_dismiss_alarm"))
            )
            while not coordinator._responding:
                await asyncio.sleep(0.005)
            assert len(hub.commands) == delayed_frame
    finally:
        gate.set()
    await press_task
    await wait_for_stops(coordinator)
    assert trace(hub) == [(1, {}), (1, {2: 400}), (1, {}), (1, {2: -300}), (1, {})]


async def test_stop_both_rises_before_first_alarm_read_finishes(hass, hub, monkeypatch):
    """The second Stop must not wait behind verification of the first alarm."""
    coordinator = await ring_both(hass, hub, monkeypatch)
    await wait_for_rises(coordinator, hub, (1, 2))
    started, gate = delay_first_read(coordinator, monkeypatch)
    async with pending_button(hass, "1_snooze_alarm", started, gate) as tasks:
        assert trace(hub)[-1] == (1, {})
        tasks.create_task(press(hass, button_id(hass, "2_dismiss_alarm")))
        while not coordinator.stationary(0):
            await asyncio.sleep(0.005)
        assert trace(hub)[-2:] == [(1, {}), (2, {})]
        assert not hub.alarm_calls
    await wait_for_stops(coordinator)
    assert [query["cbu"] for query in hub.alarm_calls] == ["1"]


@pytest.mark.parametrize("override", ["manual_move", "failed_stop", "replacement"])
async def test_no_stale_snooze_after_rise(hass, hub, monkeypatch, override):
    """Do not lower or rearm if another command took over or Stop failed."""
    coordinator = await prepare(hass, hub)
    await ring(coordinator, hub, monkeypatch)
    await wait_for_rises(coordinator, hub, (1,))
    if override == "manual_move":
        await press(hass, button_id(hass, "1_legs_up"))
        check_buttons(hass, 1, None)
    elif override == "replacement":
        hub.alarm_a_utc = EPOCH + 900
    else:
        hub.acknowledge = False
    before = trace(hub)
    try:
        with pytest.raises(HomeAssistantError):
            await press(hass, button_id(hass, "1_snooze_alarm"))
    finally:
        hub.acknowledge = True
    assert trace(hub) == before + ([] if override == "manual_move" else [(1, {})])
    assert not hub.alarm_calls
    await wait_for_stops(coordinator)
    if override == "replacement":
        assert hub.alarm_a_utc == EPOCH + 900
    if override == "failed_stop":
        # A later confirmed timed Stop allows an explicit retry.
        check_buttons(hass, 1, EPOCH)
        await press(hass, button_id(hass, "1_dismiss_alarm"))
        await wait_for_stops(coordinator)
        assert trace(hub)[-2:] == [(1, {2: -300}), (1, {})]


@pytest.mark.parametrize("expired", [False, True])
async def test_maximum_rise_delay_leaves_time_to_respond(
    hass, hub, monkeypatch, expired
):
    """Even a 30-minute delay allows a fresh, bounded response window."""
    coordinator = await prepare(hass, hub, delay=1800)
    await ring(coordinator, hub, monkeypatch)
    original = coordinator._due[1]
    await asyncio.sleep(0.15)  # Let the native motion estimate finish.
    set_clock(monkeypatch, EPOCH + 1800)
    await coordinator._unanswered_alarm(1, EPOCH, coordinator._rises[1])
    assert original.timer.cancelled()
    coordinator._expire_alarm(1, EPOCH, original.expires)
    await wait_for_stops(coordinator)
    assert trace(hub) == [(1, {}), (1, {2: 400}), (1, {})]
    set_clock(monkeypatch, EPOCH + (3601 if expired else 3599))
    button = button_id(hass, "1_dismiss_alarm")
    if expired:
        with pytest.raises(HomeAssistantError):
            await press(hass, button)
        assert len(hub.commands) == 3
    else:
        assert coordinator.alarm_due(1) == EPOCH
        await press(hass, button)
        await wait_for_stops(coordinator)
        assert trace(hub)[-2:] == [(1, {2: -300}), (1, {})]
