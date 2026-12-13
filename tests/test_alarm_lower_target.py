"""Verify that a response can only lower the sections selected and authorized."""

import asyncio

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from test_alarm_entities import entity
from test_alarm_events import EPOCH
from test_cover import cover_for
from test_integration import button_id, hass_config_dir, press
from test_split_responses import delay_first_read, wait_for_stops
from test_unanswered_alarm import prepare, ring
from test_wake_response import hub, trace

__all__ = ["hass_config_dir", "hub"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
@pytest.mark.parametrize("target", ["Backrest", "All sections"])
async def test_response_checks_each_affected_cover(
    hass, hub, monkeypatch, hass_read_only_user, action, target
):
    """Holding the backrest and aggregate cover rights cannot grant leg motion."""
    coordinator = await prepare(hass, hub, target=target, delay=30)
    await ring(coordinator, hub, monkeypatch)
    button = button_id(hass, f"1_{action}_alarm")
    rights = {
        button: True,
        cover_for(hass, 1, "back").entity_id: True,
        cover_for(hass, 1, "all").entity_id: True,
    }
    if action == "snooze":
        rights[entity(hass, "datetime", "1_wake_up_time")] = True

    async def limited_press():
        hass_read_only_user.groups = [
            Group("Specific covers", {"entities": {"entity_ids": rights.copy()}})
        ]
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": button},
            context=Context(user_id=hass_read_only_user.id),
            blocking=True,
        )

    down = {2: -300}
    if target == "All sections":
        with pytest.raises(Unauthorized):
            await limited_press()
        assert not hub.commands and not hub.alarm_calls
        assert coordinator.full_rise_at(1) is not None
        rights[cover_for(hass, 1, "legs").entity_id] = True
        down[3] = -300
    await limited_press()
    await wait_for_stops(coordinator)
    assert trace(hub) == [(1, {}), (1, down), (1, {})]
    assert len(hub.alarm_calls) == (1 if action == "snooze" else 0)


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
@pytest.mark.parametrize(
    ("before", "key", "value", "after"),
    [
        ("Backrest", "rise_target", "All sections", "All sections"),
        ("All sections", "full_rise", False, "Backrest"),
    ],
)
async def test_response_never_changes_target_during_verification(
    hass, hub, monkeypatch, action, before, key, value, after
):
    """An edit during a slow read cancels the command. A new press uses the edit."""
    coordinator = await prepare(hass, hub, target=before, delay=30)
    await ring(coordinator, hub, monkeypatch)
    button = button_id(hass, f"1_{action}_alarm")
    assert hass.states.get(button).attributes["lower_target"] == before
    started, gate = delay_first_read(coordinator, monkeypatch)
    task = asyncio.create_task(press(hass, button))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            await coordinator.async_set_wake_setting(1, key, value)
    finally:
        gate.set()
    with pytest.raises(HomeAssistantError):
        await task
    assert not hub.alarm_calls and not hub.commands
    assert coordinator.alarm_due(1) == EPOCH
    assert hass.states.get(button).attributes["lower_target"] == after
    await press(hass, button)
    await wait_for_stops(coordinator)
    down = {2: -300, 3: -300} if after == "All sections" else {2: -300}
    assert trace(hub) == [(1, {}), (1, down), (1, {})]
    assert len(hub.alarm_calls) == (1 if action == "snooze" else 0)
