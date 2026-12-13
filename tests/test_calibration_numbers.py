"""Use the native device configuration entities to calibrate a simulated module."""

import asyncio
import json

import pytest
import yaml
from homeassistant.auth.models import Group
from homeassistant.const import EntityCategory
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from test_integration import (
    DOMAIN,
    MAC,
    add_bed,
    button_id,
    hass_config_dir,
    module,
    press,
)

__all__ = ["hass_config_dir", "module"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def entity(hass, domain, suffix):
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{MAC}_{suffix}"
    )
    assert entity_id is not None, suffix
    return entity_id


async def set_value(hass, entity_id, seconds, context=None):
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id, "value": seconds},
        context=context,
        blocking=True,
    )


@pytest.mark.parametrize(
    ("cbu_type", "bed_type", "sync", "targets"),
    [
        (31, 30, 0, {(0, 2)}),
        (33, 37, 1, {(0, 2), (0, 3)}),
        (33, 34, 0, {(1, 2), (2, 2), (2, 3)}),
        (21, 21, 0, {(0, 1), (0, 2), (0, 3), (0, 4), (0, 5)}),
    ],
)
async def test_visible_calibration_numbers_for_physical_motors(
    hass, module, cbu_type, bed_type, sync, targets
):
    module.cbu_type, module.bed_type, module.sync = cbu_type, bed_type, sync
    entry = await add_bed(hass, module)
    registry = er.async_get(hass)
    settings = [
        reg
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
        if reg.domain == "number"
        and reg.entity_category == EntityCategory.CONFIG
        and not reg.unique_id.endswith("_snooze_minutes")
        and "_alarm_" not in reg.unique_id
    ]
    assert {reg.unique_id for reg in settings} == {
        f"{MAC}_{side}_{motor}_{key}_seconds"
        for side, motor in targets
        for key in ("up", "down", "delay")
    }
    for reg in settings:
        assert reg.device_id and reg.disabled_by is None and reg.hidden_by is None
        attrs = hass.states.get(reg.entity_id).attributes
        assert attrs["mode"] == "box"
        assert attrs["unit_of_measurement"] == "s" and attrs["step"] == 0.1
        assert attrs["auping_module"] == entry.entry_id
        assert (attrs["cbu"], attrs["motor"]) in targets
        assert (
            reg.unique_id
            == f"{MAC}_{attrs['cbu']}_{attrs['motor']}_{attrs['timing_key']}_seconds"
        )
    if (1, 2) in targets:
        left_up = entity(hass, "number", "1_2_up_seconds")
        assert registry.async_get(left_up).original_name == "Left back total raise time"
    assert not module.commands


async def test_yaml_quick_edits_preserve_other_side_and_update_live_cover(hass, module):
    entry = await add_bed(hass, module)
    # Version 1.3 stored a shared calibration under the motor number.
    hass.config_entries.async_update_entry(
        entry,
        options={
            "travel_ms": {"2": [1300, 2200]},
            "start_delay_ms": {"2": 200},
            "other": 7,
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    left = entity(hass, "cover", "1_back_cover")
    right = entity(hass, "cover", "2_back_cover")
    up = entity(hass, "number", "1_2_up_seconds")
    down = entity(hass, "number", "1_2_down_seconds")
    delay = entity(hass, "number", "1_2_delay_seconds")
    assert float(hass.states.get(up).state) == 1.3
    assert float(hass.states.get(down).state) == 2.2
    assert float(hass.states.get(delay).state) == 0.2
    await press(hass, button_id(hass, "1_mark_flat"))

    script = yaml.safe_load(
        f"""
        script:
          calibrate_left_back:
            sequence:
              - action: number.set_value
                target: {{entity_id: {up}}}
                data: {{value: 0.5}}
              - action: number.set_value
                target: {{entity_id: {down}}}
                data: {{value: 0.6}}
              - action: number.set_value
                target: {{entity_id: {delay}}}
                data: {{value: 0.1}}
        """
    )
    assert await async_setup_component(hass, "script", script)
    await hass.services.async_call("script", "calibrate_left_back", {}, blocking=True)
    await hass.async_block_till_done()
    assert entry.runtime_data is coordinator
    assert entry.options["other"] == 7
    assert not module.commands
    assert [float(hass.states.get(i).state) for i in (up, down, delay)] == [
        0.5,
        0.6,
        0.1,
    ]
    for side, expected in ((left, (500, 600, 100)), (right, (1300, 2200, 200))):
        attrs = hass.states.get(side).attributes
        assert (
            attrs["travel_up_ms"],
            attrs["travel_down_ms"],
            attrs["start_delay_ms"],
        ) == expected

    await hass.services.async_call(
        "cover",
        "set_cover_position",
        {"entity_id": left, "position": 50},
        blocking=True,
    )
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 1, "TimeInMs": 250}
    await asyncio.sleep(0.40)
    assert json.loads(module.commands[-1])["motor_2"]["Action"] == 0
    assert hass.states.get(left).attributes["current_position"] == 50
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get(up).state) == 0.5
    assert float(hass.states.get(entity(hass, "number", "2_2_up_seconds")).state) == 1.3


async def test_invalid_quick_edits_and_motion_guard(hass, module):
    entry = await add_bed(hass, module)
    up = entity(hass, "number", "1_2_up_seconds")
    delay = entity(hass, "number", "1_2_delay_seconds")
    for control, value in (
        (up, 0),
        (up, 30.1),
        (up, 0.15),
        (up, 1),
        (up, float("nan")),
        (delay, -1),
        (delay, 12),
    ):
        with pytest.raises(HomeAssistantError):
            await set_value(hass, control, value)
    assert not entry.options and not module.commands
    await press(hass, button_id(hass, "1_back_up"))
    with pytest.raises(HomeAssistantError):
        await set_value(hass, up, 4.5)
    # Calibrating the idle side is allowed during a movement on the other side.
    await set_value(hass, entity(hass, "number", "2_2_up_seconds"), 4.5)
    assert len(module.commands) == 1
    await press(hass, button_id(hass, "1_stop"))
    assert float(hass.states.get(up).state) == 12


async def test_calibration_entity_permissions(hass, module, hass_read_only_user):
    await add_bed(hass, module)
    left = entity(hass, "number", "1_2_down_seconds")
    right = entity(hass, "number", "2_2_down_seconds")
    hass_read_only_user.groups = [
        Group("Left back lowering", {"entities": {"entity_ids": {left: True}}})
    ]
    context = Context(user_id=hass_read_only_user.id)
    with pytest.raises(Unauthorized):
        await set_value(hass, right, 2.5, context)
    await set_value(hass, left, 2.5, context)
    assert float(hass.states.get(left).state) == 2.5
    assert float(hass.states.get(right).state) == 12
    assert not module.commands
