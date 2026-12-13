"""Verify the editable alarm entities through native HA actions and module readback."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from test_alarms import alarm_module, device_id_for
from test_integration import DOMAIN, MAC, add_bed, hass_config_dir, press

__all__ = ["alarm_module", "hass_config_dir"]

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def entity(hass, domain, suffix):
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{MAC}_{suffix}")


async def set_time(hass, target, time):
    await hass.services.async_call(
        "datetime", "set_value", {"entity_id": target, "datetime": time}, blocking=True
    )


async def test_independent_alarms(hass, alarm_module):
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    assert entity(hass, "datetime", "0_wake_up_time") is None
    assert entity(hass, "button", "0_clear_alarm") is None
    reg = er.async_get(hass)
    when = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    for cbu in (1, 2):
        editable = entity(hass, "datetime", f"{cbu}_wake_up_time")
        clear = entity(hass, "button", f"{cbu}_clear_alarm")
        sensor = entity(hass, "sensor", "alarm_a" if cbu == 1 else "alarm_b")
        for entity_id in (editable, clear, sensor):
            assert reg.async_get(entity_id).device_id == device_id
        assert hass.states.get(editable).state == "unknown"
        # A local user action programs this side only and updates the sensor.
        side_time = when + timedelta(hours=cbu)
        await set_time(hass, editable, side_time.isoformat())
        assert alarm_module.alarm_calls[-1]["cbu"] == str(cbu)
        assert alarm_module.alarm_calls[-1]["time"] == str(int(side_time.timestamp()))
        assert hass.states.get(editable).state == side_time.isoformat()
        assert hass.states.get(sensor).state == side_time.isoformat()

    left = entity(hass, "datetime", "1_wake_up_time")
    right = entity(hass, "datetime", "2_wake_up_time")
    clear_left = entity(hass, "button", "1_clear_alarm")
    await press(hass, clear_left)
    assert alarm_module.alarm_calls[-1]["cbu"] == "1"
    assert alarm_module.alarm_calls[-1]["time"] == "0"
    assert hass.states.get(left).state == "unknown"
    assert hass.states.get(right).state == (when + timedelta(hours=2)).isoformat()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entity(hass, "datetime", "2_wake_up_time") == right
    assert entity(hass, "button", "1_clear_alarm") == clear_left
    assert hass.states.get(right).state == (when + timedelta(hours=2)).isoformat()
    assert len(alarm_module.alarm_calls) == 3
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.get(right).state == "unavailable"
    assert hass.states.get(clear_left).state == "unavailable"


@pytest.mark.parametrize("synchronized", [False, True])
async def test_whole_bed_time(hass, alarm_module, synchronized):
    when = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    alarm_module.alarm_a_utc = int(when.timestamp())
    if synchronized:
        alarm_module.sync = 1
    else:
        alarm_module.cbu_type, alarm_module.bed_type = 31, 30
    await add_bed(hass, alarm_module)
    for cbu in (1, 2):
        assert entity(hass, "datetime", f"{cbu}_wake_up_time") is None
        assert entity(hass, "button", f"{cbu}_clear_alarm") is None
    editable = entity(hass, "datetime", "0_wake_up_time")
    # Synchronized alarms can be adjusted as one even if the module currently
    # reports conflicting slots. Their raw timestamp sensors remain inspectable.
    assert hass.states.get(editable).state == (
        "unknown" if synchronized else when.isoformat()
    )
    assert hass.states.get(entity(hass, "sensor", "alarm_a")).state == when.isoformat()
    if synchronized:
        assert hass.states.get(entity(hass, "sensor", "alarm_b")).state == "unknown"
    await set_time(hass, editable, when.isoformat())
    assert alarm_module.alarm_calls[-1]["cbu"] == "0"
    assert hass.states.get(editable).state == when.isoformat()
    await press(hass, entity(hass, "button", "0_clear_alarm"))
    assert alarm_module.alarm_calls[-1]["cbu"] == "0"
    assert alarm_module.alarm_a_utc == alarm_module.alarm_b_utc == 0
    assert hass.states.get(editable).state == "unknown"
    assert not alarm_module.commands


async def test_datetime_input_validation(hass, alarm_module):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    await add_bed(hass, alarm_module)
    target = entity(hass, "datetime", "1_wake_up_time")
    for time in (
        "2000-01-01 09:00",
        "2050-01-01 09:00",
        "2030-03-31 02:30",
        "2030-10-27 02:30",
    ):
        with pytest.raises(HomeAssistantError):
            await set_time(hass, target, time)
    assert not alarm_module.alarm_calls
    await set_time(hass, target, "2030-10-27T02:30:00+01:00")
    assert hass.states.get(target).state == "2030-10-27T01:30:00+00:00"
    alarm_module.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await set_time(hass, target, "2030-10-28T07:00:00Z")
    assert hass.states.get(target).state == "2030-10-27T01:30:00+00:00"


async def test_reconfigure_synchronized_alarm(hass, alarm_module):
    entry = await add_bed(hass, alarm_module)
    await entry.runtime_data.async_set_wake_setting(1, "lift_time", 2.0)
    await entry.runtime_data.async_set_wake_setting(1, "full_rise", True)
    old_switch = entity(hass, "switch", "1_alarm_full_rise")
    old_left = entity(hass, "datetime", "1_wake_up_time")
    old_right = entity(hass, "button", "2_clear_alarm")
    sensor = entity(hass, "sensor", "alarm_a")
    alarm_module.sync = 1
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    form = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": alarm_module.host}
    )
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"duration_ms": 1000}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get(old_left) is registry.async_get(old_right) is None
    assert registry.async_get(old_switch) is None
    assert "alarm_settings" not in entry.options
    assert hass.states.get(entity(hass, "switch", "0_alarm_full_rise")).state == "off"
    assert entity(hass, "datetime", "0_wake_up_time")
    assert entity(hass, "button", "0_clear_alarm")
    assert entity(hass, "sensor", "alarm_a") == sensor
    assert not alarm_module.alarm_calls
