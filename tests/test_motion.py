"""Verify elapsed motor timing estimates through interrupts and side selection."""

import pytest
from custom_components.auping_connect import motion
from custom_components.auping_connect.layout import controls_for_layout


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 100.0

    timer = Clock()
    monkeypatch.setattr(motion, "monotonic", lambda: timer.now)
    return timer


def tracker(base="3m", second="none", synchronized=False):
    return motion.MotionTracker(controls_for_layout(base, second, synchronized))


def test_unknown_baseline_tracks_direction_only(clock):
    bed = tracker()
    assert bed.position(0) is None
    bed.apply(0, 1, {2: 1000}, clock.now)
    assert bed.moving(0)
    assert bed.direction(0, (1, 2, 3)) == 1
    assert bed.next_deadline() == 101
    clock.now += 1
    assert not bed.moving(0)
    assert bed.next_deadline() is None
    assert bed.direction(0, (2,)) == 0
    assert bed.position(0) is None


def test_ack_delay_stop_and_repeat_commands(clock):
    bed = tracker()
    bed.mark_flat(0)
    clock.now = 100.4
    bed.apply(0, 1, {1: 3000, 2: 1500}, 100)
    assert bed.position(0) == {1: 400, 2: 400, 3: 0}
    clock.now = 100.7
    # Sending a new frame releases motor 1 and renews motor 2's timer.
    bed.apply(0, 1, {2: 2000}, 100.6)
    assert bed.position(0) == {1: 600, 2: 700, 3: 0}
    assert bed.direction(0, (1,)) == 0
    assert bed.next_deadline() == pytest.approx(102.6)
    clock.now = 101.2
    bed.apply(0, 0, {}, 101.1)
    assert bed.position(0) == {1: 600, 2: 1100, 3: 0}
    assert not bed.moving(0)
    assert bed.next_deadline() is None


def test_staggered_expiry_and_position_clamps(clock):
    bed = tracker()
    bed.mark_flat(0)
    bed.apply(0, 1, {2: 30000, 3: 1000}, 100)
    assert bed.next_deadline() == 101
    clock.now = 101
    assert bed.next_deadline() == 112
    assert bed.position(0) == {1: 0, 2: 1000, 3: 1000}
    clock.now = 135
    assert bed.next_deadline() is None
    bed.apply(0, 1, {2: 1000}, 135)
    clock.now = 136
    assert bed.position(0)[2] == 12000
    bed.apply(0, 2, {2: 2000, 3: 2000}, 136)
    clock.now = 138
    assert bed.position(0) == {1: 0, 2: 10000, 3: 0}


def test_split_overlap_stop_only_affects_addressed_side(clock):
    bed = tracker("2m", "2m")
    bed.mark_flat(0)
    bed.apply(0, 1, {2: 3000}, 100)
    clock.now = 100.5
    assert bed.position(0) == {2: 500, 3: 0}
    bed.apply(1, 2, {2: 100}, 100.5)
    assert bed.direction(0, (2,)) == 0
    assert bed.moving(0)
    assert bed.next_deadline() == pytest.approx(100.6)
    clock.now = 101
    assert bed.position(1) == {2: 400, 3: 0}
    assert bed.position(2) == {2: 1000, 3: 0}
    assert bed.position(0) is None
    assert bed.direction(0, (2,)) == 1
    bed.apply(0, 0, {}, 101)
    assert not bed.moving(0)
    assert bed.next_deadline() is None


def test_asymmetric_both_requires_common_match_and_includes_unpaired_motors(clock):
    bed = tracker("royal2", "royal5")
    bed.mark_flat(1)
    assert bed.position(0) is None
    bed.mark_flat(2)
    assert bed.position(0) == {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    bed.apply(0, 1, {2: 100, 4: 250}, 100)
    clock.now = 101
    assert bed.position(1) == {2: 100, 3: 0}
    assert bed.position(2) == {1: 0, 2: 100, 3: 0, 4: 250, 5: 0}
    assert bed.position(0) == {1: 0, 2: 100, 3: 0, 4: 250, 5: 0}
    bed.apply(2, 2, {4: 250}, 101)
    clock.now = 102
    assert bed.position(0) == {1: 0, 2: 100, 3: 0, 4: 0, 5: 0}
    bed.invalidate(2)
    assert bed.position(2) is None
    assert bed.position(0) is None
    assert bed.position(1) == {2: 100, 3: 0}


def test_synchronized_only_exposes_shared_sections(clock):
    bed = tracker("1m", "3m", True)
    bed.mark_flat(0)
    assert bed.position(0) == {2: 0}
    with pytest.raises(ValueError):
        bed.mark_flat(1)
    bed.apply(0, 1, {2: 500}, 100)
    bed.invalidate(0)
    assert bed.position(0) is None
    assert bed.next_deadline() is None
    assert not bed.moving(0)


def test_hold_establishes_reference_only_after_continuous_travel(clock):
    bed = tracker("1m")
    bed.apply_frame(0, {2: -1200}, clock.now)
    clock.now += 2
    assert bed.percent(0, (2,)) is None
    with pytest.raises(ValueError):
        bed.plan(0, (2,), 10)
    for _ in range(24):
        bed.apply_frame(0, {2: -1200}, clock.now)
        assert bed.percent(0, (2,)) is None
        clock.now += 0.5
    assert bed.percent(0, (2,)) == 0
    assert bed.plan(0, (2,), 25) == {0: {2: 3000}}
    assert not bed.moving(0)


def test_partial_stop_followed_by_asymmetric_return(clock):
    bed = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [15000, 8000]}, {"2": 0}
    )
    bed.mark_flat(0)
    bed.apply_frame(0, {2: 30000}, clock.now)
    clock.now += 9
    bed.apply_frame(0, {}, clock.now)
    assert bed.percent(0, (2,)) == 60
    assert bed.plan(0, (2,), 60) == {}
    assert bed.plan(0, (2,), 20) == {0: {2: -3200}}
    bed.apply_frame(0, {2: -3200}, clock.now)
    clock.now += 1.6
    assert bed.percent(0, (2,)) == 40
    clock.now += 1.6
    assert bed.percent(0, (2,)) == 20
    assert bed.position(0) == {2: 3000}


