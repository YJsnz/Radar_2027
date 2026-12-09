#!/usr/bin/env python3
"""Project camera pixels through a PnP pose onto the first visible CAD surface."""

from pathlib import Path
import sys

import cv2
import numpy as np
import open3d as o3d

_TOOL_DIR = str(Path(__file__).resolve().parent)
if _TOOL_DIR not in sys.path:
    sys.path.insert(0, _TOOL_DIR)

from simplify_2027_radar_mesh import ROOT, digest, read_glb


DEFAULT_MODEL = ROOT / "tool/data/map2027/field.glb"
DEFAULT_MODEL_MANIFEST = ROOT / "docs/2027-adaptation/radar-lite-v1/manifest.json"
DEFAULT_CAD_DIR = ROOT / "vision/images-2027/cad-v1.0.0"
DEFAULT_TERRAIN_DIR = ROOT / "vision/images-2027/terrain-v1.0.0"
DEFAULT_REGIONS = frozenset(range(1, 9))
DEFAULT_MAX_CANDIDATE_SLOPE_DEG = 35.0
_CAD_TO_GLTF_AXIS = np.array([[1.0, 0.0, 0.0],
                              [0.0, 0.0, 1.0],
                              [0.0, -1.0, 0.0]])


def cad_mm_to_gltf_m(points):
    """Convert row-wise CAD XYZ millimetres to glTF metres (X, Z, -Y)."""
    points = np.asarray(points, dtype=np.float64)
    return (points @ _CAD_TO_GLTF_AXIS.T) / 1000.0


def gltf_m_to_cad_mm(points):
    """Convert row-wise glTF metres (X, Z, -Y) to CAD XYZ millimetres."""
    points = np.asarray(points, dtype=np.float64)
    return (points * 1000.0) @ _CAD_TO_GLTF_AXIS


def component_id_from_path(node_path):
    name = node_path[-1]
    prefix = name.split("_", 1)[0]
    try:
        return int(prefix)
    except ValueError as error:
        raise ValueError(f"GLB 节点名没有稳定的 CAD 部件编号：{name}") from error


