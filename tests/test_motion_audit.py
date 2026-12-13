"""Verify travel and target quantization on asymmetric calibrated motors."""

import pytest
from custom_components.auping_connect import motion
from custom_components.auping_connect.layout import controls_for_layout
from test_cover import cover_action, cover_for
from test_integration import DOMAIN, hass_config_dir
from test_motion import clock
from test_stops import bed, timed_move, wait_for_acknowledgement

__all__ = ["bed", "clock", "hass_config_dir"]


@pytest.mark.parametrize("interrupt", [False, True])
def test_short_lowers_retain_fractional_travel_on_both_sides(clock, interrupt):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "1m", False),
        {"1_2": [100, 10000], "2_2": [200, 10000]},
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 200}, clock.now)
    clock.now += 1
    for _ in range(25):
        tracker.apply_frame(0, {2: -1200}, clock.now, use_full_duration=True)
        clock.now += 0.04
        if interrupt:
            tracker.apply_frame(0, {}, clock.now)
            clock.now += 0.05
    tracker.apply_frame(0, {}, clock.now)
    # 1000 ms lowered is 10% of each motor. Per-pulse rounding loses that movement.
    assert tracker.paired_positions() == {"back": (90, 90)}
    assert tracker.percent(0, (2,)) == 90
    assert tracker.favourite_frames(0) == {1: {2: 90}, 2: {2: 180}}
    assert type(tracker.visual_travel(1, 2)[0]["ms"]) is int
    assert tracker.plan(0, (2,), 80) == {0: {2: -1000}}
    assert tracker.sync_plan(2) == {}
    tracker.recalibrate(1, 2, (100, 10000, 50))
    assert tracker.favourite_frames(0)[1] == {2: 90}


def test_partial_down_target_never_sends_pulse_that_increases_error(clock):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [1000, 100]}
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 501}, clock.now)
    clock.now += 1
    assert tracker.percent(0, (2,)) == 50
    # One downward millisecond would move this motor from 501 to 491.
    assert tracker.plan(0, (2,), 50) == {}
    assert tracker.plan(0, (2,), 49) == {0: {2: -1}}
    tracker.apply_frame(0, {2: -50}, clock.now)
    clock.now += 1
    assert tracker.motor_ms(0, 2) == 1
    assert tracker.plan(0, (2,), 0) == {0: {2: -1}}


def test_calibration_keeps_fractional_motor_travel(clock):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [100, 10000]}
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 100}, clock.now)
    clock.now += 1
    tracker.apply_frame(0, {2: -40}, clock.now)
    clock.now += 1
    assert tracker.motor_ms(0, 2) == 100  # Internally 99.6 upward milliseconds.
    tracker.recalibrate(0, 2, (100, 10000, 50))
    tracker.apply_frame(0, {2: -40}, clock.now)
    clock.now += 1
    assert tracker.motor_ms(0, 2) == 99  # 99.2 after another short descent.
    assert tracker.favourite_frames(0) == {0: {2: 99}}


def test_unknown_reference_requires_the_whole_stroke(clock):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [100, 100]}
    )
    started = clock.now
    tracker.apply_frame(0, {2: 100}, started)
    clock.now = started + 0.0998
    assert tracker.motor_ms(0, 2) is None
    assert tracker.bounded_frames(0, {2: 100}) == {0: {2: 1}}
    clock.now = started + 0.1
    assert tracker.motor_ms(0, 2) == 100


def test_unbroken_pulses_at_the_boundary_establish_an_endpoint(clock):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [100, 100]}
    )
    started = clock.now
    tracker.apply_frame(0, {2: 59}, started)
    tracker.apply_frame(0, {2: 41}, started + 0.059)
    clock.now = started + 1
    assert tracker.motor_ms(0, 2) == 100
    tracker.invalidate(0)
    tracker.apply_frame(0, {2: 59}, started)
    tracker.apply_frame(0, {2: 41}, started + 0.06)
    assert tracker.motor_ms(0, 2) is None


