# 跟读路线：从 pipeline.py 的 process() 看一帧数据如何经过下面两次匹配。
# 1. VehicleTracker.update：上一帧的哪条轨迹，对应这一帧的哪个车框？
# 2. IdentityManager.assign：结合装甲板识别结果，这条轨迹对应哪台机器人？
# 例如 track_id=12 只表示跟踪器建立的第 12 条轨迹。它可能稍后才被认成 R3；
# 即使遮挡后重新建轨变成 19，比赛身份仍可能是 R3。
# 下文的默认参数来自构造函数，运行时可由 config.yaml 的 algorithm 配置覆盖。
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from .kalman import BoxKalman, WorldKalman
from .types import ArmorEvidence, Box, CarDetection, Point, TrackState


# 图像框用像素坐标 (左, 上, 右, 下) 表示。交并比 IoU = 交集面积 / 并集面积。
# 两个相同的有效框得 1，完全分离得 0；分离时把交集宽高截到 0，避免负数相乘。
def box_iou(first: Box, second: Box) -> float:
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    first_area = max(0.0, first[2] - first[0]) * max(0.0, first[3] - first[1])
    second_area = max(0.0, second[2] - second[0]) * max(0.0, second[3] - second[1])
    union = first_area + second_area - intersection
    return intersection / union if union > 0 else 0.0


# 宽高至少取 2 像素，让后面的尺寸比值和对数在退化框上仍有定义。
def _center_and_size(box: Box) -> Tuple[float, float, float, float]:
    x1, y1, x2, y2 = box
    return (
        (x1 + x2) * 0.5,
        (y1 + y2) * 0.5,
        max(x2 - x1, 2.0),
        max(y2 - y1, 2.0),
    )


@dataclass
class VehicleTrack:
    # 每辆被跟踪的车保存一个 BoxKalman。它估计框中心、宽高以及这四个量的变化速度。
    # hits 包含建轨时的第一次命中，misses 只计连续漏检，重新匹配就清零。
    track_id: int
    filter: BoxKalman
    state: TrackState = TrackState.TENTATIVE
    hits: int = 1
    misses: int = 0
    # 时间单位为秒。只做预测也会刷新 last_update_time，只有看到车才刷新 last_seen_time。
    # 因此判断丢失超时要看后者，否则每帧预测都会让轨迹一直存活。
    last_seen_time: float = 0.0
    last_update_time: float = 0.0
    confidence: float = 0.0
    observed: bool = True
    # pipeline 在检测框靠近底边的位置取点投影，分别写入裁判坐标（厘米）和显示坐标。
    # 投影失败时即使 observed 为真，这两个值也可能为空。
    world_measurement: Optional[Point] = None
    display_measurement: Optional[Point] = None
    last_armor_box: Optional[Box] = None
    last_detection_box: Optional[Box] = None

    @property
    def box(self) -> Box:
        return self.filter.box

    @property
    def measurement_box(self) -> Box:
        """Use the current detector box when observed, without Kalman display lag."""
        # 关联用卡尔曼框预测车会出现在哪里；本帧有实测时，裁剪装甲板和投影直接用检测框。
        if self.observed and self.last_detection_box is not None:
            return self.last_detection_box
        return self.box


