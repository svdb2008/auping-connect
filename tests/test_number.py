"""Use Home Assistant number entities to read and control bed section positions."""

import asyncio
import json

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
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


def number_id(hass, side, section):
    entity_id = er.async_get(hass).async_get_entity_id(
        "number", DOMAIN, f"{MAC}_{side}_{section}_position"
    )
    assert entity_id is not None
    return entity_id


async def set_percent(hass, entity_id, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


async def test_number_tracks_position_and_zero_stops(hass, module):
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "travel_ms": {"2": [100, 200], "3": [200, 300]},
            "start_delay_ms": {"2": 0, "3": 0},
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    back = number_id(hass, 1, "back")
    group = number_id(hass, 1, "all")
    right = number_id(hass, 2, "back")
    state = hass.states.get(back)
    assert state.state == "unknown"
    assert state.attributes["mode"] == "slider"
    assert state.attributes["unit_of_measurement"] == "%"
    assert (
        state.attributes["min"],
        state.attributes["max"],
        state.attributes["step"],
    ) == (0, 100, 1)
    for rejected in (50, -1, 101, 10.5):
        with pytest.raises(HomeAssistantError):
            await set_percent(hass, back, rejected)
    assert not module.commands
    await press(hass, button_id(hass, "1_mark_flat"))
    assert float(hass.states.get(back).state) == 0
    assert hass.states.get(right).state == "unknown"

    await set_percent(hass, group, 50)
    assert json.loads(module.commands[-1]) == {
        "CBU": 1,
        "motor_1": {"Action": 0, "TimeInMs": 0},
        "motor_2": {"Action": 1, "TimeInMs": 50},
        "motor_3": {"Action": 1, "TimeInMs": 100},
    }
    await asyncio.sleep(0.15)
    assert json.loads(module.commands[-1])["motor_3"] == {"Action": 0, "TimeInMs": 0}
    assert (
        float(hass.states.get(group).state) == float(hass.states.get(back).state) == 50
    )
    assert hass.states.get(right).state == "unknown"
    await set_percent(hass, back, 25)
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 2, "TimeInMs": 50}
    await asyncio.sleep(0.10)
    assert float(hass.states.get(back).state) == 25
    cover = er.async_get(hass).async_get_entity_id(
        "cover", DOMAIN, f"{MAC}_1_back_cover"
    )
    assert hass.states.get(cover).attributes["current_position"] == 25
    assert len(module.commands) == 4


async def test_delay_only_changes_drawing_metadata(hass, module):
    entry = await add_bed(hass, module)
    coordinator = entry.runtime_data
    await coordinator.async_set_timing(1, 2, "delay", 0.3)
    await coordinator.async_set_timing(1, 2, "up", 0.5)
    await coordinator.async_set_timing(1, 2, "down", 0.8)
    await press(hass, button_id(hass, "1_mark_flat"))
    back = number_id(hass, 1, "back")
    cover = er.async_get(hass).async_get_entity_id(
        "cover", DOMAIN, f"{MAC}_1_back_cover"
    )
    await set_percent(hass, back, 20)
    await asyncio.sleep(0.16)
    assert json.loads(module.commands[0])["motor_2"] == {"Action": 1, "TimeInMs": 100}
    for delay in (300, 0, 400):
        await coordinator.async_set_timing(1, 2, "delay", delay / 1000)
        attrs = hass.states.get(cover).attributes
        assert attrs["motor_travel"][0]["delay"] == delay
        assert float(hass.states.get(back).state) == attrs["current_position"] == 20
        assert attrs["estimated_ms"] == 100
        assert len(module.commands) == 2
    await set_percent(hass, back, 10)
    assert json.loads(module.commands[-1])["motor_2"] == {"Action": 2, "TimeInMs": 80}
    await asyncio.sleep(0.14)
    assert float(hass.states.get(back).state) == 10
    assert len(module.commands) == 4


@pytest.mark.parametrize(
    ("cbu_type", "bed_type", "sync"), [(31, 30, 0), (33, 34, 0), (33, 37, 1)]
)
async def test_number_matches_every_cover_in_layout(
    hass, module, cbu_type, bed_type, sync
):
    module.cbu_type, module.bed_type, module.sync = cbu_type, bed_type, sync
    entry = await add_bed(hass, module)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    expected = {
        e.unique_id.removesuffix("_cover") for e in entities if e.domain == "cover"
    }
    numbers = {
        e.unique_id.removesuffix("_position")
        for e in entities
        if e.domain == "number" and e.unique_id.endswith("_position")
    }
    assert expected and numbers == expected
    assert not module.commands
