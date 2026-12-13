"""Reproduce cross-platform state, timing and native alarm races on loopback."""

import asyncio

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers.entity import Entity
from test_alarm_entities import entity
from test_alarm_events import EPOCH, event_id, set_clock
from test_alarms import alarm_service, device_id_for
from test_cover import cover_action, cover_for, hold
from test_integration import DOMAIN, add_bed, button_id, hass_config_dir, module, press
from test_stops import bed, release, wait_for_acknowledgement
from test_wake_response import hub, wake

__all__ = ["bed", "hass_config_dir", "hub", "module"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def test_live_updates_touch_only_position_entities_of_affected_sides(
    hass, module, monkeypatch
):
    """Measure actual state publications on a split Royal 5M installation."""
    writes = []
    original = Entity.async_write_ha_state

    def track(entity):
        if type(entity).__module__.startswith("custom_components.auping_connect"):
            writes.append(entity.entity_id)
        return original(entity)

    monkeypatch.setattr(Entity, "async_write_ha_state", track)
    module.cbu_type, module.bed_type = 23, 25
    entry = await add_bed(hass, module)
    left = cover_for(hass, 1, "back").entity_id
    both = cover_for(hass, 0, "back").entity_id
    slider = entity(hass, "number", "1_back_position")
    await press(hass, button_id(hass, "0_mark_flat"))
    writes.clear()
    await cover_action(hass, left, "open_cover")
    await asyncio.sleep(0.31)
    await cover_action(hass, left, "stop_cover")
    assert len(module.commands) == 2
    assert {left, both, slider} <= set(writes)
    assert all(
        key.startswith("cover.")
        or (key.startswith("number.") and key.endswith("_position"))
        for key in writes
    )
    assert all("right" not in key for key in writes)
    left_state = hass.states.get(left)
    assert (
        left_state.attributes["current_position"]
        == float(hass.states.get(slider).state)
        > 0
    )
    assert (
        not left_state.attributes["moving"]
        and not hass.states.get(both).attributes["moving"]
    )
    assert hass.states.get(both).attributes["sides_differ"]
    old = entry.runtime_data
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert not old._motion_listeners and not old._alarm_listeners
    assert old._closed
    assert len(module.commands) == 2


@pytest.mark.parametrize("target", [50, 100])
async def test_replan_while_awaiting_first_bedside(hass, bed, target):
    """The right side keeps rising while the module acknowledges the left."""
    both = cover_for(hass, 0, "back").entity_id
    right = cover_for(hass, 2, "back").entity_id
    await press(hass, button_id(hass, "0_mark_flat"))
    await cover_action(hass, right, "open_cover")
    await asyncio.sleep(0.04)
    bed.allow_move_response = asyncio.Event()
    operation = asyncio.create_task(
        cover_action(hass, both, "set_cover_position", position=target)
        if target != 100
        else cover_action(hass, both, "open_cover")
    )
    try:
        await bed.wait_for_frames(2)
        assert bed.frames[1] == (1, {2: target * 4})
        # At 50% the second side will have already passed the target.
        await asyncio.sleep(0.22 if target == 50 else 0.11)
    finally:
        bed.allow_move_response.set()
    await operation
    if target == 50:
        assert bed.frames[2] == (2, {})
        assert bed.frames[3][0] == 2 and bed.frames[3][1][2] < 0
    else:
        assert bed.frames[2][0] == 2 and 0 < bed.frames[2][1][2] < 300
    await bed.wait_for_frames(6 if target == 50 else 5)
    await wait_for_acknowledgement(hass)
    assert hass.states.get(both).attributes["current_position"] == target
    assert hass.states.get(right).attributes["current_position"] == target


async def test_loss_of_connection_ends_renewal_but_keeps_release_and_deadline(
    hass, bed
):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    left = cover_for(hass, 1, "back").entity_id
    await hold(hass, left, "up", "former")
    bed.config_status = 503
    await entry.runtime_data.async_refresh()
    assert hass.states.get(left).state == "unavailable"
    bed.config_status = 200
    await entry.runtime_data.async_refresh()
    with pytest.raises(HomeAssistantError):
        await hold(hass, left, "up", "former", renew=True)
    await release(hass, left, "former")
    assert bed.frames == [(1, {2: 1200}), (1, {})]


async def test_endpoint_request_cannot_queue_a_stale_zero(hass, bed):
    left = cover_for(hass, 1, "back").entity_id
    await press(hass, button_id(hass, "1_mark_flat"))
    bed.allow_move_response = asyncio.Event()
    move = asyncio.create_task(cover_action(hass, left, "open_cover"))
    try:
        await bed.wait_for_frames(1)
        with pytest.raises(HomeAssistantError, match="another command"):
            async with asyncio.timeout(0.5):
                await cover_action(hass, left, "close_cover")
    finally:
        bed.allow_move_response.set()
        await move
    await cover_action(hass, left, "stop_cover")
    assert bed.frames == [(1, {2: 400}), (1, {})]


@pytest.mark.parametrize("action", ["set_alarm", "clear_alarm"])
async def test_ignored_edit_reports_error_and_follows_real_schedule(
    hass, hub, monkeypatch, action
):
    hub.alarm_a_utc = EPOCH
    entry = await add_bed(hass, hub)
    attempts = []

    async def ignored(cbu, alarm):
        attempts.append((cbu, alarm))

    monkeypatch.setattr(entry.runtime_data.client, "set_alarm", ignored)
    fields = {"time": "2030-01-03T08:00:00Z"} if action == "set_alarm" else {}
    with pytest.raises(HomeAssistantError, match="confirm"):
        await alarm_service(
            hass, action, device_id_for(hass, entry), side="left", **fields
        )
    assert len(attempts) == 1
    assert set(entry.runtime_data._alarm_timers) == {(1, EPOCH)}
    assert not hub.commands


async def test_partial_whole_bed_alarm_write_cannot_report_success(
    hass, hub, monkeypatch
):
    entry = await add_bed(hass, hub)

    async def one_slot_only(cbu, alarm):
        assert cbu == 0
        hub.alarm_a_utc = alarm

    monkeypatch.setattr(entry.runtime_data.client, "set_alarm", one_slot_only)
    with pytest.raises(HomeAssistantError, match="confirm"):
        await alarm_service(
            hass, "set_alarm", device_id_for(hass, entry), time="2030-01-01T07:00:00Z"
        )
    assert set(entry.runtime_data._alarm_timers) == {(1, EPOCH)}
    assert hub.alarm_b_utc == 0 and not hub.commands


async def test_lost_alarm_ack_reconciles_slots_without_replay_or_descent(
    hass, hub, monkeypatch
):
    from custom_components.auping_connect.api import AupingConnectionError

    entry = await wake(hass, hub, monkeypatch)
    client = entry.runtime_data.client
    write = client.set_alarm

    async def applied_once(cbu, alarm):
        await write(cbu, alarm)
        raise AupingConnectionError("Reply lost")

    monkeypatch.setattr(client, "set_alarm", applied_once)
    with pytest.raises(HomeAssistantError, match="acknowledged"):
        await press(hass, button_id(hass, "1_snooze_alarm"))
    assert len(hub.alarm_calls) == 1 and not hub.commands
    assert (1, hub.alarm_a_utc) in entry.runtime_data._alarm_timers
    assert (
        hass.states.get(button_id(hass, "1_snooze_alarm")).attributes["due_utc"] is None
    )


@pytest.mark.parametrize(
    "action,suffix,domain",
    [
        ("set_alarm", "wake_up_time", "datetime"),
        ("clear_alarm", "clear_alarm", "button"),
    ],
)
async def test_alarm_actions_check_selected_alarm_entities(
    hass, hub, hass_read_only_user, action, suffix, domain
):
    entry = await add_bed(hass, hub)
    device_id = device_id_for(hass, entry)
    left = entity(hass, domain, f"1_{suffix}")
    right = entity(hass, domain, f"2_{suffix}")
    fields = {"time": "2030-01-03T08:00:00Z"} if action == "set_alarm" else {}

    async def change(side):
        await hass.services.async_call(
            DOMAIN,
            action,
            {"device_id": device_id, "side": side, **fields},
            context=Context(user_id=hass_read_only_user.id),
            blocking=True,
        )

    def allow(*keys):
        hass_read_only_user.groups = [
            Group("Limited", {"entities": {"entity_ids": dict.fromkeys(keys, True)}})
        ]

    allow(button_id(hass, "1_stop"), button_id(hass, "0_stop"))
    with pytest.raises(Unauthorized):
        await change("left")
    allow(left)
    with pytest.raises(Unauthorized) as err:
        await change("bed")
    assert err.value.entity_id == right and not hub.alarm_calls
    await change("left")
    assert [query["cbu"] for query in hub.alarm_calls] == ["1"]


async def test_clock_correction_and_stationary_alarm_estimates(hass, hub, monkeypatch):
    entry = await add_bed(hass, hub)
    await press(hass, button_id(hass, "0_mark_flat"))
    hub.alarm_a_utc = EPOCH
    set_clock(monkeypatch, EPOCH - 0.08)
    await entry.runtime_data.async_refresh()
    set_clock(monkeypatch, EPOCH - 0.4)
    await asyncio.sleep(0.15)
    assert hass.states.get(event_id(hass, 1)).state == "unknown"
    await asyncio.sleep(0.32)
    assert hass.states.get(event_id(hass, 1)).attributes["scheduled_utc"] == EPOCH
    for side, section, expected in [
        (1, "back", None),
        (1, "legs", 0),
        (2, "back", 0),
        (0, "legs", 0),
    ]:
        assert (
            hass.states.get(cover_for(hass, side, section).entity_id).attributes[
                "estimated_ms"
            ]
            == expected
        )
    assert not hub.commands


async def test_release_still_reaches_a_press_interrupted_during_ack(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    left = cover_for(hass, 1, "back").entity_id
    bed.allow_move_response = asyncio.Event()
    operation = asyncio.create_task(hold(hass, left, "up", "interrupted"))
    try:
        await bed.wait_for_frames(1)
        for status in (503, 200):
            bed.config_status = status
            await entry.runtime_data.async_refresh()
    finally:
        bed.allow_move_response.set()
        await operation
    with pytest.raises(HomeAssistantError):
        await hold(hass, left, "up", "interrupted", renew=True)
    await release(hass, left, "interrupted")
    assert bed.frames == [(1, {2: 1200}), (1, {})]


async def test_invalid_initial_slot_recovers_without_reload(hass, hub):
    hub.alarm_a_utc = 2**40
    hub.alarm_b_utc = EPOCH + 1800
    entry = await add_bed(hass, hub)
    left = entity(hass, "sensor", "alarm_a")
    right = entity(hass, "sensor", "alarm_b")
    assert hass.states.get(left).state == "unknown"
    assert hass.states.get(right).state == "2030-01-01T07:30:00+00:00"
    hub.alarm_a_utc = EPOCH
    await entry.runtime_data.async_refresh()
    assert hass.states.get(left).state == "2030-01-01T07:00:00+00:00"
    assert not hub.commands and not hub.alarm_calls


async def test_alarm_during_unacknowledged_leg_request(hass, bed, monkeypatch):
    """The native lift may interrupt a request still awaiting a reply."""
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await press(hass, button_id(hass, "0_mark_flat"))
    legs = cover_for(hass, 1, "legs").entity_id
    bed.allow_move_response = asyncio.Event()
    operation = asyncio.create_task(cover_action(hass, legs, "open_cover"))
    try:
        await bed.wait_for_frames(1)
        set_clock(monkeypatch, EPOCH - 0.06)
        bed.alarm_a_utc = EPOCH
        await entry.runtime_data.async_refresh()
        async with asyncio.timeout(1):
            while entry.runtime_data.alarm_due(1) is None:
                await asyncio.sleep(0.01)
    finally:
        bed.allow_move_response.set()
        await operation
    assert hass.states.get(legs).attributes["estimated_ms"] is None
    assert (
        hass.states.get(cover_for(hass, 2, "legs").entity_id).attributes["estimated_ms"]
        == 0
    )
    assert bed.frames == [(1, {3: 800})]
    assert not entry.runtime_data._runs
