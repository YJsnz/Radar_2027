#!/usr/bin/env python3
"""Compare 2027 map projections against visible STEP surfaces in a synthetic view.

This is a geometry/software diagnostic only. It does not estimate a real camera
pose, certify traversability, or produce competition calibration matrices.
"""

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np
import yaml

from .cad_synthetic_projection import (
    DEFAULT_CAD,
    DEFAULT_DISPLAY,
    DEFAULT_INTRINSICS,
    DEFAULT_OUTPUT,
    DEFAULT_POINTS,
    DEFAULT_POSE,
    DEFAULT_STEP,
    ROOT,
    fit_layer_diagnostics,
    load_runtime_intrinsics,
    pose_to_cv,
    sha256,
    validate_assets,
)


DEFAULT_TERRAIN = ROOT / "vision/images-2027/terrain-v1.0.0"
DEFAULT_PROFILE = ROOT / "radio/apps/match_rx/web/assets/map2027/profile.json"
REGION_IDS = tuple(range(1, 9))
REGION_NAMES = {
    1: "ground_y_low", 2: "ground_y_high", 3: "central_highland",
    4: "trapezoid_highland", 5: "commanding_structure", 6: "road_structure",
    7: "resource_structure", 8: "fortress_structure",
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_terrain_assets(terrain_dir, cad_dir, display_dir, step):
    terrain_manifest_path = terrain_dir / "manifest.json"
    terrain_manifest = read_json(terrain_manifest_path)
    cad_manifest_path = cad_dir / "manifest.json"
    display_manifest_path = display_dir / "manifest.json"
    cad = read_json(cad_manifest_path)
    if terrain_manifest.get("schema") != "ysu.radar.terrain_candidates.v1":
        raise ValueError("地形区域不是本项目 2027 CAD 标签格式")
    if terrain_manifest.get("profile") != "rmuc2027-v1.0.0-terrain1":
        raise ValueError("地形候选标签版本不是已审阅的 2027 V1.0.0")
    if sha256(step) != terrain_manifest.get("source_step_sha256"):
        raise ValueError("地形标签与当前 STEP 源文件不匹配")
    if terrain_manifest.get("cad_manifest_sha256") != sha256(cad_manifest_path):
        raise ValueError("地形标签与当前 CAD 清单不匹配")
    if terrain_manifest.get("display_manifest_sha256") != sha256(display_manifest_path):
        raise ValueError("地形标签与当前显示地图清单不匹配")
    for name in ("terrain.npz",):
        if sha256(terrain_dir / name) != terrain_manifest.get("files", {}).get(name, {}).get("sha256"):
            raise ValueError(f"地形资产校验失败：{name}")
    if sha256(cad_dir / "top_surface.npz") != cad.get("files", {}).get("top_surface.npz", {}).get("sha256"):
        raise ValueError("CAD 高度图与 CAD 清单校验值不符")
    return terrain_manifest, cad


def sample_cad_surfaces(terrain_dir, cad_dir, cad, samples_per_region, seed):
    with np.load(terrain_dir / "terrain.npz", allow_pickle=False) as terrain:
        regions = terrain["region_ids"]
        if regions.shape != (1500, 2800):
            raise ValueError(f"地形标签尺寸无效：{regions.shape}")
    with np.load(cad_dir / "top_surface.npz", allow_pickle=False) as surface:
        heights = surface["cad_z_mm"]
    if heights.shape != regions.shape:
        raise ValueError("CAD 高度图与地形标签尺寸不一致")

    rng = np.random.default_rng(seed)
    rows, columns, labels = [], [], []
    for region_id in REGION_IDS:
        candidates = np.flatnonzero((regions == region_id) & np.isfinite(heights))
        if not len(candidates):
            raise ValueError(f"地形类别 {region_id} 没有有效 CAD 高度")
        count = min(samples_per_region, len(candidates))
        selected = rng.choice(candidates, size=count, replace=False)
        row, column = np.unravel_index(selected, regions.shape)
        rows.extend(row.tolist())
        columns.extend(column.tolist())
        labels.extend([region_id] * count)

    rows = np.asarray(rows, dtype=np.int32)
    columns = np.asarray(columns, dtype=np.int32)
    region_ids = np.asarray(labels, dtype=np.uint8)
    # Pixel centres in the topdown CAD raster, in the same centimetre field frame.
    field_xy = np.column_stack((columns + 0.5, 1500.0 - (rows + 0.5), np.ones(len(rows))))
    field_to_cad = np.linalg.inv(np.asarray(cad["cad_to_field_cm"], dtype=np.float64))
    cad_xy = (field_to_cad @ field_xy.T).T[:, :2]
    xyz = np.column_stack((cad_xy, heights[rows, columns].astype(np.float64)))
    return xyz, region_ids


def cad_to_map_uv(points, cad, side):
    transform = np.asarray(cad["cad_to_field_cm"], dtype=np.float64)
    field = (transform @ np.column_stack((points[:, 0], points[:, 1], np.ones(len(points)))).T).T
    field_x, field_y = field[:, 0], field[:, 1]
    if side == "B":
        return np.column_stack((field_y, field_x))
    return np.column_stack((1500.0 - field_y, 2800.0 - field_x))


def make_vtk_scene(vtk, glb, camera_matrix, image_size, pose):
    width, height = image_size
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(width, height)
    window.SetMultiSamples(0)
    importer = vtk.vtkGLTFImporter()
    importer.SetFileName(str(glb))
    importer.SetRenderWindow(window)
    importer.Read()
    renderer = window.GetRenderers().GetFirstRenderer()
    renderer.SetUseFXAA(False)
    actors = renderer.GetActors()
    actors.InitTraversal()
    for _ in range(actors.GetNumberOfItems()):
        actors.GetNextActor().GetProperty().LightingOff()

    camera = vtk.vtkCamera()
    camera.SetPosition(*[pose["camera_position_cad_mm"][0] / 1000,
                         pose["camera_position_cad_mm"][2] / 1000,
                         -pose["camera_position_cad_mm"][1] / 1000])
    camera.SetFocalPoint(*[pose["target_cad_mm"][0] / 1000,
                           pose["target_cad_mm"][2] / 1000,
                           -pose["target_cad_mm"][1] / 1000])
    up = pose["view_up_cad"]
    camera.SetViewUp(float(up[0]), float(up[2]), float(-up[1]))
    camera.SetParallelProjection(False)
    camera.SetUseExplicitProjectionTransformMatrix(False)
    camera.SetUseHorizontalViewAngle(False)
    camera.SetViewAngle(float(np.degrees(2 * np.arctan(height / (2 * camera_matrix[1, 1])))))
    camera.SetWindowCenter(float(1 - 2 * camera_matrix[0, 2] / width),
                           float(2 * camera_matrix[1, 2] / height - 1))
    near, far = pose.get("clipping_range_m", [0.1, 100.0])
    camera.SetClippingRange(float(near), float(far))
    renderer.SetActiveCamera(camera)
    window.Render()
    picker = vtk.vtkCellPicker()
    picker.SetTolerance(0.0005)
    return window, importer, renderer, picker


def pick_visible_mesh_points(renderer, picker, image_points, image_size, cad_points):
    width, height = image_size
    visible = np.zeros(len(image_points), dtype=bool)
    picked_cad = np.full_like(cad_points, np.nan, dtype=np.float64)
    distance_mm = np.full(len(image_points), np.nan, dtype=np.float64)
    for index, (pixel, target) in enumerate(zip(image_points, cad_points)):
        x, y = pixel
        if not (0 <= x < width and 0 <= y < height):
            continue
        if not picker.Pick(float(x), float(height - y), 0.0, renderer):
            continue
        gx, gy, gz = picker.GetPickPosition()
        hit = np.array([gx * 1000.0, -gz * 1000.0, gy * 1000.0])
        picked_cad[index] = hit
        distance_mm[index] = np.linalg.norm(hit - target)
        # The top_surface asset is a 1 cm raster of the STEP mesh; allow a 5 cm
        # gate for raster interpolation and mesh tessellation at feature edges.
        visible[index] = distance_mm[index] <= 50.0
    return visible, picked_cad, distance_mm


def apply_homography(points, matrix):
    return cv2.perspectiveTransform(
        np.asarray(points, dtype=np.float32).reshape(-1, 1, 2),
        np.asarray(matrix, dtype=np.float64),
    ).reshape(-1, 2).astype(np.float64)


def current_two_layer_projection(image_points, matrices, mask):
    height, width = mask.shape[:2]
    ground = apply_homography(image_points, matrices[0])
    result = ground.copy()
    x = np.clip(np.trunc(ground[:, 0]).astype(np.int64), 0, width - 1)
    y = np.clip(np.trunc(ground[:, 1]).astype(np.int64), 0, height - 1)
    use_upper = mask[y, x, 1] > 0
    if np.any(use_upper):
        result[use_upper] = apply_homography(image_points[use_upper], matrices[1])
    # Match the runtime's integer map output after its layer choice.
    result = np.trunc(result)
    result[:, 0] = np.clip(result[:, 0], 0, width - 1)
    result[:, 1] = np.clip(result[:, 1], 0, height - 1)
    return result, use_upper


def metric_summary(predicted, truth, selected, region_ids):
    selected = selected & np.isfinite(predicted).all(axis=1) & np.isfinite(truth).all(axis=1)
    result = {"count": int(np.count_nonzero(selected))}
    if not np.any(selected):
        return {**result, "error_map_px": None}
    errors = np.linalg.norm(predicted[selected] - truth[selected], axis=1)
    finite = np.isfinite(errors)
    errors = errors[finite]
    result["error_map_px"] = {
        "mean": float(errors.mean()), "median": float(np.median(errors)),
        "p95": float(np.percentile(errors, 95)), "max": float(errors.max()),
        "unit_note": "map pixels; nominally about cm per pixel in this synthetic reference",
    }
    result["per_region"] = {}
    for region_id in REGION_IDS:
        group = selected & (region_ids == region_id)
        if not np.any(group):
            continue
        group_error = np.linalg.norm(predicted[group] - truth[group], axis=1)
        result["per_region"][REGION_NAMES[region_id]] = {
            "count": int(group.sum()), "mean_map_px": float(group_error.mean()),
            "p95_map_px": float(np.percentile(group_error, 95)),
            "max_map_px": float(group_error.max()),
        }
    return result


def write_csv(path, region_ids, cad_points, image_points, truth, visible, hit_distance,
              predictions, upper_layer):
    fields = ["sample", "region_id", "region_name", "cad_x_mm", "cad_y_mm", "cad_z_mm",
              "image_x_px", "image_y_px", "visible_in_synthetic_view", "mesh_hit_distance_mm",
              "truth_u_px", "truth_v_px", "two_layer_selected_upper"]
    for name in predictions:
        fields.extend((f"{name}_u_px", f"{name}_v_px", f"{name}_error_map_px"))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for index in range(len(cad_points)):
            row = {
                "sample": index, "region_id": int(region_ids[index]),
                "region_name": REGION_NAMES[int(region_ids[index])],
                "cad_x_mm": cad_points[index, 0], "cad_y_mm": cad_points[index, 1],
                "cad_z_mm": cad_points[index, 2], "image_x_px": image_points[index, 0],
                "image_y_px": image_points[index, 1],
                "visible_in_synthetic_view": bool(visible[index]),
                "mesh_hit_distance_mm": hit_distance[index],
                "truth_u_px": truth[index, 0], "truth_v_px": truth[index, 1],
                "two_layer_selected_upper": bool(upper_layer[index]),
            }
            for name, values in predictions.items():
                row[f"{name}_u_px"], row[f"{name}_v_px"] = values[index]
                row[f"{name}_error_map_px"] = np.linalg.norm(values[index] - truth[index])
            writer.writerow(row)


def error_preview(path, map_path, truth, predicted, visible, side):
    image = cv2.imread(str(map_path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法打开 {map_path}")
    errors = np.linalg.norm(predicted - truth, axis=1)
    for index in np.flatnonzero(visible):
        u, v = np.rint(truth[index]).astype(int)
        if not (0 <= u < image.shape[1] and 0 <= v < image.shape[0]):
            continue
        error = errors[index]
        color = (40, 210, 60) if error < 5 else (0, 210, 255) if error < 20 else (30, 30, 240)
        cv2.circle(image, (u, v), 3, color, -1, cv2.LINE_AA)
    cv2.rectangle(image, (8, 8), (1330, 52), (20, 20, 20), -1)
    cv2.putText(image, f"SYNTHETIC ONLY | SIDE {side} | current two-layer error: green <5px, yellow <20px, red >=20px",
                (18, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (255, 255, 255), 2, cv2.LINE_AA)
    if not cv2.imwrite(str(path), image):
        raise OSError(f"无法保存模型误差预览：{path}")


def run(args):
    from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLRenderWindow  # noqa: F401
    import vtk

    validate_terrain_assets(args.terrain, args.cad, args.display, args.step)
    pose_config = yaml.safe_load(args.pose.read_text(encoding="utf-8"))
    if (not isinstance(pose_config, dict)
            or pose_config.get("schema") != "ysu.radar.cad_synthetic_camera.v1"
            or pose_config.get("synthetic_only") is not True):
        raise ValueError("必须使用 schema 正确且 synthetic_only: true 的相机位姿")
    intrinsics = load_runtime_intrinsics(args.intrinsics)
    camera_matrix = intrinsics["camera_matrix"]
    image_size = tuple(intrinsics["image_size"])
    if pose_config.get("image_size_px") != list(image_size):
        raise ValueError("虚拟位姿图像尺寸与内参图像尺寸不一致")
    cad, display, point_sets, asset_hashes = validate_assets(
        args.cad, args.display, args.points, args.step,
        args.cache / "geometry.json", args.cache / "field.glb")
    if cad["profile"] != "rmuc2027-v1.0.0-cad1":
        raise ValueError("只接受已审阅的 2027 V1.0.0 CAD")
    samples, region_ids = sample_cad_surfaces(
        args.terrain, args.cad, cad, args.samples_per_region, args.seed)
    args.output.mkdir(parents=True, exist_ok=True)
    profile = read_json(args.profile)
    sides = {}

    for side in args.sides:
        pose = pose_config["sides"][side]
        rotation, rotation_vector, translation = pose_to_cv(
            pose["camera_position_cad_mm"], pose["target_cad_mm"], pose["view_up_cad"])
        ideal_points, _ = cv2.projectPoints(samples, rotation_vector, translation,
                                             camera_matrix, None)
        ideal_points = ideal_points.reshape(-1, 2)
        truth = cad_to_map_uv(samples, cad, side)
        calibration = point_sets[side]
        calibration_xyz = np.asarray(
            [item["cad_xyz_mm"] for item in calibration["point_details"]], dtype=np.float64)
        calibration_pixels, _ = cv2.projectPoints(
            calibration_xyz, rotation_vector, translation, camera_matrix, None)
        calibration_pixels = calibration_pixels.reshape(-1, 2)
        calibration_truth = np.asarray(calibration["map_points"], dtype=np.float64).reshape(-1, 2)
        matrices = []
        for layer_index in range(2):
            start, stop = layer_index * 6, (layer_index + 1) * 6
            matrix, _ = fit_layer_diagnostics(
                calibration_pixels[start:stop], calibration_truth[start:stop])
            matrices.append(matrix)
        global_matrix, _ = cv2.findHomography(
            calibration_pixels.astype(np.float32), calibration_truth.astype(np.float32), method=0)
        if global_matrix is None or not np.isfinite(global_matrix).all():
            raise ValueError(f"{side} 侧全点单应矩阵拟合失败")

        side_profile = profile["sides"][side]
        mask_path = args.profile.parent / side_profile["mask"]["file"]
        if sha256(mask_path) != side_profile["mask"]["sha256"]:
            raise ValueError(f"{side} 侧两层 mask 哈希与共享档案不符")
        mask = cv2.imread(str(mask_path), cv2.IMREAD_COLOR)
        if mask is None or mask.shape[:2] != (2800, 1500):
            raise ValueError(f"{side} 侧 mask 尺寸错误")
        if (np.any(mask[:, :, 0] != 0) or np.any(mask[:, :, 2] != 0)
                or not np.isin(mask[:, :, 1], (0, 255)).all()):
            raise ValueError(f"{side} 侧 mask 不是黑/绿二值选择编码")
        two_layer, upper_layer = current_two_layer_projection(ideal_points, matrices, mask)
        ground_only = np.trunc(apply_homography(ideal_points, matrices[0]))
        ground_only[:, 0] = np.clip(ground_only[:, 0], 0, mask.shape[1] - 1)
        ground_only[:, 1] = np.clip(ground_only[:, 1], 0, mask.shape[0] - 1)
        global_h = apply_homography(ideal_points, global_matrix)

        window, importer, renderer, picker = make_vtk_scene(
            vtk, args.cache / "field.glb", camera_matrix, image_size, pose)
        visible, picked_cad, hit_distance = pick_visible_mesh_points(
            renderer, picker, ideal_points, image_size, samples)
        ray_map = cad_to_map_uv(picked_cad, cad, side)
        # A map coordinate is valid only for points whose sampled STEP surface is
        # the first surface hit by this virtual camera ray.
        ray_map[~visible] = np.nan
        window.Finalize()
        del importer, renderer, picker, window

        in_frame = ((ideal_points[:, 0] >= 0) & (ideal_points[:, 0] < image_size[0])
                    & (ideal_points[:, 1] >= 0) & (ideal_points[:, 1] < image_size[1]))
        scored = visible & in_frame
        predictions = {
            "single_homography_all_anchors": global_h,
            "ground_only_homography": ground_only,
            "current_two_layer_mask_homography": two_layer,
            "visible_step_ray_mesh": ray_map,
        }
        model_metrics = {
            name: metric_summary(values, truth, scored, region_ids)
            for name, values in predictions.items()
        }
        output_stem = f"projection_models_{side}"
        csv_path = args.output / f"{output_stem}.csv"
        write_csv(csv_path, region_ids, samples, ideal_points, truth, visible, hit_distance,
                  predictions, upper_layer)
        preview_path = args.output / f"{output_stem}_two_layer_error.png"
        map_path = args.display / side_profile["image"]["file"]
        error_preview(preview_path, map_path, truth, two_layer, scored, side)
        sides[side] = {
            "virtual_pose_cad_mm": {
                "camera_position": pose["camera_position_cad_mm"],
                "target": pose["target_cad_mm"],
                "view_up": pose["view_up_cad"],
            },
            "sample_count": int(len(samples)),
            "samples_per_region": args.samples_per_region,
            "region_names": REGION_NAMES,
            "in_frame_count": int(in_frame.sum()),
            "visible_first_hit_count": int(visible.sum()),
            "scored_visible_in_frame_count": int(scored.sum()),
            "mesh_visibility_gate_mm": 50.0,
            "terrain_surface_source": "topmost STEP CAD height raster; region labels 1-8; geometry category is not traversability",
            "models": model_metrics,
            "upper_layer_selected_count": int(upper_layer.sum()),
            "outputs": {"csv": csv_path.name, "two_layer_error_preview": preview_path.name},
        }
        print(f"{side}: 可见且在图内 {scored.sum()}/{len(samples)} 个 CAD 样本")
        for name, metrics in model_metrics.items():
            error = metrics["error_map_px"]
            if error:
                print(f"  {name}: mean={error['mean']:.2f}px P95={error['p95']:.2f}px max={error['max']:.2f}px")

    report = {
        "schema": "ysu.radar.cad_projection_model_comparison.v1",
        "synthetic_only": True,
        "status": "synthetic_comparison_complete_physical_validation_pending",
        "method": "known CAD XYZ -> synthetic undistorted camera pixels -> fit current homographies or pick first STEP mesh intersection -> compare with CAD map XY",
        "interpretation": "These results measure model behavior for the configured synthetic pose only. CAD region labels do not prove traversability; the ray-mesh model is a geometry reference, not a production runtime implementation.",
        "prohibited_use": "Do not copy this pose, fitted matrices, or synthetic error figures into competition calibration/runtime configuration.",
        "camera_intrinsics": intrinsics["summary"],
        "pose_profile": pose_config.get("profile"),
        "seed": args.seed,
        "asset_sha256": {
            **asset_hashes,
            "terrain_manifest": sha256(args.terrain / "manifest.json"),
            "terrain_npz": sha256(args.terrain / "terrain.npz"),
            "cad_top_surface": sha256(args.cad / "top_surface.npz"),
            "synthetic_pose_yaml": sha256(args.pose),
            "intrinsic_runtime_yaml": sha256(args.intrinsics),
        },
        "model_definitions": {
            "single_homography_all_anchors": "One OpenCV homography fitted to all 12 synthetic anchor pairs.",
            "ground_only_homography": "First-layer homography applied to every synthetic surface point.",
            "current_two_layer_mask_homography": "The production two-layer mask selection rule applied to the two synthetic layer homographies, with integer map output.",
            "visible_step_ray_mesh": "VTK first hit on the STEP-derived mesh, converted back to the side map; geometry-only reference, not current runtime code.",
        },
        "physical_validation": {
            "camera_pose_measured": False, "real_field_images_used": False,
            "traversability_labels_confirmed": False, "field_accuracy_claimed": False,
        },
        "sides": sides,
    }
    report_path = args.output / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"投影模型离线对照完成：{report_path}")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intrinsics", type=Path, default=DEFAULT_INTRINSICS)
    parser.add_argument("--pose", type=Path, default=DEFAULT_POSE)
    parser.add_argument("--step", type=Path, default=DEFAULT_STEP)
    parser.add_argument("--cache", type=Path, default=ROOT / "tool/data/map2027")
    parser.add_argument("--cad", type=Path, default=DEFAULT_CAD)
    parser.add_argument("--display", type=Path, default=DEFAULT_DISPLAY)
    parser.add_argument("--points", type=Path, default=DEFAULT_POINTS)
    parser.add_argument("--terrain", type=Path, default=DEFAULT_TERRAIN)
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT / "model_comparison")
    parser.add_argument("--side", choices=("B", "R", "both"), default="both")
    parser.add_argument("--samples-per-region", type=int, default=240)
    parser.add_argument("--seed", type=int, default=20271121)
    args = parser.parse_args()
    if args.samples_per_region < 1:
        parser.error("--samples-per-region 必须大于零")
    args.sides = ["B", "R"] if args.side == "both" else [args.side]
    return args


if __name__ == "__main__":
    run(parse_args())
