"""Simulate native alarm movement and the guarded Home Assistant follow-up."""

import asyncio
import time
from datetime import datetime

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from test_alarm_entities import entity
from test_alarm_events import EPOCH, set_clock
from test_alarms import device_id_for
from test_cover import cover_for
from test_integration import DOMAIN, add_bed, button_id, hass_config_dir, press
from test_wake_response import hub, trace

__all__ = ["hass_config_dir", "hub"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def prepare(
    hass,
    hub,
    sides=(1,),
    *,
    lift=0.1,
    delay=0.2,
    target="Backrest",
    enabled=True,
    known=True,
):
    entry = await add_bed(hass, hub)
    coordinator = entry.runtime_data
    for side in sides:
        for motor in range(1, 6):
            if coordinator.motion.travel_ms(motor, 1, side) is None:
                continue
            await coordinator.async_set_timing(side, motor, "delay", 0.0)
            await coordinator.async_set_timing(side, motor, "up", 0.5)
            await coordinator.async_set_timing(side, motor, "down", 0.3)
        await coordinator.async_set_wake_setting(side, "lift_time", lift)
        await coordinator.async_set_wake_setting(side, "rise_delay", delay)
        await coordinator.async_set_wake_setting(side, "rise_target", target)
        await coordinator.async_set_wake_setting(side, "full_rise", enabled)
    if known:
        coordinator.motion.mark_flat(0)
    return coordinator


async def ring(coordinator, hub, monkeypatch, sides=(1,)):
    hub.alarm_a_utc = EPOCH if 0 in sides or 1 in sides else 0
    hub.alarm_b_utc = EPOCH if 0 in sides or 2 in sides else 0
    set_clock(monkeypatch, EPOCH - 0.08)
    await coordinator.async_refresh()
    async with asyncio.timeout(2):
        while any(coordinator.alarm_due(side) is None for side in sides):
            await asyncio.sleep(0.005)
    assert not hub.commands and not hub.alarm_calls


@pytest.mark.parametrize(
    ("start", "end"), [(None, None), (0, 40), (100, 60), (450, 100)]
)
async def test_native_lift_from_existing_estimate(hass, hub, monkeypatch, start, end):
    coordinator = await prepare(
        hass, hub, lift=0.2, enabled=False, known=start is not None
    )
    if start:
        coordinator.motion.apply_frame(1, {2: start, 3: 50}, time.monotonic() - 1)
    await ring(coordinator, hub, monkeypatch)
    back = cover_for(hass, 1, "back").entity_id
    assert hass.states.get(back).state == "opening"
    await asyncio.sleep(0.29)
    attrs = hass.states.get(back).attributes
    assert attrs.get("current_position") == end
    assert not attrs["moving"]
    assert coordinator.motion.motor_ms(1, 3) == (50 if start else start)
    assert coordinator.motion.motor_ms(2, 2) == (0 if start is not None else None)
    assert coordinator.full_rise_at(1) is None
    assert not hub.commands and not hub.alarm_calls


@pytest.mark.parametrize(
    ("side", "target"), [(1, "Backrest"), (2, "All sections"), (0, "All sections")]
)
async def test_only_alarm_target_rises_once_at_minimum_delay(
    hass, hub, monkeypatch, side, target
):
    if side == 0:
        hub.sync = 1
    coordinator = await prepare(hass, hub, (side,), target=target, delay=0.1)
    coordinator.motion.apply_frame(side, {2: 100, 3: 200}, time.monotonic() - 1)
    await ring(coordinator, hub, monkeypatch, (side,))
    response = button_id(hass, f"{side}_dismiss_alarm")
    when = hass.states.get(response).attributes["full_rise_at"]
    assert datetime.fromisoformat(when).timestamp() == pytest.approx(
        EPOCH + 0.1, abs=0.06, rel=0
    )
    hub.alarm_a_utc = hub.alarm_b_utc = 0  # one-shot alarm consumed
    await asyncio.sleep(0.56)
    motors = {2: 300, 3: 300} if target == "All sections" else {2: 300}
    assert trace(hub) == [(side, {}), (side, motors), (side, {})]
    assert coordinator.motion.percent(side, (2,)) == 100
    assert coordinator.motion.percent(side, (3,)) == (
        100 if target == "All sections" else 40
    )
    assert hass.states.get(response).attributes["full_rise_at"] is None
    assert not hub.alarm_calls
    await coordinator.async_refresh()
    assert not coordinator._rises and not coordinator._runs


async def test_mixed_sides_can_rise_independently_at_same_deadline(
    hass, hub, monkeypatch
):
    hub.bed_type = 34  # left backrest only, right backrest and legs
    coordinator = await prepare(hass, hub, (1, 2), target="All sections")
    await ring(coordinator, hub, monkeypatch, (1, 2))
    await asyncio.sleep(0.85)
    assert len(trace(hub)) == 6
    for side, motors in [(1, {2: 400}), (2, {2: 400, 3: 500})]:
        assert [frame for cbu, frame in trace(hub) if cbu == side] == [{}, motors, {}]
    assert not coordinator._rises and not coordinator._runs


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
@pytest.mark.parametrize(
    ("target", "enabled", "down"),
    [
        ("All sections", True, {2: -300, 3: -300}),
        ("All sections", False, {2: -300}),
        ("Backrest", True, {2: -300}),
    ],
)
async def test_response_during_native_motion_prevents_rise(
    hass, hub, monkeypatch, action, target, enabled, down
):
    coordinator = await prepare(
        hass, hub, lift=0.2, delay=0.3, target=target, enabled=enabled
    )
    coordinator.motion.apply_frame(1, {3: 250}, time.monotonic() - 1)
    await ring(coordinator, hub, monkeypatch)
    button = button_id(hass, f"1_{action}_alarm")
    assert hass.states.get(button).attributes["lower_target"] == (
        target if enabled else "Backrest"
    )
    await press(hass, button)
    await asyncio.sleep(0.46)
    assert trace(hub) == [(1, {}), (1, down), (1, {})]
    assert coordinator.motion.motor_ms(1, 2) == 0
    assert coordinator.motion.motor_ms(1, 3) == (0 if 3 in down else 250)
    assert not coordinator._rises
    assert len(hub.alarm_calls) == (1 if action == "snooze" else 0)


@pytest.mark.parametrize(
    "change",
    [
        "stop",
        "move",
        "edit",
        "disable",
        "reload",
        "offline",
        "replaced",
        "clear",
        "late",
        "wrong_module",
    ],
)
async def test_never_replay_cancelled_or_unverified_rise(
    hass, hub, monkeypatch, change
):
    coordinator = await prepare(hass, hub)
    await ring(coordinator, hub, monkeypatch)
    expected = []
    if change == "stop":
        await press(hass, button_id(hass, "1_stop"))
        expected = [(1, {})]
    elif change == "move":
        await press(hass, button_id(hass, "1_legs_up"))
        await press(hass, button_id(hass, "1_stop"))
        expected = [(1, {}), (1, {3: 500}), (1, {})]
    elif change == "edit":
        await coordinator.async_set_wake_setting(1, "rise_target", "All sections")
    elif change == "disable":
        await coordinator.async_set_wake_setting(1, "full_rise", False)
        await coordinator.async_set_wake_setting(1, "full_rise", True)
    elif change == "reload":
        assert await hass.config_entries.async_reload(coordinator.entry.entry_id)
    elif change == "offline":
        hub.config_status = 503
        await coordinator.async_refresh()
        hub.config_status = 200
        await coordinator.async_refresh()
    elif change == "replaced":
        hub.alarm_a_utc = EPOCH + 2000
    elif change == "clear":
        await coordinator.async_alarm(1, 0)
    elif change == "late":
        set_clock(monkeypatch, EPOCH + 10)
    else:
        hub.mac = "00:11:22:33:44:55"
    await asyncio.sleep(0.35)
    assert trace(hub) == expected
    assert not coordinator._rises


@pytest.mark.parametrize("change", ["disable", "dismiss", "stop"])
async def test_cancel_during_pre_rise_stop(hass, hub, monkeypatch, change):
    coordinator = await prepare(hass, hub)
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.move_signed

    async def slow_stop(*args, **kwargs):
        await real(*args, **kwargs)
        started.set()
        await gate.wait()

    monkeypatch.setattr(coordinator.client, "move_signed", slow_stop)
    await ring(coordinator, hub, monkeypatch)
    try:
        async with asyncio.timeout(2):
            await started.wait()
            assert trace(hub) == [(1, {})]
            if change == "disable":
                await coordinator.async_set_wake_setting(1, "full_rise", False)
            else:
                button = "1_stop" if change == "stop" else "1_dismiss_alarm"
                task = asyncio.create_task(press(hass, button_id(hass, button)))
                while coordinator._rises:
                    await asyncio.sleep(0.005)
    finally:
        gate.set()
    if change != "disable":
        await task
    await asyncio.sleep(0.4)
    expected = [(1, {}), (1, {2: -300}), (1, {})] if change == "dismiss" else [(1, {})]
    assert trace(hub) == expected


@pytest.mark.parametrize("action", ["snooze", "set_alarm", "set_value"])
async def test_armed_alarm_requires_rights_on_every_selected_cover(
    hass, hub, monkeypatch, hass_read_only_user, action
):
    coordinator = await prepare(hass, hub, target="All sections")
    wake = entity(hass, "datetime", "1_wake_up_time")
    back = cover_for(hass, 1, "back").entity_id
    snooze = button_id(hass, "1_snooze_alarm")
    hass_read_only_user.groups = [
        Group(
            "Back only",
            {"entities": {"entity_ids": {wake: True, back: True, snooze: True}}},
        )
    ]
    if action == "snooze":
        await ring(coordinator, hub, monkeypatch)
        domain, service, data = "button", "press", {"entity_id": snooze}
    elif action == "set_alarm":
        domain, service, data = (
            DOMAIN,
            "set_alarm",
            {
                "device_id": device_id_for(hass, coordinator.entry),
                "side": "left",
                "time": "2030-01-01T10:00:00Z",
            },
        )
    else:
        domain, service, data = (
            "datetime",
            "set_value",
            {"entity_id": wake, "datetime": "2030-01-01T10:00:00Z"},
        )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            domain,
            service,
            data,
            context=Context(user_id=hass_read_only_user.id),
            blocking=True,
        )
    assert not hub.alarm_calls and not hub.commands


