#!/usr/bin/env python3
"""End-to-end synthetic check: PnP pose -> first CAD hit -> map coordinates."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

import cv2
import numpy as np
import yaml

_TOOL_DIR = str(Path(__file__).resolve().parent)
if _TOOL_DIR not in sys.path:
    sys.path.insert(0, _TOOL_DIR)

from pnp_terrain_projector import (
    DEFAULT_CAD_DIR, DEFAULT_MODEL, DEFAULT_MODEL_MANIFEST, DEFAULT_TERRAIN_DIR,
    PnPTerrainProjector, gltf_m_to_cad_mm,
)
from cad_synthetic_projection import point_map_xy_from_cad
from simplify_2027_radar_mesh import ROOT, digest, read_glb


SESSION = ROOT / "tool/data/intrinsics/20261119T092303Z-c2e877ea"
POINTS = ROOT / "docs/2027-adaptation/map2027-selected-points-v1"
POSES = ROOT / "tool/cad_synthetic_camera_2027.yaml"
SAMPLED_REGIONS = (1, 2, 3, 4, 6)


def load_intrinsics():
    sys.path.insert(0, str(ROOT / "tool"))
    from intrinsic_core import Dataset, load_settings

    session = json.loads((SESSION / "session.json").read_text())
    settings = load_settings(SESSION / "settings.yaml")
    settings_hash = hashlib.sha256(settings.text.encode()).hexdigest()
    if settings_hash != session["config_sha256"]:
        raise ValueError("Saved chessboard settings do not match session hash")
    dataset = Dataset(settings)
    dataset.path = SESSION
    dataset.metadata = session["metadata"]
    dataset.views = []
    for view in session["views"]:
        image = SESSION / view["file"]
        if not image.is_file() or digest(image) != view["sha256"]:
            raise ValueError(f"Missing or modified intrinsic source image: {view['file']}")
        dataset.views.append({**view, "corners": np.asarray(view["corners"], np.float32).reshape(-1, 1, 2)})
    return session, dataset.solve()


def sample_candidate_triangles(leaves, roles, cad_to_field_cm, samples_per_region, seed):
    region_candidates = {region: [] for region in SAMPLED_REGIONS}
    for component_id, (_node_path, parts) in enumerate(leaves, start=1):
        component_regions = roles[component_id]
        for vertices_gltf, faces, _color in parts:
            vertices_cad = gltf_m_to_cad_mm(vertices_gltf)
            triangles = vertices_cad[np.asarray(faces, dtype=np.int64)]
            normals = np.cross(triangles[:, 1] - triangles[:, 0],
                               triangles[:, 2] - triangles[:, 0])
            lengths = np.linalg.norm(normals, axis=1)
            valid = lengths > 1e-9
            slopes = np.full(len(faces), np.inf)
            slopes[valid] = np.degrees(np.arccos(np.clip(
                np.abs(normals[valid, 2]) / lengths[valid], 0.0, 1.0)))
            keep = valid & (slopes < 35.0)
            if not keep.any():
                continue
            centers = triangles[keep].mean(axis=1)
            if component_regions == (1, 2):
                homogeneous = np.column_stack((centers[:, 0], centers[:, 1], np.ones(len(centers))))
                field = (cad_to_field_cm @ homogeneous.T).T
                field_y = field[:, 1] / field[:, 2]
                labels = np.where(field_y <= 750.0, 1, 2)
            elif len(component_regions) == 1:
                labels = np.full(len(centers), component_regions[0])
            else:
                continue
            for region in SAMPLED_REGIONS:
                selected = centers[labels == region]
                if len(selected):
                    region_candidates[region].append(selected)

    rng = np.random.default_rng(seed)
    samples = []
    for region, chunks in region_candidates.items():
        points = np.vstack(chunks) if chunks else np.empty((0, 3))
        if len(points) < samples_per_region:
            raise ValueError(f"候选地形区域 {region} 三角面样本不足：{len(points)}")
        indices = rng.choice(len(points), size=samples_per_region, replace=False)
        samples.extend({"region_id": region, "cad_xyz_mm": points[index]} for index in indices)
    return samples


def fit_synthetic_pose(side, K, D, image_size, pose_config, seed):
    points = json.loads((POINTS / f"points_{side}.json").read_text())
    object_points = np.asarray([item["cad_xyz_mm"] for item in points["point_details"]], dtype=np.float64)
    pose = pose_config["sides"][side]
    from cad_synthetic_projection import pose_to_cv
    true_R, true_rvec, true_t = pose_to_cv(pose["camera_position_cad_mm"],
                                           pose["target_cad_mm"], pose["view_up_cad"])
    image_points = cv2.projectPoints(object_points, true_rvec, true_t, K, D)[0].reshape(-1, 2)
    width, height = image_size
    in_frame = ((image_points[:, 0] >= 0) & (image_points[:, 0] < width)
                & (image_points[:, 1] >= 0) & (image_points[:, 1] < height))
    if not in_frame.all():
        raise ValueError(f"{side} 合成标定点超出画面")

    check_indices = {0, 3, 6, 9}
    fit_indices = np.asarray([i for i in range(len(object_points)) if i not in check_indices])
    observed = image_points.copy()
    outlier_index = fit_indices[2]
    observed[outlier_index] += np.array([80.0, -70.0])
    cv2.setRNGSeed(seed)
    success, rvec, tvec, inliers = cv2.solvePnPRansac(
        object_points[fit_indices], observed[fit_indices], K, D,
        iterationsCount=2000, reprojectionError=3.0, confidence=0.999,
        flags=cv2.SOLVEPNP_EPNP)
    if not success or inliers is None or len(inliers) < 6:
        raise RuntimeError(f"{side} 合成PnP解算失败")
    inlier_indices = fit_indices[inliers.reshape(-1)]
    rvec, tvec = cv2.solvePnPRefineLM(object_points[inlier_indices], observed[inlier_indices],
                                     K, D, rvec, tvec)
    rotation, _ = cv2.Rodrigues(rvec)
    delta = rotation @ true_R.T
    rotation_error_deg = float(np.degrees(np.arccos(np.clip((np.trace(delta) - 1) / 2, -1, 1))))
    estimated_center = -rotation.T @ tvec.reshape(3)
    true_center = -true_R.T @ true_t.reshape(3)
    return {"rotation": rotation, "translation": tvec.reshape(3),
            "true_rotation": true_R, "true_translation": true_t,
            "inliers": int(len(inliers)), "outlier_index": int(outlier_index),
            "camera_center_error_mm": float(np.linalg.norm(estimated_center - true_center)),
            "rotation_error_deg": rotation_error_deg}


def target_map_uv(projector, cad_xyz, side):
    field, uv = projector._field_and_map(cad_xyz, side)
    reference = point_map_xy_from_cad(
        np.asarray(cad_xyz, dtype=np.float64).reshape(1, 3), projector.cad_manifest, side)[0]
    if not np.allclose(uv, reference, rtol=0, atol=1e-9):
        raise AssertionError(f"{side} CAD-to-map output differs from the existing map converter")
    return field, uv


def run_side(projector, side, K, D, image_size, pose_config, samples, seed):
    pose = fit_synthetic_pose(side, K, D, image_size, pose_config, seed)
    target_xyz = np.asarray([item["cad_xyz_mm"] for item in samples], dtype=np.float64)
    pixels = cv2.projectPoints(target_xyz,
                               cv2.Rodrigues(pose["true_rotation"])[0],
                               pose["true_translation"], K, D)[0].reshape(-1, 2)
    results = projector.project_pixels(
        pixels, K, D, pose["rotation"], pose["translation"], side,
        image_size_px=image_size, candidate_only=True)
    rectified_pixels = cv2.undistortPoints(
        pixels.reshape(-1, 1, 2), K, D, P=K).reshape(-1, 2)
    rectified_results = projector.project_pixels(
        rectified_pixels, K, np.zeros_like(D), pose["rotation"], pose["translation"], side,
        image_size_px=image_size, candidate_only=True)
    counts = Counter()
    xyz_errors, map_errors = [], []
    domain_mismatch_count = 0
    domain_map_errors = []
    for target, pixel, result, rectified_pixel, rectified_result in zip(
            samples, pixels, results, rectified_pixels, rectified_results):
        raw_in = (0 <= pixel[0] < image_size[0] and 0 <= pixel[1] < image_size[1])
        rectified_in = (0 <= rectified_pixel[0] < image_size[0]
                        and 0 <= rectified_pixel[1] < image_size[1])
        if raw_in and rectified_in:
            if result["valid"] != rectified_result["valid"]:
                domain_mismatch_count += 1
            if result["valid"] and rectified_result["valid"]:
                domain_map_errors.append(float(np.linalg.norm(
                    np.asarray(result["map_uv_px"]) - np.asarray(rectified_result["map_uv_px"]))))
        if not (0 <= pixel[0] < image_size[0] and 0 <= pixel[1] < image_size[1]):
            counts["sample_out_of_frame"] += 1
            continue
        if not result["valid"]:
            counts[result["reason"] or "invalid"] += 1
            continue
        error_mm = float(np.linalg.norm(np.asarray(result["cad_xyz_mm"]) - target["cad_xyz_mm"]))
        _field, expected_uv = target_map_uv(projector, target["cad_xyz_mm"], side)
        map_error_px = float(np.linalg.norm(np.asarray(result["map_uv_px"]) - expected_uv))
        if error_mm <= 2.0:
            counts["visible_target_first_hits"] += 1
            xyz_errors.append(error_mm)
            map_errors.append(map_error_px)
        else:
            counts["different_first_candidate_hit"] += 1
    if not xyz_errors:
        raise RuntimeError(f"{side} 虚拟视角中没有命中可见的候选面样本")
    if domain_mismatch_count or (domain_map_errors and max(domain_map_errors) > 0.01):
        raise RuntimeError(f"{side} 原始畸变/去畸变像素域结果不一致")
    return {"side": side, "sample_count": len(samples), "pnp_fit_points": 8,
            "pnp_ransac_inliers": pose["inliers"], "injected_outlier_index": pose["outlier_index"],
            "pnp_camera_center_error_mm": pose["camera_center_error_mm"],
            "pnp_rotation_error_deg": pose["rotation_error_deg"],
            "counts": dict(counts),
            "visible_hit_cad_xyz_error_mm": {
                "median": float(np.median(xyz_errors)), "p95": float(np.percentile(xyz_errors, 95)),
                "maximum": float(np.max(xyz_errors))},
            "visible_hit_map_error_px": {
                "median": float(np.median(map_errors)), "p95": float(np.percentile(map_errors, 95)),
                "maximum": float(np.max(map_errors))},
            "raw_vs_rectified_domain": {
                "compared_valid_points": len(domain_map_errors),
                "validity_mismatches": domain_mismatch_count,
                "map_error_px_max": float(np.max(domain_map_errors)) if domain_map_errors else None}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples-per-region", type=int, default=40)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--output", type=Path,
                        default=ROOT / "tool/data/map2027/pnp-terrain-projection.json")
    args = parser.parse_args()
    if args.samples_per_region < 1 or args.output.exists():
        raise ValueError("需要正的 --samples-per-region，并指定一个尚不存在的输出文件")

    session, intrinsic_result = load_intrinsics()
    K, D = intrinsic_result["matrix"], intrinsic_result["distortion"]
    pose_config = yaml.safe_load(POSES.read_text())
    role_rows = json.loads((DEFAULT_TERRAIN_DIR / "component_roles.json").read_text())
    roles = {int(item["component_id"]): tuple(item["region_ids"]) for item in role_rows}
    cad_manifest = json.loads((DEFAULT_CAD_DIR / "manifest.json").read_text())
    leaves = read_glb(DEFAULT_MODEL)
    samples = sample_candidate_triangles(
        leaves, roles, np.asarray(cad_manifest["cad_to_field_cm"], dtype=np.float64),
        args.samples_per_region, args.seed)
    del leaves
    projector = PnPTerrainProjector(DEFAULT_MODEL, DEFAULT_MODEL_MANIFEST,
                                    DEFAULT_CAD_DIR, DEFAULT_TERRAIN_DIR)
    sides = [run_side(projector, side, K, D, session["metadata"]["image_size"],
                      pose_config, samples, args.seed + offset)
             for offset, side in enumerate(("B", "R"))]
    report = {
        "schema": "ysu.radar.synthetic_pnp_terrain_projection.v1",
        "synthetic_only": True,
        "model_sha256": digest(DEFAULT_MODEL),
        "model_profile": "full 2027 field GLB; all 81 source components retained for first-hit occlusion",
        "cad_manifest_sha256": projector._cad_manifest_sha256,
        "terrain_manifest_sha256": digest(DEFAULT_TERRAIN_DIR / "manifest.json"),
        "intrinsic_session_sha256": digest(SESSION / "session.json"),
        "intrinsic_settings_sha256": hashlib.sha256(
            (SESSION / "settings.yaml").read_bytes()).hexdigest(),
        "intrinsic_rms_px": intrinsic_result["rms_px"],
        "software": {"opencv": cv2.__version__, "open3d": __import__("open3d").__version__},
        "surface_sampling": {"regions": list(SAMPLED_REGIONS),
                              "samples_per_region": args.samples_per_region,
                              "slope_limit_deg": 35.0,
                              "interpretation": "CAD geometry review candidates, not certified traversable areas"},
        "test_setup": {"camera_pose": pose_config["profile"], "pixel_domain": "raw distorted synthetic pixels",
                       "calibration": "8 synthetic fit points, 4 held-out; one injected gross mismatch; no click noise",
                       "terrain_pixels": "sampled from exact retained GLB triangle centroids",
                       "candidate_only": True, "cad_to_map_cross_check": "matches point_map_xy_from_cad",
                       "seed": args.seed},
        "sides": sides,
        "limitations": ["No 2027 field photo or measured camera pose was used",
                        "PnP anchors and target pixels are rendered from the same CAD model and K/D",
                        "Terrain region labels and 35-degree slope gate are review heuristics, not traversability certification",
                        "Map coordinates inherit the CAD-to-field reference transform and are not physically surveyed"],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "sides": sides}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