class VehicleTracker:
    """Two-pass, globally matched vehicle tracker inspired by ByteTrack."""

    def __init__(
        self,
        high_confidence: float = 0.30,
        low_confidence: float = 0.10,
        confirm_hits: int = 2,
        remove_seconds: float = 3.0,
    ):
        self.high_confidence = float(high_confidence)
        self.low_confidence = float(low_confidence)
        if self.low_confidence > self.high_confidence:
            raise ValueError("low_confidence cannot exceed high_confidence")
        self.confirm_hits = max(1, int(confirm_hits))
        self.remove_seconds = max(float(remove_seconds), 0.1)
        self.tracks: Dict[int, VehicleTrack] = {}
        self._next_track_id = 1

    @staticmethod
    def _pair_cost(track: VehicleTrack, detection: CarDetection) -> float:
        # 先比较两个框在图像上是否像同一辆车。代价越小越合适，完全重合时为 0。
        # 检测置信度决定参加哪一轮匹配，不直接参与这里的几何打分。
        predicted = track.box
        iou = box_iou(predicted, detection.box)
        pcx, pcy, pw, ph = _center_and_size(predicted)
        dcx, dcy, dw, dh = _center_and_size(detection.box)
        # 用预测框对角线归一化。中心同样偏移 20 像素，对远处小车的影响通常更大。
        # 对角线至少取 10 像素，避免极小框把微小偏移放大。
        diagonal = max(math.hypot(pw, ph), 10.0)
        center_distance = math.hypot(dcx - pcx, dcy - pcy) / diagonal
        # 宽度变成两倍或一半，取对数再取绝对值得到相同惩罚。宽高合计再截断到 0～1。
        size_change = min(abs(math.log(dw / pw)) + abs(math.log(dh / ph)), 2.0) / 2.0
        # 几乎不重叠且中心相距过远时直接排除。仅仅没有重叠，仍可能是快速移动的同一辆车。
        if iou < 0.01 and center_distance > 1.5:
            return float("inf")
        return 0.55 * (1.0 - iou) + 0.30 * min(center_distance, 1.0) + 0.15 * size_change

    def _associate(
        self,
        tracks: Sequence[VehicleTrack],
        detections: Sequence[CarDetection],
        max_cost: float,
    ) -> Tuple[List[Tuple[int, int]], List[int], List[int]]:
        # 返回三组下标：匹配对、未匹配轨迹、未匹配检测。下标只对应本次传入的列表，
        # 例如第 0 行可能是 track_id=12，下一轮换了列表，它的行号也会变。
        if not tracks or not detections:
            return [], list(range(len(tracks))), list(range(len(detections)))
        # 矩阵的行是轨迹，列是检测框。被排除的组合保留极大代价 1e6，
        # 让整行都没有合理候选时求解器仍能工作，随后再按 max_cost 剔除。
        costs = np.full((len(tracks), len(detections)), 1e6, dtype=np.float64)
        for row, track in enumerate(tracks):
            for column, detection in enumerate(detections):
                cost = self._pair_cost(track, detection)
                if math.isfinite(cost):
                    costs[row, column] = cost
        rows, columns = linear_sum_assignment(costs)
        # 上一步用线性分配算法求一对一匹配，使总代价最小。举例：两条轨迹对两个框的代价为
        # [[0.1, 0.2], [0.2, 0.8]]，先抢 0.1 会让总和变成 0.9，交叉配对只需 0.4。
        # 这里先做全局分配再检查门限，被拒绝的配对不会在本轮重新分配。
        matches: List[Tuple[int, int]] = []
        for row, column in zip(rows.tolist(), columns.tolist()):
            if costs[row, column] <= max_cost:
                matches.append((row, column))
        matched_rows = {row for row, _ in matches}
        matched_columns = {column for _, column in matches}
        return (
            matches,
            [index for index in range(len(tracks)) if index not in matched_rows],
            [index for index in range(len(detections)) if index not in matched_columns],
        )

    def _apply_match(self, track: VehicleTrack, detection: CarDetection, timestamp: float) -> None:
        # 匹配成功后用观测修正预测。找回 LOST 轨迹时沿用原 ID，直接恢复为已确认。
        track.last_detection_box = detection.box
        track.filter.update(detection.box)
        track.last_seen_time = float(timestamp)
        track.last_update_time = float(timestamp)
        track.confidence = float(detection.confidence)
        track.observed = True
        track.misses = 0
        track.hits += 1
        if track.state in (TrackState.LOST, TrackState.CONFIRMED):
            track.state = TrackState.CONFIRMED
        elif track.hits >= self.confirm_hits:
            track.state = TrackState.CONFIRMED

    def _create_track(self, detection: CarDetection, timestamp: float) -> None:
        # 只有第一轮剩下的高分框能走到这里。默认第一次命中先试跟踪，第二次才确认。
        track_id = self._next_track_id
        self._next_track_id += 1
        state = TrackState.CONFIRMED if self.confirm_hits <= 1 else TrackState.TENTATIVE
        self.tracks[track_id] = VehicleTrack(
            track_id=track_id,
            filter=BoxKalman(detection.box, timestamp),
            state=state,
            hits=1,
            last_seen_time=float(timestamp),
            last_update_time=float(timestamp),
            confidence=float(detection.confidence),
            last_detection_box=detection.box,
        )

    def update(self, detections: Iterable[CarDetection], timestamp: float) -> List[VehicleTrack]:
        # 四帧示例（默认参数，假设框的位置始终能匹配）：
        # 0.9 建轨 → 0.8 确认 → 漏检变 LOST → 0.2 在第二轮找回，四帧共用同一 ID。
        # 若只有第一帧的 0.9，下一帧就漏检，候选轨迹会立即淘汰。
        detections = [item for item in detections if item.confidence >= self.low_confidence]
        active_tracks = [
            item for item in self.tracks.values() if item.state != TrackState.REMOVED
        ]
        # ① 先把所有有效轨迹预测到本帧时刻，包括暂时丢失的车。
        # 清空上一帧的地图测量，防止下游把旧坐标当成这一帧新测到的位置。
        for track in active_tracks:
            track.filter.predict(timestamp)
            track.last_update_time = float(timestamp)
            track.observed = False
            track.world_measurement = None
            track.display_measurement = None

        # ② 第一轮：高分框优先，与所有有效轨迹匹配。默认分数恰好 0.30 也进入这一轮。
        high = [item for item in detections if item.confidence >= self.high_confidence]
        low = [item for item in detections if item.confidence < self.high_confidence]
        matches, unmatched_track_indexes, unmatched_high_indexes = self._associate(
            active_tracks, high, max_cost=0.85
        )
        for track_index, detection_index in matches:
            self._apply_match(active_tracks[track_index], high[detection_index], timestamp)

        # ③ 第二轮：只用剩余的已确认或已丢失轨迹，尝试匹配弱检测（默认 0.10 ≤ 分数 < 0.30）。
        # 几何门限从 0.85 收紧到 0.70。弱检测可找回旧车，不能新建或确认候选轨迹。
        remaining_tracks = [active_tracks[index] for index in unmatched_track_indexes]
        recoverable = [
            track for track in remaining_tracks if track.state in (TrackState.CONFIRMED, TrackState.LOST)
        ]
        low_matches, _, _ = self._associate(recoverable, low, max_cost=0.70)
        recovered_ids = set()
        for track_index, detection_index in low_matches:
            track = recoverable[track_index]
            recovered_ids.add(track.track_id)
            self._apply_match(track, low[detection_index], timestamp)

        # ④ 两轮都没配上才算漏检。候选车直接淘汰；已确认的车按距上次实测的秒数判断。
        # remove_seconds 在这里检查，所以本帧已找回的轨迹不会再参加超时判断。
        unmatched_ids = {
            track.track_id for track in remaining_tracks if track.track_id not in recovered_ids
        }
        for track_id in unmatched_ids:
            track = self.tracks[track_id]
            track.misses += 1
            if track.state == TrackState.TENTATIVE:
                track.state = TrackState.REMOVED
            elif float(timestamp) - track.last_seen_time > self.remove_seconds:
                track.state = TrackState.REMOVED
            else:
                track.state = TrackState.LOST

        # ⑤ 用剩余高分框建立新轨迹。返回值仍包含 TENTATIVE 和 LOST，只有 REMOVED 被过滤掉。
        for detection_index in unmatched_high_indexes:
            self._create_track(high[detection_index], timestamp)

        return [
            track for track in self.tracks.values() if track.state != TrackState.REMOVED
        ]