async def test_clear_crossing_deadline_cannot_create_new_rise(hass, hub, monkeypatch):
    coordinator = await prepare(hass, hub)
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.set_alarm

    async def slow_clear(*args):
        started.set()
        await gate.wait()
        await real(*args)

    monkeypatch.setattr(coordinator.client, "set_alarm", slow_clear)
    hub.alarm_a_utc = EPOCH
    set_clock(monkeypatch, EPOCH - 0.18)
    await coordinator.async_refresh()
    task = asyncio.create_task(coordinator.async_alarm(1, 0))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            while coordinator.alarm_due(1) is None:
                await asyncio.sleep(0.01)
            assert not coordinator._rises
            await asyncio.sleep(0.3)
    finally:
        gate.set()
        await task
    assert hub.alarm_a_utc == 0
    assert not hub.commands


async def test_stop_one_side_does_not_cancel_other_countdown(hass, hub, monkeypatch):
    coordinator = await prepare(hass, hub, (1, 2))
    await ring(coordinator, hub, monkeypatch, (1, 2))
    await press(hass, button_id(hass, "1_stop"))
    await asyncio.sleep(0.76)
    assert trace(hub) == [(1, {}), (2, {}), (2, {2: 400}), (2, {})]


async def test_unanswered_rise_from_unknown_uses_full_bounded_stroke(
    hass, hub, monkeypatch
):
    coordinator = await prepare(hass, hub, known=False)
    await ring(coordinator, hub, monkeypatch)
    await asyncio.sleep(0.87)
    assert trace(hub) == [(1, {}), (1, {2: 500}), (1, {})]
    assert coordinator.motion.percent(1, (2,)) == 100
    assert coordinator.motion.percent(1, (3,)) is None


