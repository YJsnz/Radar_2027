"""Legacy 投影后的二维跟踪。2027 地图每像素 1 cm，时间单位为秒。"""
from collections import deque
from dataclasses import dataclass
import math
import time

import numpy as np


@dataclass
class _Track:
    # 两轴共享位置/速度协方差；state 两行分别是位置和速度。
    state: np.ndarray
    covariance: np.ndarray
    samples: deque
    updated: float
    candidate: tuple | None = None

    @property
    def position(self):
        return tuple(map(float, self.state[0]))


class HybridGatedKalmanFilter:
    """每个 ID 独立跟踪。拒绝返回 None，读取操作不会推进预测时间。"""

    def __init__(self, prefilter_window=3, prefilter_mode='median',
                 max_inactive_time=2.0, raw_jump_threshold=120.0,
                 pred_jump_threshold=100.0, process_noise=1e-5,
                 measurement_noise=0.1, guess_flags=None, clock=time.monotonic):
        self.window = max(1, int(prefilter_window))
        self.reduce = np.mean if prefilter_mode == 'mean' else np.median
        self.timeout = max_inactive_time
        self.raw_gate = raw_jump_threshold
        self.pred_gate = pred_jump_threshold
        self.q = process_noise
        self.r = max(measurement_noise, 1e-9)
        self.flags = guess_flags
        self.clock = clock
        self.tracks = {}

    def _start(self, name, point, now):
        # 首次定位没有速度信息，给速度较大不确定度，避免将原点当作观测。
        track = _Track(np.array([point, np.zeros(2)]),
                       np.diag([self.r, self.raw_gate ** 2]),
                       deque([(now, point)], maxlen=self.window), now)
        self.tracks[name] = track
        return track

    def _reacquire(self, track, point, now):
        # 连续三次相近的拒绝点才能替换旧轨迹，离散误检不能累计。
        count = 1
        if track.candidate is not None:
            previous, timestamp, hits = track.candidate
            gap = now - timestamp
            if 0 < gap <= min(0.5, self.timeout) and math.dist(point, previous) <= self.pred_gate:
                count += hits
        track.candidate = (point, now, count)
        return count >= 3

    def _turn_velocity(self, track, point, dt):
        # 两段连续位移方向和速度一致，且明显不同于旧速度时，尝试转向模型。
        # 孤立误检的进出方向相反，不能作为转向。跨断帧不估计短窗速度。
        if len(track.samples) < 2 or not 0 < dt <= 0.25:
            return None
        t0, p0 = track.samples[-2]
        t1, p1 = track.samples[-1]
        if not 0 < t1 - t0 <= 0.25:
            return None
        step = point - p1
        previous = (p1 - p0) * (dt / (t1 - t0))
        tolerance = self.pred_gate * 0.08
        if (math.dist(step, previous) < tolerance * 0.5 and
                math.dist(point, track.state[0] + track.state[1] * dt) > tolerance):
            return (point - p0) / (t1 - t0 + dt)
        return None

    def add_data(self, name, x, y):
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        now = self.clock()
        point = np.array([x, y], dtype=float)
        track = self.tracks.get(name)
        if track is None or now - track.updated > self.timeout:
            track = self._start(name, point, now)
        else:
            dt = max(0.0, now - track.updated)
            position, velocity = track.state
            predicted = position + dt * velocity
            # 原始门限允许预计位移。预测残差只适度放宽，防止长间隔吞掉误检。
            travel = math.hypot(*velocity) * dt
            raw_limit = self.raw_gate + travel
            residual_limit = self.pred_gate + min(self.pred_gate, travel)
            raw_jump = math.dist(point, track.samples[-1][1])
            turn = self._turn_velocity(track, point, dt)
            if turn is not None:
                predicted = track.samples[-1][1] + turn * dt
            if (raw_jump > raw_limit or
                    math.dist(point, predicted) > residual_limit):
                if not self._reacquire(track, point, now):
                    return None
                track = self._start(name, point, now)
            else:
                if turn is not None:
                    track.state[0] = track.samples[-1][1]
                    track.state[1] = turn
                    track.samples.clear()
                self._correct(track, point, now, dt)
        if self.flags is not None:
            self.flags[name] = False
        return track.position

    def _correct(self, track, point, now, dt):
        # 用上一次速度把历史样本对齐到当前时刻，跨断帧不混入旧窗口。
        if dt > 0.25:
            track.samples.clear()
        track.samples.append((now, point))
        velocity = track.state[1]
        observed = point
        if len(track.samples) >= min(3, self.window) and self.window > 1:
            observed = self.reduce([p + velocity * (now - t) for t, p in track.samples], axis=0)

        transition = np.array([[1., dt], [0., 1.]])
        prior = transition @ track.state
        innovation = observed - prior[0]
        covariance = transition @ track.covariance @ transition.T
        covariance += np.eye(2) * self.q
        velocity_noise = min(0.5, 0.1 + math.hypot(*innovation) / 10)
        covariance[1, 1] += velocity_noise
        gain = covariance[:, 0] / (covariance[0, 0] + self.r)
        track.state = prior + np.outer(gain, innovation)
        track.covariance = covariance - np.outer(gain, covariance[0])
        track.updated = now
        track.candidate = None

    def get_all_data(self):
        now = self.clock()
        for name, track in list(self.tracks.items()):
            if now - track.updated > self.timeout:
                del self.tracks[name]
                if self.flags is not None:
                    self.flags[name] = True
        return {name: track.position for name, track in self.tracks.items()}