class PnPTerrainProjector:
    """Raycast pixels through OpenCV PnP R/t and convert hits to side-map pixels.

    K and D must describe the pixel domain supplied to project_pixels. For raw
    distorted pixels use the original K/D. For an already remapped image use
    its output K and zero distortion. R/t follow OpenCV's
    X_camera = R * X_CAD + t convention; translations use CAD millimetres.
    """

    def __init__(self, model_path, model_manifest_path, cad_dir, terrain_dir):
        self.model_path = Path(model_path)
        self.model_manifest_path = Path(model_manifest_path)
        self.cad_dir = Path(cad_dir)
        self.terrain_dir = Path(terrain_dir)
        self.model_manifest = self._read_json(self.model_manifest_path)
        self.cad_manifest = self._read_json(self.cad_dir / "manifest.json")
        self.terrain_manifest = self._read_json(self.terrain_dir / "manifest.json")
        self.component_roles = self._load_and_validate_assets()
        self.cad_to_field_cm = np.asarray(self.cad_manifest["cad_to_field_cm"], dtype=np.float64)
        self.field_size_cm = tuple(float(v) for v in self.cad_manifest["field_size_cm"])
        self.scene = o3d.t.geometry.RaycastingScene(nthreads=1)
        self.geometry_component_ids = {}
        self.geometry_slopes_deg = {}
        self._load_scene()

    @staticmethod
    def _read_json(path):
        import json
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def _load_and_validate_assets(self):
        expected_model_hash = self.model_manifest.get("source_glb_sha256")
        if expected_model_hash is None:
            model_record = self.model_manifest.get("files", {}).get(self.model_path.name)
            expected_model_hash = model_record.get("sha256") if model_record else None
        if not expected_model_hash or digest(self.model_path) != expected_model_hash:
            raise ValueError("场地模型哈希与模型清单不符")
        if self.terrain_manifest.get("schema") != "ysu.radar.terrain_candidates.v1":
            raise ValueError("地形候选资产版本不受支持")
        if self.terrain_manifest.get("profile") != "rmuc2027-v1.0.0-terrain1":
            raise ValueError("地形候选资产 profile 与已审阅版本不符")
        cad_manifest_path = self.cad_dir / "manifest.json"
        if self.terrain_manifest.get("cad_manifest_sha256") != digest(cad_manifest_path):
            raise ValueError("地形候选标签与 CAD 坐标清单不匹配")
        if self.terrain_manifest.get("source_step_sha256") != self.cad_manifest.get("source_sha256"):
            raise ValueError("地形候选与 CAD 清单引用的 STEP 源不一致")
        self._cad_manifest_sha256 = digest(cad_manifest_path)
        roles_path = self.terrain_dir / "component_roles.json"
        roles_record = self.terrain_manifest.get("files", {}).get(roles_path.name)
        if not roles_record or digest(roles_path) != roles_record.get("sha256"):
            raise ValueError("地形部件角色文件哈希校验失败")
        roles = self._read_json(roles_path)
        role_map = {int(item["component_id"]): tuple(int(v) for v in item["region_ids"])
                    for item in roles}
        if len(role_map) != len(roles):
            raise ValueError("地形部件角色包含重复编号")
        leaves = read_glb(self.model_path)
        if "source_glb_sha256" in self.model_manifest:
            if self.model_manifest.get("cad_manifest_sha256") != self._cad_manifest_sha256:
                raise ValueError("完整场地网格与 CAD 清单版本不匹配")
            if (self.model_manifest.get("source_step_sha256") != self.cad_manifest.get("source_sha256") or
                    self.terrain_manifest.get("source_glb_sha256") != expected_model_hash):
                raise ValueError("完整场地网格、地形标签与 STEP 源版本不匹配")
            components_path = self.cad_dir / "components.json"
            component_record = self.cad_manifest.get("files", {}).get("components.json")
            if not component_record or digest(components_path) != component_record.get("sha256"):
                raise ValueError("CAD 部件路径清单哈希校验失败")
            components = self._read_json(components_path)
            expected_paths = [tuple(item["path"]) for item in components]
            actual_paths = [tuple(path) for path, _ in leaves]
            if actual_paths != expected_paths:
                raise ValueError("完整 GLB 部件路径与 CAD 来源清单顺序不一致")
            self.component_id_by_path = {path: index + 1 for index, path in enumerate(actual_paths)}
        else:
            self.component_id_by_path = {
                tuple(path): component_id_from_path(path) for path, _ in leaves}
        model_component_ids = set(self.component_id_by_path.values())
        missing_roles = model_component_ids - role_map.keys()
        if missing_roles:
            raise ValueError(f"减负模型存在未绑定地形标签的部件：{sorted(missing_roles)}")
        self._leaves = leaves
        self._role_map = role_map
        return role_map

    def _load_scene(self):
        vertices_gltf, faces_all, component_ids_all, slopes_all = [], [], [], []
        vertex_offset = 0
        for node_path, parts in self._leaves:
            component_id = self.component_id_by_path[tuple(node_path)]
            for xyz_gltf, faces, _color in parts:
                xyz_gltf = np.asarray(xyz_gltf, dtype=np.float64)
                faces = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
                xyz_cad = gltf_m_to_cad_mm(xyz_gltf)
                triangles = xyz_cad[faces]
                normals = np.cross(triangles[:, 1] - triangles[:, 0],
                                   triangles[:, 2] - triangles[:, 0])
                lengths = np.linalg.norm(normals, axis=1)
                slopes = np.full(len(faces), np.nan, dtype=np.float32)
                valid = lengths > 1e-9
                slopes[valid] = np.degrees(np.arccos(np.clip(
                    np.abs(normals[valid, 2]) / lengths[valid], 0.0, 1.0))).astype(np.float32)
                vertices_gltf.append(xyz_gltf.astype(np.float32))
                faces_all.append(faces + vertex_offset)
                component_ids_all.append(np.full(len(faces), component_id, dtype=np.uint16))
                slopes_all.append(slopes)
                vertex_offset += len(xyz_gltf)
        if not faces_all:
            raise ValueError("场地模型没有可查询的三角面")
        geometry_id = int(self.scene.add_triangles(
            o3d.core.Tensor(np.vstack(vertices_gltf), dtype=o3d.core.Dtype.Float32),
            o3d.core.Tensor(np.vstack(faces_all).astype(np.uint32), dtype=o3d.core.Dtype.UInt32)))
        self.geometry_component_ids[geometry_id] = np.concatenate(component_ids_all)
        self.geometry_slopes_deg[geometry_id] = np.concatenate(slopes_all)
        del vertices_gltf, faces_all, component_ids_all, slopes_all
        del self._leaves

    @staticmethod
    def _validate_camera(K, D, R, t):
        K = np.asarray(K, dtype=np.float64)
        D = np.asarray(D, dtype=np.float64).reshape(-1)
        R = np.asarray(R, dtype=np.float64)
        t = np.asarray(t, dtype=np.float64).reshape(-1)
        if K.shape != (3, 3) or not np.isfinite(K).all() or abs(np.linalg.det(K)) < 1e-12:
            raise ValueError("K 必须是有限且可逆的 3x3 矩阵")
        if not len(D) or not np.isfinite(D).all():
            raise ValueError("D 必须包含有限畸变系数；无畸变图像请传入零系数")
        if R.shape != (3, 3) or not np.isfinite(R).all():
            raise ValueError("R 必须是有限的 3x3 旋转矩阵")
        if not np.allclose(R.T @ R, np.eye(3), atol=1e-4) or np.linalg.det(R) < 0.999:
            raise ValueError("R 不是有效的右手旋转矩阵")
        if t.shape != (3,) or not np.isfinite(t).all():
            raise ValueError("t 必须是有限的 CAD 毫米三维向量")
        return K, D, R, t

    def _field_and_map(self, cad_xyz_mm, side):
        homogeneous = self.cad_to_field_cm @ np.array(
            [cad_xyz_mm[0], cad_xyz_mm[1], 1.0], dtype=np.float64)
        if not np.isfinite(homogeneous).all() or abs(homogeneous[2]) < 1e-12:
            return None, None
        field_x, field_y = homogeneous[:2] / homogeneous[2]
        if side == "B":
            map_u, map_v = field_y, field_x
        else:
            map_u, map_v = self.field_size_cm[1] - field_y, self.field_size_cm[0] - field_x
        return np.array([field_x, field_y]), np.array([map_u, map_v])

    def _region_for(self, component_id, field_xy_cm):
        regions = self.component_roles[component_id]
        if regions == (1, 2):
            return 1 if field_xy_cm[1] <= 750.0 else 2
        return regions[0] if len(regions) == 1 else None

    def project_pixels(self, pixels, K, D, R, t, side, *, image_size_px=None,
                       max_range_m=100.0, candidate_only=False,
                       candidate_region_ids=DEFAULT_REGIONS,
                       max_candidate_slope_deg=DEFAULT_MAX_CANDIDATE_SLOPE_DEG):
        """Return first-hit CAD XYZ, field centimetres, and side-oriented map pixels.

        Candidate filtering is applied only after the first mesh hit. A rejected
        wall/structure therefore blocks the ray; it is never skipped to reach a
        surface behind it. Candidate labels are review aids, not traversability
        certification.
        """
        K, D, R, t = self._validate_camera(K, D, R, t)
        if side not in ("B", "R"):
            raise ValueError("side must be 'B' or 'R'")
        if not np.isfinite(max_range_m) or max_range_m <= 0:
            raise ValueError("max_range_m must be positive and finite")
        candidate_region_ids = frozenset(int(v) for v in candidate_region_ids)
        pixels = np.asarray(pixels, dtype=np.float64)
        if pixels.ndim != 2 or pixels.shape[1] != 2:
            raise ValueError("pixels must have shape (N, 2)")

        results = [{"valid": False, "reason": "non_finite_pixel", "cad_xyz_mm": None,
                    "field_xy_cm": None, "map_uv_px": None} for _ in range(len(pixels))]
        eligible = np.isfinite(pixels).all(axis=1)
        if image_size_px is not None:
            width, height = (int(image_size_px[0]), int(image_size_px[1]))
            inside = ((pixels[:, 0] >= 0) & (pixels[:, 0] < width) &
                      (pixels[:, 1] >= 0) & (pixels[:, 1] < height))
            for index in np.flatnonzero(eligible & ~inside):
                results[index]["reason"] = "pixel_out_of_bounds"
            eligible &= inside
        if not eligible.any():
            return results

        selected_pixels = pixels[eligible].reshape(-1, 1, 2)
        normalized = cv2.undistortPoints(selected_pixels, K, D).reshape(-1, 2)
        dirs_camera = np.column_stack((normalized, np.ones(len(normalized))))
        dirs_cad = dirs_camera @ R
        norms = np.linalg.norm(dirs_cad, axis=1)
        dirs_cad /= norms[:, None]
        origin_cad = -R.T @ t
        origin_gltf = cad_mm_to_gltf_m(origin_cad[None, :])[0]
        dirs_gltf = dirs_cad @ _CAD_TO_GLTF_AXIS.T
        dirs_gltf /= np.linalg.norm(dirs_gltf, axis=1)[:, None]
        rays = np.column_stack((np.repeat(origin_gltf[None, :], len(dirs_gltf), axis=0),
                                dirs_gltf)).astype(np.float32)
        hits = self.scene.cast_rays(o3d.core.Tensor(rays), nthreads=1)
        t_hits = hits["t_hit"].numpy()
        geometry_ids = hits["geometry_ids"].numpy()
        primitive_ids = hits["primitive_ids"].numpy()
        eligible_indices = np.flatnonzero(eligible)
        for query_index, result_index in enumerate(eligible_indices):
            distance_m = float(t_hits[query_index])
            geometry_id = int(geometry_ids[query_index])
            primitive_id = int(primitive_ids[query_index])
            if not np.isfinite(distance_m) or distance_m < 0 or distance_m > max_range_m:
                results[result_index]["reason"] = "no_mesh_intersection"
                continue
            if geometry_id not in self.geometry_component_ids:
                results[result_index]["reason"] = "unknown_mesh_hit"
                continue
            component_ids = self.geometry_component_ids[geometry_id]
            slopes = self.geometry_slopes_deg[geometry_id]
            if primitive_id < 0 or primitive_id >= len(slopes) or primitive_id >= len(component_ids):
                results[result_index]["reason"] = "invalid_mesh_primitive"
                continue
            component_id = int(component_ids[primitive_id])
            slope_deg = float(slopes[primitive_id])
            hit_gltf = origin_gltf + distance_m * dirs_gltf[query_index]
            hit_cad = gltf_m_to_cad_mm(hit_gltf[None, :])[0]
            field_xy, map_uv = self._field_and_map(hit_cad, side)
            if field_xy is None:
                results[result_index]["reason"] = "invalid_map_transform"
                continue
            region_id = self._region_for(component_id, field_xy)
            terrain_candidate = (region_id in candidate_region_ids and np.isfinite(slope_deg)
                                 and slope_deg < max_candidate_slope_deg)
            map_width, map_height = self.field_size_cm[1], self.field_size_cm[0]
            in_map = (0 <= map_uv[0] < map_width and 0 <= map_uv[1] < map_height)
            result = {"valid": bool(in_map and (terrain_candidate or not candidate_only)),
                      "reason": None, "cad_xyz_mm": hit_cad.tolist(),
                      "field_xy_cm": field_xy.tolist(), "map_uv_px": map_uv.tolist(),
                      "distance_mm": distance_m * 1000.0, "component_id": component_id,
                      "region_id": region_id, "slope_deg": slope_deg,
                      "terrain_candidate": bool(terrain_candidate)}
            if not in_map:
                result["reason"] = "map_out_of_bounds"
                result["map_uv_px"] = None
            elif candidate_only and not terrain_candidate:
                result["reason"] = "first_hit_not_in_candidate_set"
                result["map_uv_px"] = None
            results[result_index] = result
        return results


def build_default_projector():
    return PnPTerrainProjector(DEFAULT_MODEL, DEFAULT_MODEL_MANIFEST,
                               DEFAULT_CAD_DIR, DEFAULT_TERRAIN_DIR)
