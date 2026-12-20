#!/usr/bin/env python3
"""Render the 2027 CAD with a synthetic camera and exercise the map projection path.

Every output is synthetic. The virtual camera pose is a software-test fixture,
not a measured installation pose or a competition calibration matrix.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import cv2
import numpy as np
import yaml

from tool import ROOT

DEFAULT_INTRINSICS = ROOT / "vision/intrinsic_runtime.yaml"
DEFAULT_POSE = ROOT / "experiments/projection/cad/cad_synthetic_camera_2027.yaml"
DEFAULT_STEP = ROOT / "docs/UTF-8__RMUC2027_V1.0.0.stp"
DEFAULT_CAD = ROOT / "vision/images-2027/cad-v1.0.0"
DEFAULT_DISPLAY = ROOT / "vision/images-2027/display-v1.0.0"
DEFAULT_POINTS = ROOT / "radio/apps/match_rx/web/assets/map2027"
DEFAULT_OUTPUT = ROOT / "tool/data/cad_synthetic_projection"


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cad_point_to_gltf(point):
    """CAD mm (X,Y,Z) to GLB metres (X,Z,-Y), per the asset manifest."""
    x, y, z = point
    return [x / 1000.0, z / 1000.0, -y / 1000.0]


def pose_to_cv(camera_position, target, up_reference):
    position = np.asarray(camera_position, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    up_reference = np.asarray(up_reference, dtype=np.float64)
    forward = target - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up_reference)
    right_norm = np.linalg.norm(right)
    if right_norm < 1e-9:
        raise ValueError("虚拟相机视线与 view_up_cad_mm 平行")
    right /= right_norm
    up = np.cross(right, forward)
    rotation = np.vstack((right, -up, forward))
    rotation_vector, _ = cv2.Rodrigues(rotation)
    translation = -rotation @ position
    return rotation, rotation_vector, translation


def load_runtime_intrinsics(path):
    sys.path.insert(0, str(ROOT / "vision"))
    from camera_intrinsics import RuntimeCameraIntrinsics

    runtime = RuntimeCameraIntrinsics.load(path)
    if runtime is None:
        raise ValueError(f"內参运行配置未启用：{path}")
    image_size = [int(runtime.camera_info["image_width"]), int(runtime.camera_info["image_height"])]
    camera_matrix = runtime.camera_matrix.astype(np.float64)
    distortion = runtime.distortion.reshape(-1).astype(np.float64)
    solution_text = runtime.values["solution"]["directory"]
    solution_path = Path(solution_text).expanduser()
    if not solution_path.is_absolute():
        solution_path = (runtime.config_path.parent / solution_path).resolve()
    report_file = solution_path / "report.json"
    return {
        "runtime": runtime,
        "camera_matrix": camera_matrix,
        "distortion": distortion,
        "image_size": image_size,
        "solution_path": solution_path,
        "report_path": report_file,
        "report_sha256": sha256(report_file),
        "summary": {
            "camera_model": runtime.camera["model"],
            "serial": runtime.camera["serial"],
            "image_size_px": image_size,
            "resolution_mode": runtime.report["metadata"]["resolution"],
            "rms_px": runtime.report["rms_px"],
            "physical_validation_required": bool(runtime.report.get("physical_validation_required", True)),
            "physical_validation_confirmed": bool(runtime.values["physical_validation_confirmed"]),
            "candidate_mode_allowed": bool(runtime.values["allow_unverified_candidate"]),
            "lens_recorded": bool(runtime.report["metadata"].get("lens")),
            "focus_recorded": bool(runtime.report["metadata"].get("focus")),
            "solution_report_sha256": sha256(report_file),
            "camera_matrix": camera_matrix.tolist(),
            "distortion_coefficients": distortion.tolist(),
        },
    }


def validate_assets(cad_dir, display_dir, points_dir, step, mesh_metadata, glb):
    cad_manifest_path = cad_dir / "manifest.json"
    display_manifest_path = display_dir / "manifest.json"
    cad = read_json(cad_manifest_path)
    display = read_json(display_manifest_path)
    step_hash = sha256(step)
    if step_hash != cad.get("source_sha256"):
        raise ValueError("STEP 源文件与已核验的 2027 V1.0.0 CAD 资产不匹配")
    geometry = read_json(mesh_metadata)
    if (geometry.get("profile") != cad.get("profile") or
            geometry.get("source_sha256") != step_hash):
        raise ValueError("CAD 网格缓存未绑定到当前 STEP 源文件，请重新从 STEP 导出网格")
    mesh_hash = sha256(glb)
    cad_hash = sha256(cad_manifest_path)
    display_hash = sha256(display_manifest_path)
    if display.get("cad_manifest_sha256") != cad_hash:
        raise ValueError("地胶显示图与 CAD manifest 绑定不一致")
    if cad.get("profile") != "rmuc2027-v1.0.0-cad1":
        raise ValueError("CAD 不是已审阅的 2027 V1.0.0 资产")
    if cad.get("image_coordinates", {}).get("topdown.png") != ["X_cm", "1500 - Y_cm"]:
        raise ValueError("CAD 顶视图坐标约定与预期不同")

    point_sets = {}
    for side, filename, map_image in (
        ("B", "points_B.json", "blue_bottom.png"),
        ("R", "points_R.json", "red_bottom.png"),
    ):
        points_path = points_dir / filename
        points = read_json(points_path)
        if points.get("side") != side or points.get("season") != 2027:
            raise ValueError(f"{filename} 不是 2027 {side} 侧点集")
        if points.get("cad_mesh_sha256") != mesh_hash or points.get("cad_manifest_sha256") != cad_hash:
            raise ValueError(f"{filename} 与当前 CAD 资产绑定不一致")
        if points.get("map_sha256") != display.get("files", {}).get(map_image, {}).get("sha256"):
            raise ValueError(f"{filename} 与 {map_image} 显示图哈希不一致")
        if len(points.get("map_points", [])) != 2 or any(len(layer) != 6 for layer in points["map_points"]):
            raise ValueError(f"{filename} 预期每层六个地图点")
        if len(points.get("point_details", [])) != 12:
            raise ValueError(f"{filename} 缺少 12 个 CAD 点详情")
        points["_source_sha256"] = sha256(points_path)
        point_sets[side] = points
    return cad, display, point_sets, {
        "source_step_sha256": step_hash,
        "cad_geometry_cache_sha256": sha256(mesh_metadata),
        "cad_glb_sha256": mesh_hash,
        "cad_manifest_sha256": cad_hash,
        "display_manifest_sha256": display_hash,
        "point_sets_sha256": {side: points["_source_sha256"] for side, points in point_sets.items()},
    }


def render_ideal_cad(vtk, glb, camera_matrix, image_size, pose, cad_points, display_gamma=0.72):
    from vtk.util.numpy_support import vtk_to_numpy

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
    renderer.SetBackground(0.60, 0.61, 0.63)
    renderer.SetUseFXAA(False)
    actors = renderer.GetActors()
    actors.InitTraversal()
    for _ in range(actors.GetNumberOfItems()):
        actor = actors.GetNextActor()
        actor.GetProperty().LightingOff()

    camera = vtk.vtkCamera()
    camera.SetPosition(*cad_point_to_gltf(pose["camera_position_cad_mm"]))
    camera.SetFocalPoint(*cad_point_to_gltf(pose["target_cad_mm"]))
    up = pose["view_up_cad"]
    camera.SetViewUp(float(up[0]), float(up[2]), float(-up[1]))
    camera.SetParallelProjection(False)
    camera.SetUseExplicitProjectionTransformMatrix(False)
    camera.SetUseHorizontalViewAngle(False)
    camera.SetViewAngle(float(np.degrees(2.0 * np.arctan(height / (2.0 * camera_matrix[1, 1])))))
    camera.SetWindowCenter(
        float(1.0 - 2.0 * camera_matrix[0, 2] / width),
        float(2.0 * camera_matrix[1, 2] / height - 1.0),
    )
    near, far = pose["clipping_range_m"]
    camera.SetClippingRange(float(near), float(far))
    renderer.SetActiveCamera(camera)
    window.Render()
    rendered_points = []
    for point in cad_points:
        renderer.SetWorldPoint(*cad_point_to_gltf(point), 1.0)
        renderer.WorldToDisplay()
        display_x, display_y, _ = renderer.GetDisplayPoint()
        rendered_points.append([display_x, height - display_y])
    capture = vtk.vtkWindowToImageFilter()
    capture.SetInput(window)
    capture.SetInputBufferTypeToRGB()
    capture.ReadFrontBufferOff()
    capture.Update()
    image = vtk_to_numpy(capture.GetOutput().GetPointData().GetScalars())
    image = image.reshape(height, width, 3)[::-1].copy()
    window.Finalize()
    # This display-only lift keeps STEP's dark CAD materials legible; it is not a camera response model.
    if not 0.4 <= display_gamma <= 1.0:
        raise ValueError("预览 display_gamma 应在 0.4～1.0")
    normalized = np.power(np.arange(256, dtype=np.float32) / 255.0, display_gamma)
    lut = np.rint((0.12 + 0.88 * normalized) * 255).astype(np.uint8)
    return lut[image], np.asarray(rendered_points, dtype=np.float64), {
        "source": "STEP-derived CAD assembly materials and geometry",
        "lighting": "disabled to avoid directional dark faces",
        "background_rgb": [0.60, 0.61, 0.63],
        "display_gamma": display_gamma,
        "minimum_display_level": 0.12,
        "external_floor_texture": False,
    }


def synthesize_distortion(ideal_rgb, camera_matrix, distortion):
    height, width = ideal_rgb.shape[:2]
    grid_x, grid_y = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    distorted_pixels = np.stack((grid_x, grid_y), axis=-1).reshape(-1, 1, 2)
    ideal_pixels = cv2.undistortPoints(
        distorted_pixels, camera_matrix, distortion, P=camera_matrix).reshape(height, width, 2)
    return cv2.remap(ideal_rgb, ideal_pixels[:, :, 0], ideal_pixels[:, :, 1],
                     interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT), ideal_pixels


def project_cad_points(details, camera_matrix, distortion, rotation_vector, translation):
    object_points = np.asarray([item["cad_xyz_mm"] for item in details], dtype=np.float64)
    ideal, _ = cv2.projectPoints(object_points, rotation_vector, translation, camera_matrix, None)
    distorted, _ = cv2.projectPoints(object_points, rotation_vector, translation, camera_matrix, distortion)
    return object_points, ideal.reshape(-1, 2), distorted.reshape(-1, 2)


def point_map_xy_from_cad(points, cad_manifest, side):
    transform = np.asarray(cad_manifest["cad_to_field_cm"], dtype=np.float64)
    result = []
    for xyz in points:
        field = transform @ np.array([xyz[0], xyz[1], 1.0])
        field_x, field_y = field[:2]
        result.append([field_y, field_x] if side == "B" else [1500 - field_y, 2800 - field_x])
    return np.asarray(result, dtype=np.float64)


def fit_layer_diagnostics(ideal_points, target_points):
    matrix, _ = cv2.findHomography(ideal_points.astype(np.float32), target_points.astype(np.float32), method=0)
    if matrix is None or not np.isfinite(matrix).all():
        raise ValueError("合成点的分层单应矩阵拟合失败")
    fitted = cv2.perspectiveTransform(ideal_points.reshape(-1, 1, 2).astype(np.float32), matrix).reshape(-1, 2)
    training = np.linalg.norm(fitted - target_points, axis=1)
    held_out = []
    for index in range(len(ideal_points)):
        keep = np.arange(len(ideal_points)) != index
        loo_matrix, _ = cv2.findHomography(
            ideal_points[keep].astype(np.float32), target_points[keep].astype(np.float32), method=0)
        if loo_matrix is None:
            raise ValueError("留一点拟合单应矩阵失败")
        projected = cv2.perspectiveTransform(
            ideal_points[index:index + 1].reshape(-1, 1, 2).astype(np.float32), loo_matrix).reshape(2)
        held_out.append(float(np.linalg.norm(projected - target_points[index])))
    held_out = np.asarray(held_out)
    return matrix, {
        "point_count": int(len(ideal_points)),
        "training_residual_px": {"mean": float(training.mean()), "p95": float(np.percentile(training, 95)),
                                 "max": float(training.max())},
        "leave_one_out_residual_px": {"mean": float(held_out.mean()), "p95": float(np.percentile(held_out, 95)),
                                      "max": float(held_out.max())},
        "interpretation": "仅为分层单应代码路径诊断；CAD 点非严格共面时残差包含模型误差，不是现场精度结论。",
    }


def draw_points(image_bgr, point_details, locations, title):
    output = image_bgr.copy()
    cv2.rectangle(output, (8, 8), (390, 43), (15, 15, 15), -1)
    cv2.putText(output, title, (18, 33), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2, cv2.LINE_AA)
    colors = ((0, 220, 255), (255, 210, 0))  # BGR: yellow and cyan layers
    height, width = output.shape[:2]
    for index, (detail, xy) in enumerate(zip(point_details, locations)):
        x, y = np.rint(xy).astype(int)
        if not (0 <= x < width and 0 <= y < height):
            continue
        color = colors[0 if index < 6 else 1]
        cv2.circle(output, (x, y), 7, (0, 0, 0), 2, cv2.LINE_AA)
        cv2.circle(output, (x, y), 5, color, -1, cv2.LINE_AA)
        cv2.putText(output, detail["id"], (x + 8, y - 7), cv2.FONT_HERSHEY_SIMPLEX,
                    0.42, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(output, detail["id"], (x + 8, y - 7), cv2.FONT_HERSHEY_SIMPLEX,
                    0.42, color, 1, cv2.LINE_AA)
    return output


def run(args):
    sys.path.insert(0, str(ROOT / "vision"))
    from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLRenderWindow  # noqa: F401
    import vtk
    from camera_intrinsics import BoundCameraIntrinsics

    pose_config = yaml.safe_load(args.pose.read_text(encoding="utf-8"))
    if not isinstance(pose_config, dict) or pose_config.get("schema") != "ysu.radar.cad_synthetic_camera.v1":
        raise ValueError("合成相机配置 schema 无效")
    if pose_config.get("synthetic_only") is not True:
        raise ValueError("虚拟相机配置必须显式 synthetic_only: true")
    poses = pose_config.get("sides")
    if not isinstance(poses, dict) or set(poses) != {"B", "R"}:
        raise ValueError("合成相机配置必须同时定义 B/R 两侧")

    intrinsics = load_runtime_intrinsics(args.intrinsics)
    camera_matrix = intrinsics["camera_matrix"]
    distortion = intrinsics["distortion"]
    width, height = intrinsics["image_size"]
    if pose_config.get("image_size_px") != [width, height]:
        raise ValueError(f"合成相机图像尺寸与内参不符：{pose_config.get('image_size_px')} != {[width, height]}")
    cad_dir, display_dir = args.cad, args.display
    glb = args.cache / "field.glb"
    cad, display, point_sets, asset_hashes = validate_assets(
        cad_dir, display_dir, args.points, args.step, args.cache / "geometry.json", glb)
    output_dir = args.output
    output_dir.mkdir(parents=True, exist_ok=True)

    # The verified STEP source and its OCP-generated GLB mesh cache are used for the virtual image.
    reports = {}
    for side in args.sides:
        points = point_sets[side]
        pose = poses[side]
        position = np.asarray(pose["camera_position_cad_mm"], dtype=np.float64)
        target = np.asarray(pose["target_cad_mm"], dtype=np.float64)
        up = np.asarray(pose["view_up_cad"], dtype=np.float64)
        if position.shape != (3,) or target.shape != (3,) or up.shape != (3,):
            raise ValueError(f"{side} 侧虚拟相机位姿必须是 CAD XYZ 三维向量")
        rotation, rotation_vector, translation = pose_to_cv(position, target, up)
        object_points, ideal_points, distorted_points = project_cad_points(
            points["point_details"], camera_matrix, distortion, rotation_vector, translation)
        ideal_rgb, rendered_points, render_info = render_ideal_cad(
            vtk, glb, camera_matrix, [width, height], pose, object_points,
            float(pose_config.get("display_gamma", 0.72)))
        render_projection_error = np.linalg.norm(rendered_points - ideal_points, axis=1)
        if float(render_projection_error.max()) > 5.0:
            raise ValueError(
                f"{side} 侧 VTK 渲染点与 OpenCV K 投影不一致："
                f"{render_projection_error.max():.2f}px > 5px")
        raw_rgb, ideal_to_distorted_map = synthesize_distortion(ideal_rgb, camera_matrix, distortion)
        raw_bgr = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2BGR)

        undistorted_points = cv2.undistortPoints(
            distorted_points.reshape(-1, 1, 2), camera_matrix, distortion, P=camera_matrix).reshape(-1, 2)
        point_roundtrip = np.linalg.norm(undistorted_points - ideal_points, axis=1)
        if float(point_roundtrip.max()) > 0.05:
            raise ValueError(f"{side} 侧畸变点反算误差过大：{point_roundtrip.max():.4f}px")

        profile = {"synthetic_test": True, "intrinsics_sha256": intrinsics["summary"]["solution_report_sha256"]}
        bound_intrinsics = BoundCameraIntrinsics((width, height), camera_matrix, distortion, profile)
        restored_bgr = bound_intrinsics.apply(raw_bgr)
        ideal_bgr = cv2.cvtColor(ideal_rgb, cv2.COLOR_RGB2BGR)
        valid = ((ideal_to_distorted_map[:, :, 0] >= 0) &
                 (ideal_to_distorted_map[:, :, 0] < width - 1) &
                 (ideal_to_distorted_map[:, :, 1] >= 0) &
                 (ideal_to_distorted_map[:, :, 1] < height - 1))
        image_error = np.abs(restored_bgr.astype(np.int16) - ideal_bgr.astype(np.int16)).mean(axis=2)[valid]
        if not valid.any() or not np.isfinite(image_error).all():
            raise ValueError("合成去畸变图像对比无有效像素")

        cad_points = object_points
        target_map = np.asarray(points["map_points"], dtype=np.float64).reshape(-1, 2)
        detail_map = np.asarray([item["map_uv"] for item in points["point_details"]], dtype=np.float64)
        if float(np.linalg.norm(detail_map - target_map, axis=1).max()) > 0.02:
            raise ValueError(f"{side} 侧 points.json 的 map_points 与 point_details 次序或数值不一致")
        coordinate_map = point_map_xy_from_cad(cad_points, cad, side)
        coordinate_errors = np.linalg.norm(coordinate_map - target_map, axis=1)
        if float(coordinate_errors.max()) > 0.02:
            raise ValueError(f"{side} 侧 CAD→红蓝地图坐标公式与正式点集不一致：{coordinate_errors.max():.4f}px")

        layer_reports = []
        projected_map = np.zeros_like(target_map, dtype=np.float32)
        matrices = []
        for layer_index in range(2):
            start, stop = layer_index * 6, (layer_index + 1) * 6
            matrix, diagnostic = fit_layer_diagnostics(
                ideal_points[start:stop], target_map[start:stop])
            matrices.append(matrix)
            projected_map[start:stop] = cv2.perspectiveTransform(
                ideal_points[start:stop].reshape(-1, 1, 2).astype(np.float32), matrix).reshape(-1, 2)
            layer_reports.append({"layer": layer_index + 1, **diagnostic})
        if not np.isfinite(projected_map).all():
            raise ValueError("分层单应矩阵输出包含无效地图坐标")

        raw_overlay = draw_points(raw_bgr, points["point_details"], distorted_points,
                                  f"SYNTHETIC CAD VIEW | SIDE {side} | DISTORTED")
        undistorted_overlay = draw_points(restored_bgr, points["point_details"], ideal_points,
                                          f"SYNTHETIC CAD VIEW | SIDE {side} | UNDISTORTED")
        map_image_path = display_dir / ("blue_bottom.png" if side == "B" else "red_bottom.png")
        map_bgr = cv2.imread(str(map_image_path), cv2.IMREAD_COLOR)
        if map_bgr is None:
            raise ValueError(f"无法读取地图显示图：{map_image_path}")
        for index, (detail, xy) in enumerate(zip(points["point_details"], projected_map)):
            x, y = np.rint(xy).astype(int)
            if 0 <= x < map_bgr.shape[1] and 0 <= y < map_bgr.shape[0]:
                color = (0, 220, 255) if index < 6 else (255, 210, 0)
                cv2.circle(map_bgr, (x, y), 6, color, -1, cv2.LINE_AA)
                cv2.putText(map_bgr, detail["id"], (x + 7, y - 7), cv2.FONT_HERSHEY_SIMPLEX,
                            0.42, color, 1, cv2.LINE_AA)
        cv2.putText(map_bgr, f"SYNTHETIC HOMOGRAPHY | SIDE {side}", (18, 36),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)

        image_names = {
            "distorted_cad": f"side_{side}_cad_distorted.png",
            "undistorted_cad": f"side_{side}_cad_undistorted.png",
            "homography_map": f"side_{side}_homography_map.png",
        }
        for key, image in (("distorted_cad", raw_overlay), ("undistorted_cad", undistorted_overlay),
                           ("homography_map", map_bgr)):
            if not cv2.imwrite(str(output_dir / image_names[key]), image):
                raise OSError(f"无法写出合成预览：{output_dir / image_names[key]}")
        image_hashes = {key: sha256(output_dir / name) for key, name in image_names.items()}

        reports[side] = {
            "pose_cad_mm": {"camera_position": position.tolist(), "target": target.tolist(),
                            "view_up": up.tolist()},
            "point_count": len(points["point_details"]),
            "in_frame_point_count": int(np.sum(
                (distorted_points[:, 0] >= 0) & (distorted_points[:, 0] < width) &
                (distorted_points[:, 1] >= 0) & (distorted_points[:, 1] < height))),
            "point_ids": [item["id"] for item in points["point_details"]],
            "cad_to_map_formula_max_error_px": float(coordinate_errors.max()),
            "distorted_to_ideal_point_roundtrip_max_px": float(point_roundtrip.max()),
            "vtk_render_projection_error_px": {
                "mean": float(render_projection_error.mean()),
                "p95": float(np.percentile(render_projection_error, 95)),
                "max": float(render_projection_error.max()),
            },
            "software_remap_image_error_valid_pixels": {
                "count": int(valid.sum()), "mean_gray_abs": float(image_error.mean()),
                "p95_gray_abs": float(np.percentile(image_error, 95)),
                "max_gray_abs": float(image_error.max()),
            },
            "homography_layers": layer_reports,
            "homography_matrices_synthetic_only": [matrix.tolist() for matrix in matrices],
            "images": image_names,
            "image_sha256": image_hashes,
        }

    report = {
        "schema": "ysu.radar.cad_synthetic_projection.v1",
        "synthetic_only": True,
        "status": "software_checks_passed_physical_validation_pending",
        "generated_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "verification_scope": "CAD mesh projection, measured-candidate K/D lens model, production OpenCV remap, CAD→map conversion, and per-layer OpenCV homography path.",
        "prohibited_use": "Do not copy synthetic pose or homography matrices into competition calibration/runtime configuration.",
        "intrinsics": intrinsics["summary"],
        "configuration_sha256": {
            "intrinsic_runtime_yaml": sha256(args.intrinsics),
            "synthetic_pose_yaml": sha256(args.pose),
        },
        "assets": asset_hashes,
        "render_appearance": render_info,
        "pose_profile": pose_config.get("profile"),
        "virtual_camera_render_uses": "The V1.0.0 STEP source is SHA-256 checked and bound to its OCP-generated CAD mesh cache; geometry and CAD material colors come from that STEP. No external floor texture, actual camera image, or field extrinsics are used.",
        "display_gamma": float(pose_config.get("display_gamma", 0.72)),
        "software_checks": {
            "cad_asset_binding": "passed",
            "red_blue_cad_coordinate_conversion": "passed",
            "opencv_distortion_projection_roundtrip": "passed",
            "production_intrinsics_remap": "passed",
            "vtk_render_projection_alignment": "passed",
            "synthetic_homography_fit_and_map_application": "passed",
        },
        "physical_validation": {
            "camera_pose_measured": False,
            "field_image_available": False,
            "intrinsic_candidate_independently_verified": bool(intrinsics["summary"]["physical_validation_confirmed"]),
            "real_red_blue_extrinsics_verified": False,
            "field_accuracy_claimed": False,
        },
        "sides": reports,
        "notes": [
            "装配几何和部件颜色直接来自 SHA-256 绑定的官方 STEP；field.glb 仅为 STEP 转换出的网格缓存。",
            "渲染关闭方向光照并抬高暗部显示下限；这只改善预览可读性，不修改 STEP 文件或声称现场材质亮度。",
            "STEP 中的深色地胶按原 CAD 颜色渲染，并在预览中抬为深灰；不是移除几何或改写颜色。",
            "CAD 手选点及像素/场地坐标均来自参考资产；地面高度与实地规则坐标仍未做现场核验。",
            "分层单应残差用于软件/模型诊断，不能替代红蓝实机标定及现场已知点验收。",
        ],
    }
    report_path = output_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"CAD 合成投影软件检查完成：{output_dir}")
    print("物理验证仍未完成；合成相机位姿/矩阵不可用于比赛配置。")
    for side, side_report in reports.items():
        render_error = side_report["vtk_render_projection_error_px"]
        print(f"{side} VTK/CV 渲染点投影差：mean={render_error['mean']:.2f}px "
              f"P95={render_error['p95']:.2f}px max={render_error['max']:.2f}px")
        for layer in side_report["homography_layers"]:
            loo = layer["leave_one_out_residual_px"]
            print(f"{side} L{layer['layer']} 留一点地图残差：mean={loo['mean']:.2f}px "
                  f"P95={loo['p95']:.2f}px max={loo['max']:.2f}px")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intrinsics", type=Path, default=DEFAULT_INTRINSICS)
    parser.add_argument("--pose", type=Path, default=DEFAULT_POSE)
    parser.add_argument("--step", type=Path, default=DEFAULT_STEP)
    parser.add_argument("--cache", type=Path, default=ROOT / "tool/data/map2027")
    parser.add_argument("--cad", type=Path, default=DEFAULT_CAD)
    parser.add_argument("--display", type=Path, default=DEFAULT_DISPLAY)
    parser.add_argument("--points", type=Path, default=DEFAULT_POINTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--side", choices=("B", "R", "both"), default="both")
    args = parser.parse_args()
    args.sides = ["B", "R"] if args.side == "both" else [args.side]
    return args


if __name__ == "__main__":
    run(parse_args())
