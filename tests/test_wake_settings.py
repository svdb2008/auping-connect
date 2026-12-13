"""Verify per-side lift calibration and opt-in movement using native HA entities."""

import pytest
from custom_components.auping_connect.wake_settings import wake_options, wake_settings
from homeassistant.auth.models import Group
from homeassistant.const import EntityCategory
from homeassistant.core import Context
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry as er
from test_alarm_entities import entity
from test_calibration_numbers import set_value
from test_integration import add_bed, hass_config_dir, module

__all__ = ["hass_config_dir", "module"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


async def test_invalid_values_cannot_arm_or_change_other_settings():
    options = {
        "other": 7,
        "alarm_settings": {
            "1": {"lift_time": 2.5, "extra": 18},
            "2": {"lift_time": 1.0, "rise_delay": 4.0},
        },
    }
    for key, value in (
        ("lift_time", True),
        ("lift_time", 0.05),
        ("lift_time", 30.1),
        ("rise_delay", 2.4),
        ("rise_delay", float("nan")),
        ("rise_delay", 1800.1),
        ("rise_target", "Both"),
        ("full_rise", 1),
    ):
        with pytest.raises(ServiceValidationError):
            wake_options(options, 1, key, value)
    updated = wake_options(options, 1, "full_rise", True)
    assert updated["other"] == 7
    assert updated["alarm_settings"]["1"]["extra"] == 18
    assert updated["alarm_settings"]["2"] == options["alarm_settings"]["2"]
    assert wake_settings(updated, 1)["full_rise"]
    assert not wake_settings(options, 1)["full_rise"]
    for bad in ({"lift_time": 0}, {"rise_delay": -1}, {"rise_target": "Both"}):
        stored = {"lift_time": 1.5, "full_rise": True, **bad}
        assert not wake_settings({"alarm_settings": {"1": stored}}, 1)["full_rise"]


@pytest.mark.parametrize(
    ("cbu_type", "bed_type", "sync", "targets"),
    [(31, 30, 0, (0,)), (33, 37, 1, (0,)), (33, 34, 0, (1, 2))],
)
async def test_alarm_settings_follow_layout(
    hass, module, cbu_type, bed_type, sync, targets
):
    module.cbu_type, module.bed_type, module.sync = cbu_type, bed_type, sync
    entry = await add_bed(hass, module)
    for side in range(3):
        for domain, key, default in (
            ("number", "lift_time", 0),
            ("number", "rise_delay", 300),
            ("switch", "full_rise", "off"),
            ("select", "rise_target", "Backrest"),
        ):
            control = entity(hass, domain, f"{side}_alarm_{key}")
            if side not in targets:
                assert control is None
                continue
            reg = er.async_get(hass).async_get(control)
            assert reg.device_id and reg.entity_category == EntityCategory.CONFIG
            state = hass.states.get(control)
            assert state.attributes["cbu"] == side
            assert state.attributes["auping_module"] == entry.entry_id
            assert state.attributes["alarm_setting"] == key
            if domain == "number":
                assert state.attributes["step"] == 0.1
                assert state.attributes["unit_of_measurement"] == "s"
                assert state.attributes["min"] == (0 if key == "lift_time" else 0.1)
                assert state.attributes["max"] == (30 if key == "lift_time" else 1800)
                assert float(state.state) == default
            else:
                assert state.state == default
            if domain == "select":
                assert state.attributes["options"] == ["Backrest", "All sections"]
    assert not module.commands


async def test_minimum_tracks_lift_and_disarm_persists(hass, module):
    entry = await add_bed(hass, module)
    lift = entity(hass, "number", "1_alarm_lift_time")
    delay = entity(hass, "number", "1_alarm_rise_delay")
    switch = entity(hass, "switch", "1_alarm_full_rise")
    target = entity(hass, "select", "1_alarm_rise_target")
    with pytest.raises(ServiceValidationError, match="native alarm lift time"):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switch}, blocking=True
        )
    await set_value(hass, delay, 1)
    await set_value(hass, lift, 2.5)
    assert hass.states.get(delay).attributes["min"] == 2.5
    assert float(hass.states.get(delay).state) == 2.5
    with pytest.raises(HomeAssistantError):
        await set_value(hass, delay, 2.4)
    await set_value(hass, delay, 15.5)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": target, "option": "All sections"},
        blocking=True,
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch}, blocking=True
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(target).state == "All sections"
    assert hass.states.get(delay).attributes["min"] == 2.5
    assert float(hass.states.get(delay).state) == 15.5
    assert hass.states.get(entity(hass, "switch", "2_alarm_full_rise")).state == "off"
    assert (
        hass.states.get(entity(hass, "select", "2_alarm_rise_target")).state
        == "Backrest"
    )
    assert (
        float(hass.states.get(entity(hass, "number", "2_alarm_rise_delay")).state)
        == 300
    )
    await set_value(hass, lift, 0)
    assert hass.states.get(delay).attributes["min"] == 0.1
    assert hass.states.get(switch).state == "off"
    await set_value(hass, lift, 1)
    assert hass.states.get(switch).state == "off"
    assert not module.commands


async def test_restricted_user_cannot_arm_other_motors(
    hass, module, hass_read_only_user
):
    await add_bed(hass, module)
    await set_value(hass, entity(hass, "number", "1_alarm_lift_time"), 2)
    switch = entity(hass, "switch", "1_alarm_full_rise")
    target = entity(hass, "select", "1_alarm_rise_target")
    back = entity(hass, "cover", "1_back_cover")
    hass_read_only_user.groups = [
        Group(
            "Left back",
            {"entities": {"entity_ids": {switch: True, target: True, back: True}}},
        )
    ]
    context = Context(user_id=hass_read_only_user.id)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch}, blocking=True, context=context
    )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": target, "option": "All sections"},
            blocking=True,
            context=context,
        )
    assert hass.states.get(target).state == "Backrest"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch}, blocking=True, context=context
    )
    assert hass.states.get(switch).state == "off"
    assert not module.commands