@dataclass
class IdentityTrackState:
    # 以轨迹号为索引保存识别历史。同一条轨迹可以同时积累 R3、R4 等多个标签的分数。
    # confirmed_label 是当前确认身份，candidate_label 是正在考察的新身份。
    scores: Dict[str, float]
    confirmed_label: Optional[str] = None
    candidate_label: Optional[str] = None
    candidate_count: int = 0
    confidence: float = 0.0

    def probabilities(self) -> Dict[str, float]:
        # 例如 R3 得 3 分、R4 得 1 分，归一化后分别为 0.75 和 0.25。
        # 这是当前轨迹内部的相对支持度，只有一条有效证据也可能得到 1.0。
        total = sum(max(value, 0.0) for value in self.scores.values())
        if total <= 0:
            return {name: 0.0 for name in self.scores}
        return {name: max(value, 0.0) / total for name, value in self.scores.items()}


@dataclass
class IdentitySlot:
    # 以比赛身份为索引。例如 R3 的槽位保存其场地位置与速度，以及当前关联的轨迹号。
    # 这里的 WorldKalman 跟踪场地上的点，前面的 BoxKalman 跟踪画面里的框。
    name: str
    world_filter: WorldKalman = field(default_factory=WorldKalman)
    track_id: Optional[int] = None
    last_measured_time: Optional[float] = None
    last_display_xy: Optional[Point] = None
    confidence: float = 0.0
    guess_index: Optional[int] = None
    guess_started_at: Optional[float] = None
    blind_last_progress: float = 0.0

    def clear(self) -> None:
        self.world_filter = WorldKalman()
        self.track_id = None
        self.last_measured_time = None
        self.last_display_xy = None
        self.confidence = 0.0
        self.guess_index = None
        self.guess_started_at = None
        self.blind_last_progress = 0.0


