"""Deterministic map-space trajectories. One map pixel represents one cm."""
import math

import numpy as np
import pytest

from gated_kalman import HybridGatedKalmanFilter


@pytest.mark.parametrize("point", [(300, 400), (750, 1400), (800, 2000), (1400, 2700),
                                   (786.5636324582428, 1881.9994152626184)])
def test_stationary_does_not_reset(point):
    tracker = HybridGatedKalmanFilter(clock=lambda: frame / 40)
    for frame in range(401):
        assert tracker.add_data("R1", *point) == point
        assert tracker.get_all_data() == {"R1": point}


@pytest.mark.parametrize("fps", [10, 20, 40, 60])
@pytest.mark.parametrize("speed", [-600, -300, 200, 300, 600])
def test_motion_and_reversal(fps, speed):
    tracker = HybridGatedKalmanFilter(clock=lambda: t)
    for frame in range(4 * fps + 1):
        t = frame / fps
        point = (800, 1400 + speed * min(t, 4 - t))
        result = tracker.add_data("B3", *point)
        assert result is not None
        # Instantaneous reversal can lag one frame before direction confirmation.
        bound = 2 * abs(speed) / fps + 1 if frame == 2 * fps + 1 else 1
        assert math.dist(result, point) < bound


def test_noise_and_outlier_rejection():
    rng = np.random.default_rng(27)
    tracker = HybridGatedKalmanFilter(clock=lambda: frame / 40)
    errors = []
    for frame in range(161):
        point = (800, 2000) + rng.normal(0, 3, 2)
        result = tracker.add_data("B1", *point)
        errors.append(math.dist(result, (800, 2000)))
    assert np.mean(errors) < 3
    for point in [(800, 2110), (200, 500), (math.nan, 0), (math.inf, 0)]:
        frame += 1
        assert tracker.add_data("B1", *point) is None
        assert tracker.get_all_data()["B1"] == result


def test_gate_reacquisition_timeout_and_target_isolation():
    flags = {}
    tracker = HybridGatedKalmanFilter(clock=lambda: t, guess_flags=flags)
    t = 0
    tracker.add_data("B1", 800, 2000)
    for i, x in enumerate([100, 400, 101, 102], start=1):
        t = i / 40
        assert tracker.add_data("B1", x, 100) is None
        assert tracker.get_all_data()["B1"] == (800, 2000)
    t += 0.025
    assert tracker.add_data("B1", 103, 100) == (103, 100)
    t += 2.1
    tracker.add_data("R1", 400, 400)
    assert tracker.get_all_data() == {"R1": (400, 400)}
    assert flags == {"B1": True, "R1": False}
    assert tracker.add_data("B1", 1200, 2100) == (1200, 2100)
    assert not flags["B1"]


def test_prediction_accounts_for_frame_gap_and_repeated_reads():
    tracker = HybridGatedKalmanFilter(clock=lambda: t)
    for t in [0, .025, .05, .08, .12, .15, .18, .2, .6]:
        point = (800 + 500 * t, 1400)
        result = tracker.add_data("R1", *point)
        assert result is not None and math.dist(result, point) < 1
        for _ in range(5):
            assert tracker.get_all_data()["R1"] == result


@pytest.mark.parametrize("fps", [10, 20, 40, 60])
def test_noisy_motion(fps):
    rng = np.random.default_rng(27)
    errors = []
    for _ in range(20):
        tracker = HybridGatedKalmanFilter(clock=lambda: t)
        for frame in range(4 * fps + 1):
            t = frame / fps
            point = np.array([800, 500 + t * 300])
            result = tracker.add_data("R1", *(point + rng.normal(0, 3, 2)))
            assert result is not None
            errors.append(math.dist(result, point))
    assert np.mean(errors) < 4
    assert np.percentile(errors, 95) < 10
