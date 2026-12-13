"""Verify calibration forms, saved timings and reload through Home Assistant."""

import probatio as vol
import pytest
from homeassistant import data_entry_flow
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from test_integration import add_bed, button_id, hass_config_dir, module, press

__all__ = ["hass_config_dir", "module"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def frontend_fields(form):
    fields = vol.to_field_list(
        form["data_schema"], custom_serializer=cv.custom_serializer
    )
    return {field["name"]: field for field in fields}


async def test_edit_calibration_seconds_reloads_and_preserves_options(hass, module):
    module.sync = 1  # A single mattress spanning two synchronized bases.
    entry = await add_bed(hass, module)
    original_runtime = entry.runtime_data
    # The user or another action can save a favourite while this dialog is open.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] is data_entry_flow.FlowResultType.FORM
    fields = frontend_fields(flow)
    assert {name: field["default"] for name, field in fields.items()} == {
        "motor_2_up": 12.0,
        "motor_2_start_delay": 1.5,
        "motor_2_down": 12.0,
        "motor_3_up": 10.0,
        "motor_3_start_delay": 1.0,
        "motor_3_down": 10.0,
    }
    for name, field in fields.items():
        assert field["selector"]["number"] == {
            "unit_of_measurement": "s",
            "min": 0.0 if name.endswith("_start_delay") else 0.1,
            "max": 30.0,
            "step": 0.1,
            "mode": "box",
        }
    favourites = {
        "layout": dict(original_runtime.layout),
        "positions": {"1": {"2": 500, "3": 0}},
    }
    hass.config_entries.async_update_entry(
        entry, options={"favourites": favourites, "other": 123}
    )
    submitted = {
        "motor_2_up": 10.1,
        "motor_2_start_delay": 1.7,
        "motor_2_down": 12.7,
        "motor_3_up": 0.1,
        "motor_3_start_delay": 0.0,
        "motor_3_down": 30.0,
    }
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], submitted
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {
        "favourites": favourites,
        "other": 123,
        "travel_ms": {"2": [10100, 12700], "3": [100, 30000]},
        "start_delay_ms": {"2": 1700, "3": 0},
    }
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not original_runtime
    assert entry.runtime_data.motion.travel_ms(2, 1) == 10100
    assert entry.runtime_data.motion.travel_ms(2, 2) == 12700
    assert module.commands == []
    reopened = await hass.config_entries.options.async_init(entry.entry_id)
    assert {
        name: meta["default"] for name, meta in frontend_fields(reopened).items()
    } == submitted


@pytest.mark.parametrize(
    ("cbu", "profile", "motors"), [(31, 30, (2,)), (22, 21, (1, 2, 3, 4, 5))]
)
async def test_calibration_shows_only_installed_motors(
    hass, module, cbu, profile, motors
):
    module.cbu_type, module.bed_type = cbu, profile
    entry = await add_bed(hass, module)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    fields = frontend_fields(form)
    assert list(fields) == [
        f"motor_{motor}_{direction}"
        for motor in motors
        for direction in ("up", "start_delay", "down")
    ]
    expected_delays = {1: 1.5, 2: 1.5, 3: 1.0, 4: 0.0, 5: 0.0}
    assert all(
        fields[f"motor_{motor}_start_delay"]["default"] == expected_delays[motor]
        for motor in motors
    )
    assert module.commands == []


async def test_calibration_rejects_fractional_tenths_without_reloading(hass, module):
    module.cbu_type, module.bed_type = 31, 30
    entry = await add_bed(hass, module)
    runtime = entry.runtime_data
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"motor_2_up": 1.01, "motor_2_down": 3.2, "motor_2_start_delay": 0.1},
    )
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"motor_2_up": "travel_time_step"}
    assert frontend_fields(result)["motor_2_down"]["default"] == 3.2
    assert entry.options == {}
    assert entry.runtime_data is runtime
    assert module.commands == []


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        (1.2, "start_delay_range"),
        (1.3, "start_delay_range"),
        (0.25, "travel_time_step"),
    ],
)
async def test_upward_start_delay_must_be_less_than_total_and_whole_tenths(
    hass, module, delay, expected
):
    module.cbu_type, module.bed_type = 31, 30
    entry = await add_bed(hass, module)
    runtime = entry.runtime_data
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"motor_2_up": 1.2, "motor_2_down": 3.2, "motor_2_start_delay": delay},
    )
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"motor_2_start_delay": expected}
    assert frontend_fields(result)["motor_2_up"]["default"] == 1.2
    assert entry.runtime_data is runtime
    assert not entry.options
    assert module.commands == []


@pytest.mark.parametrize("legacy_up", [200, 1500])
async def test_legacy_short_raise_time_defaults_to_zero_start_delay(
    hass, module, legacy_up
):
    module.cbu_type, module.bed_type = 31, 30
    entry = await add_bed(hass, module)
    hass.config_entries.async_update_entry(
        entry, options={"travel_ms": {"2": [legacy_up, 1200]}}
    )
    form = await hass.config_entries.options.async_init(entry.entry_id)
    defaults = {name: field["default"] for name, field in frontend_fields(form).items()}
    assert defaults == {
        "motor_2_up": legacy_up / 1000,
        "motor_2_start_delay": 0,
        "motor_2_down": 1.2,
    }
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], defaults
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["start_delay_ms"] == {"2": 0}
    assert entry.options["travel_ms"] == {"2": [legacy_up, 1200]}
    assert module.commands == []


async def test_split_calibration_uses_only_motors_on_each_physical_side(hass, module):
    module.bed_type = 35  # Independent left 1M and right 3M.
    entry = await add_bed(hass, module)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert list(frontend_fields(form)) == [
        f"motor_{side}_{motor}_{field}"
        for side, motors in ((1, (2,)), (2, (1, 2, 3)))
        for motor in motors
        for field in ("up", "start_delay", "down")
    ]
    assert module.commands == []


