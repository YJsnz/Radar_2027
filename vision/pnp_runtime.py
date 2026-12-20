"""Load a version-bound PnP pose and project image pixels to the 2027 field mesh."""

import json
import sys
from pathlib import Path

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class PnPRuntimeError(ValueError):
    """The saved pose cannot safely be used by the current image/map runtime."""


class PnPTerrainRuntime:
    def __init__(self, pose_path, side, image_size_px, *, allow_test_only=False,
                 expected_pairs_path=None, expected_intrinsics_session=None,
                 pixel_domain="raw_distorted"):
        self.pose_path = Path(pose_path).expanduser().resolve()
        self.side = side
        try:
            self.pose = json.loads(self.pose_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise PnPRuntimeError(f"无法读取 PnP 位姿文件 {self.pose_path}: {error}") from error
        if self.pose.get("schema") != "ysu.radar.pnp_pose.v1" or self.pose.get("season") != 2027:
            raise PnPRuntimeError("PnP 位姿不是受支持的 2027 格式")
        if self.pose.get("side") != side:
            raise PnPRuntimeError(f"PnP 位姿阵营 {self.pose.get('side')} 与当前阵营 {side} 不一致")
        if self.pose.get("test_only") and not allow_test_only:
            reasons = ", ".join(self.pose.get("test_only_reasons", [])) or "未审核位姿"
            raise PnPRuntimeError(f"拒绝在比赛相机模式加载测试位姿：{reasons}")
        assets = self.pose.get("assets", {})
        from tool.radar_mesh.simplify_2027_radar_mesh import digest

        for path_value, expected_hash, label in (
            (expected_pairs_path, assets.get("pairs_sha256"), "地标配对 JSON"),
            (expected_intrinsics_session, assets.get("intrinsics_session_sha256"), "内参 session.json"),
        ):
            if path_value is None:
                continue
            path = Path(path_value).expanduser()
            if not path.is_absolute():
                path = (PROJECT_ROOT / path).resolve()
            if path.is_dir():
                path = path / "session.json"
            if not path.is_file() or digest(path) != expected_hash:
                raise PnPRuntimeError(f"PnP 位姿的{label}与当前配置不符或缺失")
        if list(self.pose.get("image_size_px", [])) != list(image_size_px):
            raise PnPRuntimeError(
                f"PnP 图像域为 {self.pose.get('image_size_px')}，当前帧为 {list(image_size_px)}；"
                "图像尺寸变化后必须重新配对和求解"
            )
        if self.pose.get("pixel_domain") != pixel_domain:
            raise PnPRuntimeError(
                f"PnP 位姿像素域为 {self.pose.get('pixel_domain')}，"
                f"当前图像域为 {pixel_domain}；原图K/D与remap后K/零D不能混用"
            )
        if not self.pose.get("solve", {}).get("all_landmarks_in_front_of_camera", False):
            raise PnPRuntimeError("PnP 位姿的拟合地标未全部位于相机前方")
        self.K = np.asarray(self.pose.get("K"), dtype=np.float64)
        self.D = np.asarray(self.pose.get("D"), dtype=np.float64).reshape(-1)
        self.R = np.asarray(self.pose.get("R"), dtype=np.float64)
        self.t = np.asarray(self.pose.get("t_mm"), dtype=np.float64).reshape(-1)
        if (self.K.shape != (3, 3) or self.D.size < 4 or self.R.shape != (3, 3)
                or self.t.shape != (3,) or not all(np.isfinite(value).all()
                                                   for value in (self.K, self.D, self.R, self.t))):
            raise PnPRuntimeError("PnP 位姿中的 K/D/R/t 尺寸或数值无效")

        from tool.pnp_terrain_projection.pnp_terrain_projector import (
            DEFAULT_CAD_DIR,
            DEFAULT_MODEL,
            DEFAULT_MODEL_MANIFEST,
            DEFAULT_TERRAIN_DIR,
            PnPTerrainProjector,
        )
        from tool.radar_mesh.simplify_2027_radar_mesh import digest

        asset_hashes = self.pose.get("assets", {})
        if asset_hashes.get("model_sha256") != digest(DEFAULT_MODEL):
            raise PnPRuntimeError("PnP 位姿使用的完整场地模型与当前模型哈希不一致")
        if asset_hashes.get("cad_manifest_sha256") != digest(DEFAULT_CAD_DIR / "manifest.json"):
            raise PnPRuntimeError("PnP 位姿使用的 CAD 坐标清单与当前清单哈希不一致")

        self.projector = PnPTerrainProjector(
            DEFAULT_MODEL, DEFAULT_MODEL_MANIFEST, DEFAULT_CAD_DIR, DEFAULT_TERRAIN_DIR
        )

    def project(self, point_x, point_y):
        result = self.projector.project_pixels(
            np.asarray([[point_x, point_y]], dtype=np.float64),
            self.K,
            self.D,
            self.R,
            self.t,
            self.side,
            image_size_px=tuple(self.pose["image_size_px"]),
            candidate_only=False,
        )[0]
        if not result.get("valid"):
            return None
        map_uv = result.get("map_uv_px")
        if map_uv is None or len(map_uv) != 2 or not np.isfinite(map_uv).all():
            return None
        return float(map_uv[0]), float(map_uv[1])
