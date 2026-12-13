"""E2E due, snooze, dismiss and cancellation race tests via a loopback Connect API."""

import asyncio

import pytest
import pytest_asyncio
from aiohttp import web
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from test_alarm_entities import entity
from test_alarm_events import EPOCH, set_clock
from test_alarms import AlarmModule
from test_cover import cover_action, cover_for, hold
from test_integration import add_bed, button_id, hass_config_dir, press
from test_stops import decode_frame, release

__all__ = ["hass_config_dir"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


@pytest_asyncio.fixture
async def hub(aiohttp_server, socket_enabled):
    device = AlarmModule()
    app = web.Application()
    app.router.add_get("/api/config", device.config)
    app.router.add_get("/api/config/alarm", device.alarm)
    app.router.add_post("/api/cbu/motor/extended", device.move)
    server = await aiohttp_server(app, host="127.0.0.1")
    device.host = server.make_url("/").authority
    return device


async def wake(hass, hub, monkeypatch, side=1):
    if side == 0:
        hub.sync = 1
    entry = await add_bed(hass, hub)
    coordinator = entry.runtime_data
    await coordinator.async_set_timing(side, 2, "down", 0.2)
    hub.alarm_a_utc = EPOCH if side != 2 else EPOCH + 3800
    hub.alarm_b_utc = EPOCH if side != 1 else EPOCH + 3800
    set_clock(monkeypatch, EPOCH - 0.075)
    await coordinator.async_refresh()
    async with asyncio.timeout(1):
        while coordinator.alarm_due(side) is None:
            await asyncio.sleep(0.01)
    assert not hub.commands and not hub.alarm_calls
    return entry


def trace(hub):
    return [decode_frame(frame) for frame in hub.commands]


@pytest.mark.parametrize("side", [0, 1, 2])
@pytest.mark.parametrize("action", ["snooze", "dismiss"])
async def test_response_target_and_single_use(hass, hub, monkeypatch, side, action):
    entry = await wake(hass, hub, monkeypatch, side)
    control = button_id(hass, f"{side}_{action}_alarm")
    assert hass.states.get(control).attributes["due_utc"] == EPOCH
    if side != 2:
        hub.alarm_a_utc = 0  # Firmware can clear a consumed slot.
    if side != 1:
        hub.alarm_b_utc = 0
    await press(hass, control)
    assert trace(hub) == [(side, {}), (side, {2: -200})]
    assert hass.states.get(control).attributes["due_utc"] is None
    if action == "snooze":
        [query] = hub.alarm_calls
        assert query["cbu"] == str(side) and query["motor"] == "2"
        assert EPOCH + 540 <= int(query["time"]) <= EPOCH + 541
        assert (side, int(query["time"])) in entry.runtime_data._alarm_timers
    else:
        assert not hub.alarm_calls
    if side == 1:
        assert hub.alarm_b_utc == EPOCH + 3800
    if side == 2:
        assert hub.alarm_a_utc == EPOCH + 3800
    await asyncio.sleep(0.28)
    assert trace(hub) == [(side, {}), (side, {2: -200}), (side, {})]
    assert (
        hass.states.get(cover_for(hass, side, "back").entity_id).attributes[
            "current_position"
        ]
        == 0
    )
    for other in ("snooze", "dismiss"):
        with pytest.raises(HomeAssistantError):
            await press(hass, button_id(hass, f"{side}_{other}_alarm"))
    assert len(hub.commands) == 3


async def test_snooze_config_persists_without_touching_normal_alarms(
    hass, hub, monkeypatch
):
    entry = await add_bed(hass, hub)
    left, right = [entity(hass, "number", f"{side}_snooze_minutes") for side in (1, 2)]

    async def set_minutes(minutes):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": left, "value": minutes}, blocking=True
        )

    for value in (0, 61, 1.5):
        with pytest.raises(HomeAssistantError):
            await set_minutes(value)
    await set_minutes(14)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [float(hass.states.get(key).state) for key in (left, right)] == [14, 9]
    for action in ("snooze", "dismiss"):
        with pytest.raises(HomeAssistantError):
            await press(hass, button_id(hass, f"1_{action}_alarm"))
    assert not hub.commands and not hub.alarm_calls
    set_clock(monkeypatch, EPOCH - 0.1)
    hub.alarm_a_utc = EPOCH
    await entry.runtime_data.async_refresh()
    await asyncio.sleep(0.16)
    await press(hass, button_id(hass, "1_snooze_alarm"))
    assert EPOCH + 14 * 60 <= hub.alarm_a_utc <= EPOCH + 14 * 60 + 1
    await press(hass, button_id(hass, "1_stop"))
    assert trace(hub) == [(1, {}), (1, {2: -12000}), (1, {})]