async def test_split_legacy_inheritance_and_concurrent_number_edits(hass, module):
    from custom_components.auping_connect.calibration import timing

    entry = await add_bed(hass, module)
    shared_travel = {"2": [11000, 12900], "3": [13000, 15800]}
    shared_delays = {"2": 1200, "3": 900}
    hass.config_entries.async_update_entry(
        entry, options={"travel_ms": shared_travel, "start_delay_ms": shared_delays}
    )
    form = await hass.config_entries.options.async_init(entry.entry_id)
    submitted = {
        name: field["default"] for name, field in frontend_fields(form).items()
    }
    for side in (1, 2):
        assert submitted[f"motor_{side}_2_up"] == 11.0
        assert submitted[f"motor_{side}_2_down"] == 12.9
        assert submitted[f"motor_{side}_2_start_delay"] == 1.2
        assert submitted[f"motor_{side}_3_up"] == 13.0
    # The number entities changed two settings while this options dialog was open.
    hass.config_entries.async_update_entry(
        entry,
        options={
            "travel_ms": {**shared_travel, "1_2": [10500, 12900]},
            "start_delay_ms": {**shared_delays, "2_3": 500},
            "other": {"test": 1},
        },
    )
    submitted.update(motor_1_2_down=9.7, motor_2_2_up=10.4)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], submitted
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["other"] == {"test": 1}
    assert timing(entry.options, 1, 2) == (10500, 9700, 1200)
    assert timing(entry.options, 2, 2) == (10400, 12900, 1200)
    assert timing(entry.options, 1, 3) == (13000, 15800, 900)
    assert timing(entry.options, 2, 3) == (13000, 15800, 500)
    assert entry.options["travel_ms"]["2"] == [11000, 12900]
    motion = entry.runtime_data.motion
    assert motion.travel_ms(2, 1, 1) == 10500
    assert motion.travel_ms(2, 1, 2) == 10400
    assert motion.travel_ms(2, 1, 0) is None
    assert motion.start_delay_ms(3, 1) == 900
    assert motion.start_delay_ms(3, 2) == 500
    assert module.commands == []


async def test_split_delay_cross_validation_uses_submitted_side_and_latest_travel(
    hass, module
):
    entry = await add_bed(hass, module)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    submitted = {
        name: field["default"] for name, field in frontend_fields(form).items()
    }
    # Left back travel was shortened independently while the form was open.
    hass.config_entries.async_update_entry(
        entry, options={"travel_ms": {"1_2": [5000, 12000]}}
    )
    submitted["motor_1_2_start_delay"] = 6.0
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], submitted
    )
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"motor_1_2_start_delay": "start_delay_range"}
    fields = frontend_fields(result)
    assert fields["motor_1_2_up"]["default"] == 5.0
    assert fields["motor_2_2_up"]["default"] == 12.0
    assert entry.options == {"travel_ms": {"1_2": [5000, 12000]}}
    assert module.commands == []


async def test_bulk_calibration_reopens_for_layout_changed_in_another_tab(hass, module):
    entry = await add_bed(hass, module)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    split = {name: field["default"] for name, field in frontend_fields(form).items()}
    split["motor_1_2_up"] = 6.5

    module.cbu_type, module.bed_type = 31, 30
    change = await hass.config_entries.flow.async_init(
        entry.domain, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    await hass.config_entries.flow.async_configure(
        change["flow_id"], {"host": module.host}
    )
    await hass.config_entries.flow.async_configure(
        change["flow_id"], {"duration_ms": 1000}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data

    fresh = await hass.config_entries.options.async_configure(form["flow_id"], split)
    assert fresh["type"] is data_entry_flow.FlowResultType.FORM
    assert fresh["errors"] == {"base": "layout_changed"}
    single = {name: field["default"] for name, field in frontend_fields(fresh).items()}
    assert single == {
        "motor_2_up": 12.0,
        "motor_2_start_delay": 1.5,
        "motor_2_down": 12.0,
    }
    assert not entry.options
    assert entry.runtime_data is runtime
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**single, "motor_2_up": 11.5}
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["travel_ms"] == {"2": [11500, 12000]}
    assert module.commands == []


async def test_bulk_calibration_waits_for_confirmed_stop(hass, module):
    entry = await add_bed(hass, module)
    runtime = entry.runtime_data
    form = await hass.config_entries.options.async_init(entry.entry_id)
    values = {name: field["default"] for name, field in frontend_fields(form).items()}
    values["motor_2_2_up"] = 10.1
    right_back = button_id(hass, "2_back_up")
    right_stop = button_id(hass, "2_stop")
    await hass.services.async_call(
        entry.domain,
        "move_for",
        {"entity_id": right_back, "duration_ms": 10000},
        blocking=True,
    )
    moving = await hass.config_entries.options.async_configure(form["flow_id"], values)
    assert moving["errors"] == {"base": "bed_moving"}
    assert frontend_fields(moving)["motor_2_2_up"]["default"] == 10.1
    assert entry.runtime_data is runtime and not entry.options
    assert len(module.commands) == 1
    module.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await press(hass, right_stop)
    before = len(module.commands)
    unconfirmed = await hass.config_entries.options.async_configure(
        form["flow_id"], values
    )
    assert unconfirmed["errors"] == {"base": "bed_moving"}
    assert not entry.options and len(module.commands) == before
    module.acknowledge = True
    await press(hass, right_stop)
    result = await hass.config_entries.options.async_configure(form["flow_id"], values)
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["travel_ms"]["2_2"] == [10100, 12000]