async def test_external_clear_before_wake_cancels_both_lifts(hass, hub, monkeypatch):
    coordinator = await prepare(hass, hub)
    set_clock(monkeypatch, EPOCH - 4.5)
    hub.alarm_a_utc = EPOCH
    await coordinator.async_refresh()
    assert coordinator._alarm_check is not None
    hub.alarm_a_utc = 0
    async with asyncio.timeout(3):
        while coordinator._alarm_timers:
            await asyncio.sleep(0.01)
    assert not coordinator._alarm_check
    assert not coordinator._rises and not hub.commands


async def test_missing_last_read_skips_unattended_movement(hass, hub, monkeypatch):
    coordinator = await prepare(hass, hub)
    set_clock(monkeypatch, EPOCH - 50)
    hub.alarm_a_utc = EPOCH
    await coordinator.async_refresh()
    # Host slept through the final schedule check.
    set_clock(monkeypatch, EPOCH)
    coordinator._alarm_due(1, EPOCH)
    assert coordinator.alarm_due(1) == EPOCH
    assert not coordinator._rises and not hub.commands


async def test_alarm_enabled_after_scheduling_gets_last_check(hass, hub, monkeypatch):
    coordinator = await prepare(hass, hub, enabled=False)
    set_clock(monkeypatch, EPOCH - 60)
    hub.alarm_a_utc = EPOCH
    await coordinator.async_refresh()
    assert coordinator._alarm_check is None
    await coordinator.async_set_wake_setting(1, "full_rise", True)
    assert coordinator._alarm_check is not None
    await coordinator.async_set_wake_setting(1, "full_rise", False)
    assert coordinator._alarm_check is None