class IdentityManager:
    """Globally unique role assignment with temporally accumulated evidence."""

    def __init__(
        self,
        class_names: Sequence[str],
        decay: float = 0.85,
        min_confidence: float = 0.60,
        min_margin: float = 0.15,
        confirm_hits: int = 3,
        switch_hits: int = 5,
    ):
        self.class_names = tuple(str(name) for name in class_names)
        self.decay = min(max(float(decay), 0.0), 1.0)
        self.min_confidence = float(min_confidence)
        self.min_margin = float(min_margin)
        self.confirm_hits = max(1, int(confirm_hits))
        self.switch_hits = max(self.confirm_hits, int(switch_hits))
        self.track_states: Dict[int, IdentityTrackState] = {}
        self.slots = {name: IdentitySlot(name=name) for name in self.class_names}

    def _state(self, track_id: int) -> IdentityTrackState:
        if track_id not in self.track_states:
            self.track_states[track_id] = IdentityTrackState(
                scores={name: 0.0 for name in self.class_names}
            )
        return self.track_states[track_id]

    def begin_frame(self, track_ids: Iterable[int]) -> None:
        # pipeline 每帧传入已确认的车辆轨迹。先衰减旧分，再加本帧证据。
        # 同乘 0.85 不会改变已有分数的比例，但会让下一条新证据更有影响力。
        for track_id in track_ids:
            state = self._state(track_id)
            for name in state.scores:
                state.scores[name] *= self.decay

    def add_evidence(self, evidence: ArmorEvidence) -> None:
        # 颜色尚未确定时不投票，以免把红蓝双方的同号车混在一起。
        if evidence.label not in self.class_names or not evidence.color_committed:
            return
        state = self._state(evidence.track_id)
        state.scores[evidence.label] += min(max(float(evidence.confidence), 0.0), 1.0)

    def _assignment_cost(
        self,
        track: VehicleTrack,
        class_name: str,
        world_position: Optional[Point],
    ) -> float:
        state = self._state(track.track_id)
        # 负对数把高支持度变成低代价。下限防止 log(0)。
        # 已确认身份和槽位原有绑定分别减分，让两车交会时短暂的识别波动不容易引起换号。
        probability = max(state.probabilities().get(class_name, 0.0), 1e-6)
        cost = -math.log(probability)
        slot = self.slots[class_name]
        if state.confirmed_label == class_name:
            cost -= 0.8
        if slot.track_id == track.track_id:
            cost -= 0.6
        if world_position is not None and slot.world_filter.initialized:
            # 比较当前投影和槽位已有的位置。距离按厘米计算，达到 5 米时惩罚封顶为 0.5。
            distance = np.linalg.norm(
                np.asarray(world_position, dtype=np.float64)
                - np.asarray(slot.world_filter.position, dtype=np.float64)
            )
            cost += min(float(distance) / 500.0, 1.0) * 0.5
        return cost

    def assign(
        self,
        tracks: Sequence[VehicleTrack],
        world_positions: Mapping[int, Point],
    ) -> Dict[str, VehicleTrack]:
        # 车辆轨迹确认后才有资格分配身份。返回字典按比赛标签查车，例如 result["R3"]。
        eligible = [track for track in tracks if track.state == TrackState.CONFIRMED]
        if not eligible:
            return {}
        # 这里再次做一对一分配，列换成了比赛身份。两条轨迹都像 R3 时，只有一条能占用 R3。
        # 每条轨迹额外提供一个代价为 1.4 的空位，允许多辆车同时保持未知身份。
        costs = np.full(
            (len(eligible), len(self.class_names) + len(eligible)),
            1.4,
            dtype=np.float64,
        )
        for row, track in enumerate(eligible):
            for column, name in enumerate(self.class_names):
                costs[row, column] = self._assignment_cost(
                    track, name, world_positions.get(track.track_id)
                )
        rows, columns = linear_sum_assignment(costs)
        # 分到真实标签只代表本帧的提议。分到空位的车跳过后续身份计数，本帧也不输出。
        proposed: Dict[int, str] = {}
        for row, column in zip(rows.tolist(), columns.tolist()):
            if column < len(self.class_names):
                proposed[eligible[row].track_id] = self.class_names[column]

        result: Dict[str, VehicleTrack] = {}
        tracks_by_id = {track.track_id: track for track in eligible}
        for track_id, class_name in proposed.items():
            state = self._state(track_id)
            probabilities = state.probabilities()
            ordered = sorted(probabilities.values(), reverse=True)
            probability = probabilities.get(class_name, 0.0)
            # 还要检查提议标签自身的支持度及其领先幅度。默认 0.62 对 0.38 可通过，
            # 0.55 对 0.45 则两项都不满足。全局分配给这辆车的标签也可能不是它的第一名。
            runner_up = ordered[1] if len(ordered) > 1 else 0.0
            valid_evidence = (
                probability >= self.min_confidence
                and probability - runner_up >= self.min_margin
            )
            # 提议与原身份相同就清空换号候选。首次确认默认需 3 次，改判已有身份需 5 次。
            # 计数针对符合条件的提议：证据不足时暂停，另一个有效候选出现时从 1 重新计。
            if state.confirmed_label == class_name:
                state.candidate_label = None
                state.candidate_count = 0
            elif valid_evidence:
                if state.candidate_label == class_name:
                    state.candidate_count += 1
                else:
                    state.candidate_label = class_name
                    state.candidate_count = 1
                required = self.confirm_hits if state.confirmed_label is None else self.switch_hits
                if state.candidate_count >= required:
                    state.confirmed_label = class_name
                    state.candidate_label = None
                    state.candidate_count = 0
            # 只有提议与确认身份一致才输出。换号等待期间，这条轨迹不会以新标签提前上报。
            if state.confirmed_label == class_name:
                state.confidence = probability
                result[class_name] = tracks_by_id[track_id]
                # 例如轨迹 12 从 R3 改判为 R4。清掉仍绑定 12 的旧槽位，
                # 避免 pipeline 继续用 R3 的历史位置外推，导致地图上一辆车出现两次。
                for other_name, other_slot in self.slots.items():
                    if other_name != class_name and other_slot.track_id == track_id:
                        other_slot.clear()
                slot = self.slots[class_name]
                slot.track_id = track_id
                slot.confidence = probability
        return result

    def state_for_track(self, track_id: int) -> IdentityTrackState:
        return self._state(track_id)
