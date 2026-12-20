#!/usr/bin/env python3
"""Solve a testable OpenCV PnP pose from a saved 2027 landmark pairing JSON."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

from tool import ROOT
from tool.intrinsic_calibration.intrinsic_core import Dataset, load_settings
from tool.radar_mesh.simplify_2027_radar_mesh import digest


DEFAULT_PAIRS = ROOT / "tool/data/map2027/step-landmarks-v1.json"
DEFAULT_INTRINSICS_SESSION = ROOT / "tool/data/intrinsics/20261119T092303Z-c2e877ea"
DEFAULT_OUTPUT = ROOT / "tool/data/map2027/pnp-pose-{side}.json"
DEFAULT_CAD_MANIFEST = ROOT / "vision/images-2027/cad-v1.0.0/manifest.json"
DEFAULT_MODEL = ROOT / "tool/data/map2027/field.glb"
DEFAULT_MAP_PROFILE = ROOT / "radio/apps/match_rx/web/assets/map2027/profile.json"


def _sha256(path):
    return digest(Path(path))


def _load_intrinsics(session_dir):
    session_dir = Path(session_dir).resolve()
    session = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    settings = load_settings(session_dir / "settings.yaml")
    settings_hash = hashlib.sha256(settings.text.encode("utf-8")).hexdigest()
    if settings_hash != session.get("config_sha256"):
        raise ValueError("内参采集设置哈希与 session.json 不一致")
    dataset = Dataset(settings)
    dataset.path = session_dir
    dataset.metadata = session["metadata"]
    dataset.views = []
    for view in session.get("views", []):
        image_path = session_dir / view["file"]
        if not image_path.is_file() or _sha256(image_path) != view.get("sha256"):
            raise ValueError(f"内参采集图片缺失或哈希不一致：{view.get('file')}")
        dataset.views.append({
            **view,
            "corners": np.asarray(view["corners"], dtype=np.float32).reshape(-1, 1, 2),
        })
    result = dataset.solve()
    image_size = session.get("metadata", {}).get("image_size")
    if (not isinstance(image_size, list) or len(image_size) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
                   for value in image_size)):
        raise ValueError("内参 session 缺少有效 image_size")
    return result, [int(value) for value in image_size]


def _load_pairs(path):
    path = Path(path).resolve()
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != "ysu.radar.step_landmark_pairs.v1" or document.get("season") != 2027:
        raise ValueError("地标配对文件不是受支持的 2027 JSON")
    image_info = document.get("image")
    if not isinstance(image_info, dict) or not image_info.get("path"):
        raise ValueError("配对文件没有关联场地图像")
    image_path = Path(image_info["path"]).expanduser()
    if not image_path.is_absolute():
        image_path = (ROOT / image_path).resolve()
    if not image_path.is_file() or _sha256(image_path) != image_info.get("sha256"):
        raise ValueError("场地图像缺失，或 SHA-256 与配对 JSON 不一致")
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取场地图像：{image_path}")
    actual_size = [int(image.shape[1]), int(image.shape[0])]
    if image_info.get("size_px") != actual_size:
        raise ValueError("配对 JSON 图像尺寸与实际文件尺寸不一致")
    points = document.get("points")
    if not isinstance(points, list):
        raise ValueError("配对 JSON 的 points 必须是数组")
    paired = []
    for point in points:
        xyz = np.asarray(point.get("cad_xyz_mm"), dtype=np.float64)
        xy = np.asarray(point.get("image_xy_px"), dtype=np.float64)
        if (xyz.shape != (3,) or xy.shape != (2,) or not np.isfinite(xyz).all()
                or not np.isfinite(xy).all()):
            continue
        if not (0 <= xy[0] < actual_size[0] and 0 <= xy[1] < actual_size[1]):
            raise ValueError(f"{point.get('id')} 图像像素越界")
        if point.get("role") not in ("fit", "check"):
            raise ValueError(f"{point.get('id')} 缺少 fit/check 用途标记")
        paired.append({**point, "cad_xyz_mm": xyz.tolist(), "image_xy_px": xy.tolist()})
    fit = [point for point in paired if point["role"] == "fit"]
    check = [point for point in paired if point["role"] == "check"]
    if len(fit) < 6:
        raise ValueError(f"PnP 至少需要 6 个拟合点；当前只有 {len(fit)} 个")
    return path, document, image_path, image, paired, fit, check


def _scaled_intrinsics(matrix, source_size, image_size, allow_resize):
    matrix = np.asarray(matrix, dtype=np.float64).copy()
    if source_size == image_size:
        return matrix, [1.0, 1.0]
    if not allow_resize:
        raise ValueError(
            f"K/D 图像尺寸为 {source_size[0]}×{source_size[1]}，配对图像为 "
            f"{image_size[0]}×{image_size[1]}；仅显式测试模式可缩放 K"
        )
    scale_x = image_size[0] / source_size[0]
    scale_y = image_size[1] / source_size[1]
    matrix[0, :] *= scale_x
    matrix[1, :] *= scale_y
    return matrix, [float(scale_x), float(scale_y)]


def _solve_pose(fit, check, K, D, ransac_threshold_px, allow_test_fallback):
    object_points = np.asarray([point["cad_xyz_mm"] for point in fit], dtype=np.float64)
    image_points = np.asarray([point["image_xy_px"] for point in fit], dtype=np.float64)
    success, rvec, tvec, inliers = cv2.solvePnPRansac(
        object_points,
        image_points,
        K,
        D,
        iterationsCount=3000,
        reprojectionError=float(ransac_threshold_px),
        confidence=0.999,
        flags=cv2.SOLVEPNP_EPNP,
    )
    fit_method = "ransac_epnp_lm"
    inlier_indices = inliers.reshape(-1) if success and inliers is not None else np.array([], dtype=int)
    ransac_inlier_indices = inlier_indices.copy()
    if not success or len(inlier_indices) < 6:
        if not allow_test_fallback:
            raise ValueError(
                f"RANSAC 仅找到 {len(inlier_indices)} 个内点（至少需要 6 个）；"
                "检查点位、图像和内参，不要放宽正式求解门槛"
            )
        success, rvec, tvec = cv2.solvePnP(
            object_points, image_points, K, D, flags=cv2.SOLVEPNP_EPNP
        )
        if not success:
            raise ValueError("测试回退的全拟合点 EPNP 求解失败")
        inlier_indices = np.arange(len(fit), dtype=int)
        fit_method = "test_only_all_fit_epnp_lm"
    rvec, tvec = cv2.solvePnPRefineLM(
        object_points[inlier_indices], image_points[inlier_indices], K, D, rvec, tvec
    )
    rotation, _ = cv2.Rodrigues(rvec)
    camera_center = -rotation.T @ tvec.reshape(3)
    projected_fit = cv2.projectPoints(object_points, rvec, tvec, K, D)[0].reshape(-1, 2)
    fit_residuals = np.linalg.norm(projected_fit - image_points, axis=1)
    if check:
        check_object = np.asarray([point["cad_xyz_mm"] for point in check], dtype=np.float64)
        check_image = np.asarray([point["image_xy_px"] for point in check], dtype=np.float64)
        projected_check = cv2.projectPoints(check_object, rvec, tvec, K, D)[0].reshape(-1, 2)
        check_residuals = np.linalg.norm(projected_check - check_image, axis=1)
    else:
        projected_check = np.empty((0, 2), dtype=np.float64)
        check_residuals = np.empty(0, dtype=np.float64)
    camera_depths = object_points @ rotation[2, :] + tvec.reshape(3)[2]
    return {
        "rotation": rotation,
        "rvec": rvec.reshape(3),
        "translation_mm": tvec.reshape(3),
        "camera_center_mm": camera_center,
        "fit_method": fit_method,
        "inlier_indices": inlier_indices,
        "ransac_inlier_indices": ransac_inlier_indices,
        "fit_projected_px": projected_fit,
        "fit_residuals_px": fit_residuals,
        "check_projected_px": projected_check,
        "check_residuals_px": check_residuals,
        "all_landmarks_in_front": bool(np.all(camera_depths > 0)),
    }


def _summary(values, unit="px"):
    if len(values) == 0:
        return None
    values = np.asarray(values, dtype=np.float64)
    return {
        "count": int(len(values)),
        f"rms_{unit}": float(np.sqrt(np.mean(values ** 2))),
        f"median_{unit}": float(np.median(values)),
        f"p95_{unit}": float(np.percentile(values, 95)),
        f"max_{unit}": float(np.max(values)),
    }


def _write_overlay(image, fit, check, fit_projected, check_projected, fit_errors, check_errors, output):
    overlay = image.copy()
    for group, projected, errors, color in (
        (fit, fit_projected, fit_errors, (30, 165, 255)),
        (check, check_projected, check_errors, (255, 180, 30)),
    ):
        for point, estimate, error in zip(group, projected, errors):
            observed = tuple(np.round(point["image_xy_px"]).astype(int))
            projected_xy = tuple(np.round(estimate).astype(int))
            cv2.drawMarker(overlay, observed, color, cv2.MARKER_CROSS, 22, 2)
            cv2.circle(overlay, projected_xy, 8, (255, 255, 0), 2)
            cv2.line(overlay, observed, projected_xy, (255, 255, 0), 1)
            cv2.putText(overlay, f"{point['id']} {error:.1f}px", (observed[0] + 8, observed[1] - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)
    cv2.putText(overlay, "Orange=fit, Blue=check; cyan circle=PnP reprojection",
                (18, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2, cv2.LINE_AA)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), overlay):
        raise OSError(f"无法写入 PnP 重投影图：{output}")


def _write_terrain_overlay(side, paired, hits, projector, output):
    profile = json.loads(DEFAULT_MAP_PROFILE.read_text(encoding="utf-8"))
    image_record = profile["sides"][side]["image"]
    image_path = DEFAULT_MAP_PROFILE.parent / image_record["file"]
    if _sha256(image_path) != image_record["sha256"]:
        raise ValueError("用于展示求交结果的阵营地图哈希校验失败")
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取阵营地图：{image_path}")
    height, width = image.shape[:2]
    for index, (point, hit) in enumerate(zip(paired, hits)):
        color = (0, 180, 255) if point["role"] == "fit" else (255, 140, 0)
        _field_xy, expected_uv = projector._field_and_map(
            np.asarray(point["cad_xyz_mm"], dtype=np.float64), side
        )
        expected_x, expected_y = np.round(expected_uv).astype(int)
        if 0 <= expected_x < width and 0 <= expected_y < height:
            cv2.drawMarker(image, (int(expected_x), int(expected_y)), color,
                           cv2.MARKER_CROSS, 24, 2, cv2.LINE_AA)
        if hit.get("valid") and hit.get("map_uv_px") is not None:
            x, y = np.round(hit["map_uv_px"]).astype(int)
            if 0 <= x < width and 0 <= y < height:
                cv2.circle(image, (int(x), int(y)), 10, (255, 255, 0), 2, cv2.LINE_AA)
                cv2.line(image, (int(expected_x), int(expected_y)), (int(x), int(y)),
                         (255, 255, 0), 1, cv2.LINE_AA)
                delta = hit.get("pair_cad_error_mm")
                label = f"{point['id']} {delta:.0f}mm" if delta is not None else point["id"]
                cv2.putText(image, label, (int(x) + 10, int(y) - 8),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 0), 2, cv2.LINE_AA)
        else:
            cv2.putText(image, f"{point['id']}: invalid", (20, 42 + 28 * index),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2, cv2.LINE_AA)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), image):
        raise OSError(f"无法写入地形首交叠加图：{output}")


def solve(args):
    if args.side not in ("B", "R"):
        raise ValueError("阵营必须是 B 或 R")
    if args.ransac_threshold_px <= 0:
        raise ValueError("RANSAC 阈值必须为正数")
    pairs_path, document, image_path, image, paired, fit, check = _load_pairs(args.pairs)
    intrinsic_result, intrinsic_size = _load_intrinsics(args.intrinsics_session)
    image_size = [int(image.shape[1]), int(image.shape[0])]
    K, resize_scale = _scaled_intrinsics(
        intrinsic_result["matrix"], intrinsic_size, image_size, args.allow_intrinsics_resize
    )
    D = np.asarray(intrinsic_result["distortion"], dtype=np.float64).reshape(-1)
    pixel_domain = "raw_distorted"
    if args.undistorted_pixels:
        D = np.zeros_like(D)
        pixel_domain = "undistorted"
    solution = _solve_pose(
        fit, check, K, D, args.ransac_threshold_px, args.allow_test_fallback
    )
    test_only_reasons = []
    image_role = document.get("image", {}).get("role", "unverified")
    if image_role != "2027_field_verified":
        test_only_reasons.append(f"image_role={image_role}")
    if document.get("review_status") != "reviewed":
        test_only_reasons.append(f"review_status={document.get('review_status')}")
    if resize_scale != [1.0, 1.0]:
        test_only_reasons.append("intrinsics_scaled_to_pair_image_size")
    if solution["fit_method"].startswith("test_only_"):
        test_only_reasons.append("RANSAC_failed_all_fit_points_fallback_used")
    if not check:
        test_only_reasons.append("no_independent_check_points")
    test_only_reasons.append("production_approval_not_configured")
    pose = {
        "schema": "ysu.radar.pnp_pose.v1",
        "season": 2027,
        "side": args.side,
        "test_only": bool(test_only_reasons),
        "test_only_reasons": test_only_reasons,
        "coordinate_system": "OpenCV X_camera = R * X_CAD + t; CAD XYZ mm",
        "pixel_domain": pixel_domain,
        "image_size_px": image_size,
        "K": K.tolist(),
        "D": D.tolist(),
        "R": solution["rotation"].tolist(),
        "rvec_rad": solution["rvec"].tolist(),
        "t_mm": solution["translation_mm"].tolist(),
        "camera_center_cad_mm": solution["camera_center_mm"].tolist(),
        "assets": {
            "model_sha256": _sha256(DEFAULT_MODEL),
            "cad_manifest_sha256": _sha256(DEFAULT_CAD_MANIFEST),
            "pairs_sha256": _sha256(pairs_path),
            "image_sha256": _sha256(image_path),
            "intrinsics_session_sha256": _sha256(Path(args.intrinsics_session) / "session.json"),
        },
        "intrinsics": {
            "source_image_size_px": intrinsic_size,
            "pair_image_size_px": image_size,
            "scale_xy": resize_scale,
            "source_rms_px": float(intrinsic_result["rms_px"]),
            "session_path": str(Path(args.intrinsics_session).resolve()),
        },
        "source": {
            "pairs_path": str(pairs_path),
            "image_path": str(image_path),
            "image_role": image_role,
            "review_status": document.get("review_status"),
            "fit_point_ids": [point["id"] for point in fit],
            "check_point_ids": [point["id"] for point in check],
        },
        "solve": {
            "method": solution["fit_method"],
            "ransac_threshold_px": float(args.ransac_threshold_px),
            "ransac_inlier_ids": [fit[int(index)]["id"]
                                  for index in solution["ransac_inlier_indices"]],
            "optimized_fit_ids": [fit[int(index)]["id"] for index in solution["inlier_indices"]],
            "fit_residuals": _summary(solution["fit_residuals_px"]),
            "check_residuals": _summary(solution["check_residuals_px"]),
            "all_landmarks_in_front_of_camera": solution["all_landmarks_in_front"],
        },
    }
    output = Path(args.output).expanduser()
    if not output.is_absolute():
        output = (ROOT / output).resolve()
    overlay_path = output.with_name(f"{output.stem}-reprojection.png")
    _write_overlay(
        image, fit, check, solution["fit_projected_px"], solution["check_projected_px"],
        solution["fit_residuals_px"], solution["check_residuals_px"], overlay_path,
    )
    pose["outputs"] = {"reprojection_overlay": str(overlay_path)}
    if args.raycast:
        from tool.pnp_terrain_projection.pnp_terrain_projector import build_default_projector

        projector = build_default_projector()
        pixels = np.asarray([point["image_xy_px"] for point in paired], dtype=np.float64)
        hits = projector.project_pixels(
            pixels, K, D, solution["rotation"], solution["translation_mm"], args.side,
            image_size_px=tuple(image_size), candidate_only=False,
        )
        terrain_rows = []
        for point, hit in zip(paired, hits):
            row = {"id": point["id"], **hit}
            if hit.get("valid") and hit.get("cad_xyz_mm") is not None:
                row["pair_cad_error_mm"] = float(np.linalg.norm(
                    np.asarray(hit["cad_xyz_mm"], dtype=np.float64)
                    - np.asarray(point["cad_xyz_mm"], dtype=np.float64)
                ))
            else:
                row["pair_cad_error_mm"] = None
            terrain_rows.append(row)
        pose["terrain_projection"] = terrain_rows
        pose["outputs"]["terrain_projected_points"] = sum(bool(hit["valid"]) for hit in hits)
        terrain_overlay_path = output.with_name(f"{output.stem}-terrain-projection.png")
        _write_terrain_overlay(args.side, paired, terrain_rows, projector, terrain_overlay_path)
        pose["outputs"]["terrain_overlay"] = str(terrain_overlay_path)
        pair_errors = [row["pair_cad_error_mm"] for row in terrain_rows
                       if row["pair_cad_error_mm"] is not None]
        pose["terrain_projection_summary"] = _summary(pair_errors, unit="mm")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(pose, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                      encoding="utf-8")
    print(f"PnP 位姿已保存：{output}")
    print(f"来源：{image_role}；内参缩放={resize_scale}；测试专用={pose['test_only']}")
    print(f"拟合方式：{solution['fit_method']}；RANSAC 内点="
          f"{len(solution['ransac_inlier_indices'])}/{len(fit)}；"
          f"实际优化点={len(solution['inlier_indices'])}")
    print(f"拟合 RMS={pose['solve']['fit_residuals']['rms_px']:.2f}px；"
          f"独立检查 RMS={pose['solve']['check_residuals']['rms_px'] if check else float('nan'):.2f}px")
    if args.raycast:
        valid = pose["outputs"]["terrain_projected_points"]
        print(f"完整场地网格首交：{valid}/{len(paired)} 个配对像素落到有效场地坐标")
        if pose.get("terrain_projection_summary"):
            print(f"射线首交相对配对 CAD 点偏差 RMS="
                  f"{pose['terrain_projection_summary']['rms_mm']:.1f}mm")
        print(f"地图叠加图：{pose['outputs']['terrain_overlay']}")
    print(f"重投影叠加图：{overlay_path}")
    if pose["test_only"]:
        print("测试限制：" + "; ".join(test_only_reasons))
    return pose


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=Path, default=DEFAULT_PAIRS)
    parser.add_argument("--intrinsics-session", type=Path, default=DEFAULT_INTRINSICS_SESSION)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--side", choices=("B", "R"), default="B")
    parser.add_argument("--ransac-threshold-px", type=float, default=8.0)
    parser.add_argument("--allow-intrinsics-resize", action="store_true",
                        help="仅测试：按图像宽高分别缩放 K 的前两行")
    parser.add_argument("--allow-test-fallback", action="store_true",
                        help="仅测试：RANSAC 不足 6 点时用全部拟合点做 EPNP")
    parser.add_argument("--undistorted-pixels", action="store_true",
                        help="配对像素来自同一 K 的 remap 输出；此时使用零畸变系数")
    parser.add_argument("--raycast", action="store_true",
                        help="额外将配对像素投到完整场地网格首交面，模型占用较大内存")
    args = parser.parse_args()
    if "{side}" in str(args.output):
        args.output = Path(str(args.output).format(side=args.side))
    solve(args)


if __name__ == "__main__":
    main()