async def test_other_rise_waits_for_slow_dismissal_write(hass, hub, monkeypatch):
    """The unanswered side keeps its own deadline while the first side is busy."""
    coordinator = await prepare(hass, hub, (1, 2), delay=0.2)
    await coordinator.async_set_wake_setting(2, "rise_target", "All sections")
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.move_signed

    async def hold_left_reply(side, times, **kwargs):
        await real(side, times, **kwargs)
        if side == 1 and times:
            started.set()
            await gate.wait()

    monkeypatch.setattr(coordinator.client, "move_signed", hold_left_reply)
    await ring(coordinator, hub, monkeypatch, (1, 2))
    async with asyncio.TaskGroup() as tasks:
        try:
            async with asyncio.timeout(2):
                tasks.create_task(press(hass, button_id(hass, "1_dismiss_alarm")))
                await started.wait()
                await asyncio.sleep(0.35)
                assert coordinator.full_rise_at(2) is not None
                assert not any(cbu == 2 for cbu, _ in trace(hub))
        finally:
            gate.set()
    async with asyncio.timeout(2):
        while coordinator.full_rise_at(2) or not coordinator.stationary(0):
            await asyncio.sleep(0.01)
    assert [f for side, f in trace(hub) if side == 1] == [{}, {2: -300}, {}]
    assert [f for side, f in trace(hub) if side == 2] == [{}, {2: 400, 3: 500}, {}]


async def test_single_response_owner_per_side(hass, hub, monkeypatch):
    """A second button on the same side cannot queue an extra lower or alarm."""
    coordinator = await prepare(hass, hub)
    started, gate = asyncio.Event(), asyncio.Event()
    real = coordinator.client.get_config

    async def slow_read():
        started.set()
        await gate.wait()
        return await real()

    await ring(coordinator, hub, monkeypatch)
    monkeypatch.setattr(coordinator.client, "get_config", slow_read)
    async with asyncio.TaskGroup() as tasks:
        try:
            async with asyncio.timeout(2):
                tasks.create_task(press(hass, button_id(hass, "1_dismiss_alarm")))
                await started.wait()
                with pytest.raises(HomeAssistantError):
                    await press(hass, button_id(hass, "1_snooze_alarm"))
        finally:
            gate.set()
    async with asyncio.timeout(2):
        while not coordinator.stationary(0):
            await asyncio.sleep(0.01)
    assert trace(hub) == [(1, {}), (1, {2: -300}), (1, {})]
    assert not hub.alarm_calls and not coordinator._responding