def test_split_comparisons_and_favourites_use_one_time_sample(clock, monkeypatch):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "1m", False), {"2": [1000, 1000]}
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 1000}, clock.now)
    monkeypatch.setattr(motion, "monotonic", iter([100.504, 100.506]).__next__)
    assert tracker.paired_positions() == {"back": (50, 50)}
    monkeypatch.setattr(motion, "monotonic", iter([100.502, 100.504, 100.506]).__next__)
    assert tracker.favourite_frames(0) == {1: {2: 502}, 2: {2: 502}}


def test_group_remaining_time_tracks_last_fitted_motor(clock):
    tracker = motion.MotionTracker(controls_for_layout("2m", "3m", False))
    tracker.apply_frame(1, {2: 700, 3: 900}, clock.now)
    tracker.apply_frame(2, {1: 1200}, clock.now)
    clock.now += 0.8
    assert tracker.remaining_ms(1, 0) == 100
    assert tracker.remaining_ms(2, 0) == tracker.remaining_ms(0, 0) == 400
    assert tracker.remaining_ms(1, 2) == 0


def test_snapshot_freezes_readbacks_and_restores_clock_after_exception(clock):
    tracker = motion.MotionTracker(
        controls_for_layout("1m", "none", False), {"2": [1000, 1000]}
    )
    tracker.mark_flat(0)
    tracker.apply_frame(0, {2: 1000}, clock.now)
    clock.now += 0.25
    with pytest.raises(RuntimeError), tracker.snapshot():
        clock.now += 1
        with tracker.snapshot():
            assert tracker.motor_ms(0, 2) == 250
            assert tracker.percent(0, (2,)) == 25
            assert tracker.remaining_ms(0, 0) == 750
            assert tracker.direction(0, (2,)) == 1
            assert tracker.next_deadline() == 101
            assert tracker.favourite_frames(0) == {0: {2: 250}}
            assert tracker.visual_travel(0, 2)[0]["ms"] == 250
        assert tracker.moving(0)
        raise RuntimeError("Simulated entity update failure")
    assert tracker.percent(0, (2,)) == 100
    assert tracker.remaining_ms(0, 0) == 0
    assert not tracker.moving(0)


def test_alarm_invalidation_only_forgets_back_and_moving_siblings(clock):
    tracker = motion.MotionTracker(controls_for_layout("3m", "3m", False))
    tracker.mark_flat(0)
    tracker.apply_frame(1, {1: 1000, 3: 2000}, clock.now)
    tracker.apply_frame(2, {2: 1000, 3: 2500}, clock.now)
    clock.now += 1.5
    tracker.invalidate_lift(1)
    assert tracker.motor_ms(1, 1) == 1000  # Finished before the alarm.
    assert tracker.motor_ms(1, 2) is None  # The wake-up moves the back.
    assert tracker.motor_ms(1, 3) is None  # The wake-up can interrupt the legs.
    assert not tracker.moving(1)
    assert tracker.position(2) == {1: 0, 2: 1000, 3: 1500}
    assert tracker.moving(2)


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_native_percentage_does_not_reverse_for_unreachable_fraction(hass, bed):
    [entry] = hass.config_entries.async_entries(DOMAIN)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "travel_ms": {"2": [1000, 100]}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    left = cover_for(hass, 1, "back").entity_id
    await hass.services.async_call(
        DOMAIN, "mark_flat", {"entity_id": left}, blocking=True
    )
    await timed_move(hass, 1, 501)
    assert await bed.wait_for_frames(2) == [(1, {2: 501}), (1, {})]
    await wait_for_acknowledgement(hass)
    await cover_action(hass, left, "set_cover_position", position=50)
    assert bed.frames == [(1, {2: 501}), (1, {})]
    assert hass.states.get(left).attributes["estimated_ms"] == 501
