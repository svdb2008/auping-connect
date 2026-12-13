"""Exercise simultaneous responses to one split-bed wake-up through HA buttons."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from homeassistant.exceptions import HomeAssistantError
from test_alarm_events import EPOCH, set_clock
from test_alarms import alarm_service, device_id_for
from test_calibration_numbers import entity, set_value
from test_cover import cover_for
from test_integration import add_bed, button_id, hass_config_dir, press
from test_wake_response import hub, trace

__all__ = ["hass_config_dir", "hub"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]

SNOOZE = {1: 4, 2: 17}
LOWER_FRAMES = {1: {2: -200}, 2: {2: -400, 3: -600}}


async def ring_both(hass, hub, monkeypatch):
    """Use one real 'bed' scheduling request with two independent calibrations."""
    entry = await add_bed(hass, hub)
    coordinator = entry.runtime_data
    for side in (1, 2):
        await set_value(
            hass, entity(hass, "number", f"{side}_snooze_minutes"), SNOOZE[side]
        )
        for motor, ms in LOWER_FRAMES[side].items():
            await coordinator.async_set_timing(side, motor, "down", -ms / 1000)
        await coordinator.async_set_wake_setting(side, "lift_time", side / 10)
        await coordinator.async_set_wake_setting(side, "rise_delay", (3 + side) / 10)
        if side == 2:
            await coordinator.async_set_wake_setting(
                side, "rise_target", "All sections"
            )
        await coordinator.async_set_wake_setting(side, "full_rise", True)
    coordinator.motion.mark_flat(0)
    set_clock(monkeypatch, EPOCH - 2)
    await alarm_service(
        hass,
        "set_alarm",
        device_id_for(hass, entry),
        side="bed",
        time=datetime.fromtimestamp(EPOCH, UTC).isoformat(),
    )
    [whole] = hub.alarm_calls
    assert whole["cbu"] == "0"
    hub.alarm_calls.clear()
    assert hub.alarm_a_utc == hub.alarm_b_utc == EPOCH
    set_clock(monkeypatch, EPOCH - 0.1)
    await coordinator.async_refresh()
    async with asyncio.timeout(2):
        while any(coordinator.alarm_due(side) != EPOCH for side in (1, 2)):
            await asyncio.sleep(0.005)
    for side in (1, 2):
        state = hass.states.get(button_id(hass, f"{side}_snooze_alarm"))
        assert state.attributes["snooze_minutes"] == SNOOZE[side]
        assert state.attributes["full_rise_at"] is not None
        assert state.attributes["lower_target"] == (
            "Backrest" if side == 1 else "All sections"
        )
    assert not hub.commands
    return coordinator


def delay_first_read(coordinator, monkeypatch):
    """Keep one slot verification pending until the other side has responded."""
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.get_config

    async def slow_first_read():
        if not started.is_set():
            started.set()
            await gate.wait()
        return await real()

    monkeypatch.setattr(coordinator.client, "get_config", slow_first_read)
    return started, gate


@asynccontextmanager
async def pending_button(hass, suffix, started, gate):
    """Run other actions during one delayed request and always release it on exit."""
    async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
        try:
            tasks.create_task(press(hass, button_id(hass, suffix)))
            await started.wait()
            yield tasks
        finally:
            gate.set()


async def wait_for_stops(coordinator):
    async with asyncio.timeout(2):
        while not coordinator.stationary(0):
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("first", "left", "right"),
    [
        (1, "snooze", "snooze"),
        (2, "dismiss", "dismiss"),
        (2, "snooze", "dismiss"),
        (1, "dismiss", "snooze"),
    ],
)
async def test_two_responses_during_slow_read(
    hass, hub, monkeypatch, first, left, right
):
    """Both button presses must cancel their own rises before the first read returns."""
    coordinator = await ring_both(hass, hub, monkeypatch)
    if first == 2:
        # Some modules clear consumed slots, others retain an elapsed timestamp.
        hub.alarm_a_utc = hub.alarm_b_utc = 0
    actions = {1: left, 2: right}
    started, gate = delay_first_read(coordinator, monkeypatch)
    async with pending_button(
        hass, f"{first}_{actions[first]}_alarm", started, gate
    ) as tasks:
        second = 3 - first
        other = button_id(hass, f"{second}_{actions[second]}_alarm")
        tasks.create_task(press(hass, other))
        while any(coordinator.full_rise_at(s) for s in (1, 2)):
            await asyncio.sleep(0.005)
        # Keep the first request blocked past both automatic rise deadlines.
        await asyncio.sleep(0.55)
    await wait_for_stops(coordinator)
    assert len(trace(hub)) == 6
    assert len(hub.alarm_calls) == sum(a == "snooze" for a in actions.values())
    for side, slot in ((1, hub.alarm_a_utc), (2, hub.alarm_b_utc)):
        assert [frame for cbu, frame in trace(hub) if cbu == side] == [
            {},
            LOWER_FRAMES[side],
            {},
        ]
        assert coordinator.alarm_due(side) is None
        back = hass.states.get(cover_for(hass, side, "back").entity_id)
        assert back.attributes["current_position"] == 0
        writes = [q for q in hub.alarm_calls if q["cbu"] == str(side)]
        if actions[side] == "snooze":
            [query] = writes
            assert int(query["time"]) == slot
            assert 0 <= slot - EPOCH - SNOOZE[side] * 60 <= 2
            assert (side, slot) in coordinator._alarm_timers
        else:
            assert not writes and slot in (0, EPOCH)


@pytest.mark.parametrize("override", ["stop", "clear_alarm"])
async def test_newer_command_cancels_waiting_snooze(hass, hub, monkeypatch, override):
    """A queued response must not rearm or move after the user overrides it."""
    coordinator = await ring_both(hass, hub, monkeypatch)
    started, gate = delay_first_read(coordinator, monkeypatch)
    clearing = asyncio.Event()
    real = coordinator.async_alarm

    async def clear(side, epoch):
        assert side == 2 and epoch == 0
        clearing.set()
        await real(side, epoch)

    async def snooze():
        with pytest.raises(HomeAssistantError):
            await press(hass, button_id(hass, "2_snooze_alarm"))

    monkeypatch.setattr(coordinator, "async_alarm", clear)
    async with pending_button(hass, "1_dismiss_alarm", started, gate) as tasks:
        queued = tasks.create_task(snooze())
        while coordinator.full_rise_at(2):
            await asyncio.sleep(0.005)
        assert not queued.done()
        if override == "stop":
            await press(hass, button_id(hass, "2_stop"))
        else:
            tasks.create_task(press(hass, button_id(hass, "2_clear_alarm")))
            await clearing.wait()
    await asyncio.sleep(0.55)
    assert [f for side, f in trace(hub) if side == 1] == [{}, {2: -200}, {}]
    assert [f for side, f in trace(hub) if side != 1] == (
        [{}] if override == "stop" else []
    )
    assert [(q["cbu"], q["time"]) for q in hub.alarm_calls] == (
        [] if override == "stop" else [("2", "0")]
    )
    assert not coordinator._alarm_timers


async def test_response_during_other_sides_motor_write(hass, hub, monkeypatch):
    """A pending left Stop must not consume or reject a right-side response."""
    coordinator = await ring_both(hass, hub, monkeypatch)
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.move_signed

    async def slow_left_stop(side, times, **kwargs):
        await real(side, times, **kwargs)
        if side == 1:
            started.set()
            await gate.wait()

    monkeypatch.setattr(coordinator.client, "move_signed", slow_left_stop)
    async with pending_button(hass, "1_stop", started, gate) as tasks:
        tasks.create_task(press(hass, button_id(hass, "2_dismiss_alarm")))
        while coordinator.full_rise_at(2):
            await asyncio.sleep(0.005)
    await wait_for_stops(coordinator)
    assert trace(hub) == [(1, {}), (2, {}), (2, LOWER_FRAMES[2]), (2, {})]
    assert not hub.alarm_calls