@pytest.mark.parametrize(
    "change",
    ["replacement", "offline", "expired", "adjusted", "unverified", "rejected"],
)
async def test_no_descent_on_superseded_or_unverified_snooze(
    hass, hub, monkeypatch, change
):
    entry = await wake(hass, hub, monkeypatch)
    if change == "replacement":
        hub.alarm_a_utc = EPOCH + 1800
    elif change == "offline":
        hub.config_status = 503
    elif change == "expired":
        set_clock(monkeypatch, EPOCH + 1801)
    elif change == "adjusted":
        await press(hass, button_id(hass, "1_back_up"))
        await press(hass, button_id(hass, "1_stop"))
    elif change == "unverified":

        async def pretend_ack(*args):
            pass

        monkeypatch.setattr(entry.runtime_data.client, "set_alarm", pretend_ack)
    elif change == "rejected":
        hub.acknowledge = False
    before = trace(hub)
    with pytest.raises(HomeAssistantError):
        await press(hass, button_id(hass, "1_snooze_alarm"))
    assert trace(hub) == before
    if change != "rejected":
        assert not hub.alarm_calls
    if change == "replacement":
        assert hub.alarm_a_utc == EPOCH + 1800


async def test_stop_during_slow_snooze_prevents_late_descent(hass, hub, monkeypatch):
    entry = await wake(hass, hub, monkeypatch)
    started, gate = asyncio.Event(), asyncio.Event()
    real = entry.runtime_data.client.set_alarm

    async def slow_alarm(*args):
        started.set()
        await gate.wait()
        await real(*args)

    monkeypatch.setattr(entry.runtime_data.client, "set_alarm", slow_alarm)
    task = asyncio.create_task(press(hass, button_id(hass, "1_snooze_alarm")))
    try:
        async with asyncio.timeout(1):
            await started.wait()
            await press(hass, button_id(hass, "1_stop"))
            assert trace(hub) == [(1, {})]
    finally:
        gate.set()
    with pytest.raises(HomeAssistantError):
        await task
    assert trace(hub) == [(1, {})]


async def test_native_lift_supersedes_one_side_of_old_hold_without_spurious_stop(
    hass, hub, monkeypatch
):
    entry = await add_bed(hass, hub)
    both = cover_for(hass, 0, "back").entity_id
    await hold(hass, both, "up", "former")
    set_clock(monkeypatch, EPOCH - 0.1)
    hub.alarm_a_utc = EPOCH
    await entry.runtime_data.async_refresh()
    await asyncio.sleep(0.16)
    await release(hass, both, "former")
    await asyncio.sleep(1.12)
    assert trace(hub) == [(0, {2: 1200}), (2, {})]
    assert entry.runtime_data.alarm_due(1) == EPOCH
    await cover_action(hass, cover_for(hass, 1, "back").entity_id, "stop_cover")
    assert trace(hub)[-1] == (1, {})


async def test_response_needs_motor_and_wakeup_permissions(
    hass, hub, monkeypatch, hass_read_only_user
):
    await wake(hass, hub, monkeypatch)
    control = button_id(hass, "1_snooze_alarm")
    back = cover_for(hass, 1, "back").entity_id
    for rights in ({control: True}, {control: True, back: True}):
        hass_read_only_user.groups = [
            Group("Limited", {"entities": {"entity_ids": rights}})
        ]
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": control},
                context=Context(user_id=hass_read_only_user.id),
                blocking=True,
            )
    assert not hub.commands and not hub.alarm_calls
