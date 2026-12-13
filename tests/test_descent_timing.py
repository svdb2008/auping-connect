"""Measure full descents at the HTTP module, independently of HA estimates."""

import asyncio
import time

import pytest
from homeassistant.exceptions import HomeAssistantError
from test_integration import button_id, hass_config_dir, press
from test_post_rise_response import wait_for_rises
from test_split_responses import delay_first_read, wait_for_stops
from test_unanswered_alarm import prepare, ring
from test_wake_response import hub, trace

__all__ = ["hass_config_dir", "hub"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


class ReceivedFrames(list):
    """Record when the loopback module has actually read each HTTP request."""

    def __init__(self):
        super().__init__()
        self.received = []

    def append(self, frame):
        self.received.append(time.monotonic())
        super().append(frame)


async def raised_side(hass, hub, monkeypatch, action, target):
    """Give the backrest 200 ms of native lift and 300 ms of additional rise."""
    hub.commands = ReceivedFrames()
    coordinator = await prepare(hass, hub, lift=0.2, delay=0.3, target=target)
    await coordinator.async_set_timing(1, 2, "down", 0.6)
    await coordinator.async_set_timing(1, 3, "down", 0.8)
    if action == "lower_fully":
        await press(hass, button_id(hass, "1_all_up"))
        expected = [(1, {2: 500, 3: 500}), (1, {})]
    else:
        await ring(coordinator, hub, monkeypatch)
        await wait_for_rises(coordinator, hub, (1,))
        up = {2: 300, 3: 500} if target == "All sections" else {2: 300}
        expected = [(1, {}), (1, up), (1, {})]
    await wait_for_stops(coordinator)
    assert trace(hub) == expected
    assert coordinator.motion.percent(1, (2,)) == 100
    return coordinator, expected


@pytest.mark.parametrize(
    ("action", "target"),
    [
        ("snooze_alarm", "Backrest"),
        ("dismiss_alarm", "Backrest"),
        ("snooze_alarm", "All sections"),
        ("dismiss_alarm", "All sections"),
        ("lower_fully", "All sections"),
    ],
)
async def test_delivery_delay_does_not_consume_full_descent(
    hass, hub, monkeypatch, action, target
):
    coordinator, before = await raised_side(hass, hub, monkeypatch, action, target)
    send = coordinator.client.move_signed

    async def delayed_delivery(side, times, **kwargs):
        if times.get(2, 0) < 0:
            await asyncio.sleep(0.2)
        await send(side, times, **kwargs)

    monkeypatch.setattr(coordinator.client, "move_signed", delayed_delivery)
    # A full lower time already includes the native portion. Neither add that
    # lift again nor limit the descent to the extra upward movement.
    down = {2: -600, 3: -800} if target == "All sections" else {2: -600}
    button = button_id(hass, f"1_{action}")
    if action != "lower_fully":
        assert hass.states.get(button).attributes["lower_times_ms"] == {
            str(motor): -ms for motor, ms in down.items()
        }
    await press(hass, button)
    await wait_for_stops(coordinator)
    assert trace(hub) == before + [(1, down), (1, {})]
    received, stopped = hub.commands.received[-2:]
    assert stopped - received >= max(map(abs, down.values())) / 1000
    assert coordinator.motion.is_flat(1, tuple(down))
    assert len(hub.alarm_calls) == (1 if action == "snooze_alarm" else 0)


async def test_user_stop_during_delivery_preempts_descent_timer(hass, hub, monkeypatch):
    """A queued explicit Stop must run as soon as the movement is acknowledged."""
    coordinator, before = await raised_side(
        hass, hub, monkeypatch, "dismiss_alarm", "All sections"
    )
    started, gate = asyncio.Event(), asyncio.Event()
    send = coordinator.client.move_signed

    async def gated_delivery(side, times, **kwargs):
        if times.get(2, 0) < 0:
            started.set()
            await gate.wait()
        await send(side, times, **kwargs)

    monkeypatch.setattr(coordinator.client, "move_signed", gated_delivery)
    async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
        try:
            tasks.create_task(press(hass, button_id(hass, "1_dismiss_alarm")))
            await started.wait()
            version = coordinator._stop_versions[1]
            tasks.create_task(press(hass, button_id(hass, "1_stop")))
            while coordinator._stop_versions[1] == version:
                await asyncio.sleep(0.005)
            assert trace(hub) == before
        finally:
            gate.set()
    assert trace(hub) == before + [(1, {2: -600, 3: -800}), (1, {})]
    received, stopped = hub.commands.received[-2:]
    assert stopped - received < 0.3
    assert coordinator.motion.percent(1, (2,)) > 0
    await asyncio.sleep(0.85)
    assert len(hub.commands) == len(before) + 2


async def test_editing_lower_time_cancels_an_unverified_descent(hass, hub, monkeypatch):
    """Use exactly the times shown at the press, or require a new press."""
    coordinator, before = await raised_side(
        hass, hub, monkeypatch, "dismiss_alarm", "Backrest"
    )
    button = button_id(hass, "1_dismiss_alarm")
    started, gate = delay_first_read(coordinator, monkeypatch)
    task = asyncio.create_task(press(hass, button))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            await coordinator.async_set_timing(1, 2, "down", 0.9)
    finally:
        gate.set()
    with pytest.raises(HomeAssistantError):
        await task
    assert trace(hub) == before
    assert hass.states.get(button).attributes["lower_times_ms"] == {"2": 900}
    await press(hass, button)
    await wait_for_stops(coordinator)
    assert trace(hub) == before + [(1, {2: -900}), (1, {})]
