"""Verify module layout decoding and physical motor targeting."""

import pytest
from custom_components.auping_connect.api import ModuleConfig
from custom_components.auping_connect.layout import (
    controls_for_layout,
    detect_layout,
    validate_layout,
)


@pytest.mark.parametrize(
    ("cbu", "code", "sync", "base", "second", "synchronized"),
    [
        (31, 30, None, "1m", "none", False),
        (31, 31, 0, "2m", "none", False),
        (31, 32, 0, "3m", "none", False),
        (21, 20, 0, "royal2", "none", False),
        (22, 21, 0, "royal5", "none", False),
        (33, 33, 1, "1m", "1m", True),
        (33, 34, 0, "1m", "2m", False),
        (33, 35, 0, "1m", "3m", False),
        (33, 36, 0, "2m", "1m", False),
        (33, 37, 0, "2m", "2m", False),
        (33, 38, 0, "2m", "3m", False),
        (33, 39, 0, "3m", "1m", False),
        (33, 40, 0, "3m", "2m", False),
        (33, 41, 1, "3m", "3m", True),
        (23, 22, 1, "royal2", "royal2", True),
        (23, 23, 0, "royal2", "royal5", False),
        (23, 24, 0, "royal5", "royal2", False),
        (23, 25, 0, "royal5", "royal5", False),
    ],
)
def test_known_layout(cbu, code, sync, base, second, synchronized):
    module = ModuleConfig(
        "Test", "02:00:00:00:00:01", cbu_type=cbu, bed_type=code, sync=sync
    )
    assert detect_layout(module) == {
        "base": base,
        "second_base": second,
        "synchronized": synchronized,
    }


@pytest.mark.parametrize(
    ("cbu", "code", "sync"),
    [
        (None, 31, 0),
        (31, None, 0),
        (32, 31, 0),
        (31, 33, 1),
        (23, 37, 0),
        (33, 37, None),
        (33, 37, 2),
        (23, 26, 0),
    ],
)
def test_unknown_layout(cbu, code, sync):
    module = ModuleConfig(
        "Test", "02:00:00:00:00:01", cbu_type=cbu, bed_type=code, sync=sync
    )
    assert detect_layout(module) is None


@pytest.mark.parametrize(
    ("base", "second", "synchronized"),
    [
        ("unknown", "none", False),
        ("1m", "foo", False),
        ("1m", "none", True),
        ("2m", "royal2", False),
        ("royal5", "3m", False),
        ("2m", "2m", 1),
    ],
)
def test_invalid_layout(base, second, synchronized):
    with pytest.raises(ValueError):
        validate_layout(base, second, synchronized)


def test_single_motor_is_back_and_targets_whole_bed():
    controls = controls_for_layout("1m", "none", False)
    assert [control.unique_id_suffix for control in controls] == [
        "0_back_up",
        "0_back_down",
        "0_stop",
    ]
    assert [(control.action, control.motors) for control in controls] == [
        (1, (2,)),
        (2, (2,)),
        (0, ()),
    ]
    assert [control.label for control in controls] == [
        "Raise back",
        "Lower back",
        "Stop",
    ]
    assert all(control.channel_count == 3 for control in controls)


def test_mixed_royal_sides():
    controls = controls_for_layout("royal5", "royal2", False)
    by_id = {control.unique_id_suffix: control for control in controls}
    assert len(by_id) == len(controls)
    assert by_id["1_lumbar_up"].motors == (4,)
    assert by_id["1_feet_down"].motors == (5,)
    assert by_id["1_legs_up"].label == "Left raise upper legs"
    assert by_id["2_legs_up"].motors == (3,)
    assert by_id["2_stop"].channel_count == 3
    assert by_id["0_stop"].channel_count == 5
    assert by_id["0_back_up"].label == "Both raise back"
    assert by_id["0_all_down"].motors == (1, 2, 3, 4, 5)
    assert by_id["0_feet_up"].motors == (5,)
    assert "2_feet_up" not in by_id


def test_synchronized_mattress_has_only_combined_controls():
    controls = controls_for_layout("1m", "3m", True)
    assert {control.cbu for control in controls} == {0}
    assert {control.section for control in controls} == {"back", "stop"}
    assert all(control.motors == (2,) for control in controls if control.action)


def test_synchronized_all_moves_only_shared_royal_channels():
    controls = controls_for_layout("royal2", "royal5", True)
    assert {control.cbu for control in controls} == {0}
    assert {control.section for control in controls} == {"back", "legs", "all", "stop"}
    assert all(control.channel_count == 5 for control in controls)
    assert {control.motors for control in controls if control.section == "all"} == {
        (2, 3)
    }
    assert {control.motors for control in controls if control.section == "stop"} == {()}
