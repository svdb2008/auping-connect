"""Verify alarm due events with the native HA event platform and a simulated hub."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.setup import async_setup_component
from test_alarms import alarm_module, device_id_for
from test_integration import DOMAIN, MAC, add_bed, hass_config_dir

__all__ = ["alarm_module", "hass_config_dir"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]

EPOCH = 1893481200  # 2030-01-01 07:00 UTC


def event_id(hass, cbu):
    return er.async_get(hass).async_get_entity_id(
        "event", DOMAIN, f"{MAC}_{cbu}_alarm_due"
    )


def set_clock(monkeypatch, epoch):
    """Run the timer's local clock relative to real monotonic time."""
    origin = time.monotonic()
    clock = SimpleNamespace(
        monotonic=time.monotonic, time=lambda: epoch + (time.monotonic() - origin)
    )
    monkeypatch.setattr("custom_components.auping_connect.coordinator.time", clock)


@pytest.mark.parametrize(
    "layout,targets",
    [("single", (0,)), ("split", (1, 2)), ("synchronized", (0,))],
)
async def test_due_per_target(hass, alarm_module, monkeypatch, layout, targets):
    if layout == "single":
        alarm_module.cbu_type, alarm_module.bed_type = 31, 30
    elif layout == "synchronized":
        alarm_module.sync = 1
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    ids = {cbu: event_id(hass, cbu) for cbu in targets}
    for cbu in {0, 1, 2} - set(targets):
        assert event_id(hass, cbu) is None
    for entity_id in ids.values():
        assert er.async_get(hass).async_get(entity_id).device_id == device_id
        state = hass.states.get(entity_id)
        assert state.state == "unknown" and state.attributes["event_type"] is None
        assert state.attributes["event_types"] == ["alarm_due"]

    events = []
    received = asyncio.Event()

    @callback
    def observe(event):
        state = event.data["new_state"]
        events.append(state.entity_id)
        if len(events) >= len(ids):
            received.set()

    unsubscribe = async_track_state_change_event(hass, list(ids.values()), observe)
    try:
        # A synchronized installation reports two alarm slots for the same mattress.
        alarm_module.alarm_a_utc = EPOCH
        alarm_module.alarm_b_utc = 0 if layout == "single" else EPOCH
        set_clock(monkeypatch, EPOCH - 0.10)
        await entry.runtime_data.async_refresh()
        await asyncio.wait_for(received.wait(), timeout=2)
        await hass.async_block_till_done()
        assert sorted(events) == sorted(ids.values())
        last_due = {}
        for cbu, entity_id in ids.items():
            state = hass.states.get(entity_id)
            assert state.state not in ("unknown", "unavailable")
            assert state.attributes["event_type"] == "alarm_due"
            assert state.attributes["scheduled_utc"] == EPOCH
            assert state.attributes["side"] == ("bed", "left", "right")[cbu]
            last_due[entity_id] = state.state

        # The slots can retain an expired timestamp. Polls and network recovery
        # must preserve the HA event's last occurrence without replaying it.
        for status in (200, 503, 200):
            alarm_module.config_status = status
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert sorted(events) == sorted(ids.values())
            assert {key: hass.states.get(key).state for key in last_due} == last_due
    finally:
        unsubscribe()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {key: hass.states.get(key).state for key in last_due} == last_due
    assert not alarm_module.commands and not alarm_module.alarm_calls


async def test_reschedule_and_cancel_individual_slots(hass, alarm_module, monkeypatch):
    entry = await add_bed(hass, alarm_module)
    left, right = event_id(hass, 1), event_id(hass, 2)
    alarm_module.alarm_a_utc = alarm_module.alarm_b_utc = EPOCH
    set_clock(monkeypatch, EPOCH - 0.15)
    await entry.runtime_data.async_refresh()
    later = EPOCH + 1
    alarm_module.alarm_a_utc, alarm_module.alarm_b_utc = later, 0
    await entry.runtime_data.async_refresh()
    await asyncio.sleep(0.20)
    assert hass.states.get(left).state == hass.states.get(right).state == "unknown"
    async with asyncio.timeout(2):
        while hass.states.get(left).state == "unknown":
            await asyncio.sleep(0.01)
    assert hass.states.get(left).attributes["scheduled_utc"] == later
    assert hass.states.get(right).state == "unknown"
    assert not alarm_module.commands and not alarm_module.alarm_calls


async def test_past_alarm_does_not_fire_on_load(hass, alarm_module, monkeypatch):
    alarm_module.alarm_a_utc = alarm_module.alarm_b_utc = EPOCH
    set_clock(monkeypatch, EPOCH + 60)
    entry = await add_bed(hass, alarm_module)
    for cbu in (1, 2):
        assert hass.states.get(event_id(hass, cbu)).state == "unknown"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    for cbu in (1, 2):
        assert hass.states.get(event_id(hass, cbu)).state == "unknown"
    assert not alarm_module.commands and not alarm_module.alarm_calls


async def test_native_automation_trigger(hass, alarm_module, monkeypatch):
    """A native alarm_due trigger fires once and carries its side and due time."""
    entry = await add_bed(hass, alarm_module)
    left = event_id(hass, 1)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Observe Auping wake-up",
                    "triggers": [
                        {
                            "trigger": "event.received",
                            "target": {"entity_id": left},
                            "options": {"event_type": ["alarm_due"]},
                        }
                    ],
                    "actions": [
                        {
                            "event": "test_auping_wakeup",
                            "event_data": {
                                "side": "{{ trigger.to_state.attributes.side }}",
                                "scheduled_utc": "{{ trigger.to_state.attributes.scheduled_utc }}",
                            },
                        }
                    ],
                }
            ]
        },
    )
    received = asyncio.Event()
    payloads = []

    @callback
    def observe(event):
        payloads.append(event.data)
        received.set()

    await hass.async_block_till_done()
    unsubscribe = hass.bus.async_listen("test_auping_wakeup", observe)
    try:
        alarm_module.alarm_a_utc = EPOCH
        # Allow the HTTP read to finish before the simulated alarm. An expired
        # slot on first observation is intentionally never replayed.
        set_clock(monkeypatch, EPOCH - 1)
        await entry.runtime_data.async_refresh()
        assert (1, EPOCH) in entry.runtime_data._alarm_timers
        await asyncio.wait_for(received.wait(), timeout=3)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert payloads == [{"side": "left", "scheduled_utc": EPOCH}]
        assert not alarm_module.commands and not alarm_module.alarm_calls
    finally:
        unsubscribe()