def test_group_target_uses_real_side_and_section_offsets(clock):
    bed = tracker("2m", "2m")
    bed.mark_flat(0)
    bed.apply_frame(1, {2: 9000, 3: 2750}, clock.now)
    bed.apply_frame(2, {2: 3000, 3: 7250}, clock.now)
    clock.now += 10
    assert bed.percent(0, (2, 3)) == 50
    assert bed.position(0) is None
    expected = {1: {2: -3000, 3: 2250}, 2: {2: 3000, 3: -2250}}
    assert bed.plan(0, (2, 3), 50) == expected
    for side, frame in expected.items():
        bed.apply_frame(side, frame, clock.now)
    clock.now += 3
    assert bed.position(0) == {2: 6000, 3: 5000}
    assert bed.plan(0, (2, 3), 75) == {0: {2: 3000, 3: 2500}}


def test_motor_travel_includes_take_up_on_short_taps_and_renewals(clock):
    bed = tracker()
    bed.mark_flat(0)
    assert [bed.start_delay_ms(motor) for motor in (1, 2, 3)] == [1500, 1500, 1000]
    assert bed.plan(0, (1, 2, 3), 50) == {0: {1: 4000, 2: 6000, 3: 5000}}
    bed.apply_frame(0, {1: 1000, 2: 1000, 3: 1000}, clock.now)
    clock.now += 1
    bed.apply_frame(0, {}, clock.now)
    assert not bed.is_flat(0, (1, 2, 3))
    assert bed.percent(0, (1, 2, 3)) == 10
    assert bed.plan(0, (1, 2, 3), 50) == {0: {1: 3000, 2: 5000, 3: 4000}}
    clock.now += 1
    for _ in range(2):
        bed.apply_frame(0, {1: 1200, 2: 1200, 3: 1200}, clock.now)
        clock.now += 0.4
    assert bed.motor_ms(0, 2) == 1800
    assert bed.percent(0, (2,)) == 15
    assert bed.percent(0, (3,)) == 18
    assert bed.plan(0, (2,), 50) == {0: {2: 4200}}
    assert not bed.is_flat(0, (1, 2, 3))


def test_custom_timing_and_bounded_travel_from_unknown(clock):
    bed = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [7000, 5600]}, {"2": 1000}
    )
    assert bed.bounded_frames(0, {2: 30000}) == {0: {2: 7000}}
    bed.apply_frame(0, {2: 7000}, clock.now)
    clock.now += 7
    assert bed.bounded_frames(0, {2: 30000}) == {0: {2: 0}}
    assert bed.bounded_frames(0, {2: -30000}) == {0: {2: -5600}}
    assert bed.plan(0, (2,), 50) == {0: {2: -2800}}
    bed.apply_frame(0, {2: -2800}, clock.now)
    clock.now += 2.8
    assert bed.percent(0, (2,)) == 50
    assert bed.bounded_frames(0, {2: -30000}) == {0: {2: -2800}}
    assert bed.plan(0, (2,), 75) == {0: {2: 1750}}
    bed.apply_frame(0, {2: -2800}, clock.now)
    clock.now += 2.8
    assert bed.percent(0, (2,)) == 0
    assert bed.plan(0, (2,), 50) == {0: {2: 3500}}


def test_mixed_sides_only_request_motors_where_fitted(clock):
    bed = tracker("2m", "3m")
    bed.mark_flat(0)
    assert bed.sides(0, (1,)) == (2,)
    assert bed.bounded_frames(0, {1: 30000}) == {2: {1: 8000}}
    assert bed.bounded_frames(0, {2: 30000}) == {0: {2: 12000}}
    assert bed.plan(0, (1,), 50) == {2: {1: 4000}}
    assert bed.plan(0, (1, 2, 3), 50) == {
        1: {2: 6000, 3: 5000},
        2: {1: 4000, 2: 6000, 3: 5000},
    }


def test_sync_compares_only_displayed_percentages_of_shared_motors(clock):
    bed = tracker("1m", "2m")
    bed.mark_flat(0)
    bed.apply_frame(1, {2: 1100}, clock.now)
    bed.apply_frame(2, {2: 1103, 3: 2000}, clock.now)
    clock.now += 3
    assert bed.paired_positions() == {"back": (9, 9)}
    assert bed.sync_plan(1) == bed.sync_plan(2) == {}
    assert bed.favourite_frames(0) == {1: {2: 1100}, 2: {2: 1103, 3: 2000}}
    bed.recalibrate(2, 2, (12000, 12000, 0))
    assert bed.paired_positions() == {"back": (9, 9)}
    assert bed.sync_plan(1) == bed.sync_plan(2) == {}
    assert bed.plan(0, (2,), 50) == {1: {2: 4900}, 2: {2: 4897}}
