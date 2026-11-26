#!/usr/bin/env python3
"""生成自包含的 2027 地图资产与标定检查页；只读，不打开相机。"""
import argparse
import base64
import hashlib
import html
import json
from pathlib import Path
import sys

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
VISION = ROOT / "vision"
sys.path.insert(0, str(VISION))

from camera_calibration import calibration_points_path, validate_map_calibration
from map_assets import load_profile, profile_binding


PROFILE_PATH = ROOT / "radio/apps/match_rx/web/assets/map2027/profile.json"
TERRAIN_DIR = VISION / "images-2027/terrain-v1.0.0"
DISPLAY_MANIFEST = VISION / "images-2027/display-v1.0.0/manifest.json"
REGIONS = {
    0: ("unknown", "#777777"),
    1: ("ground_y_low", "#4caf50"),
    2: ("ground_y_high", "#8bc34a"),
    3: ("central_highland", "#03a9f4"),
    4: ("trapezoid_highland", "#00bcd4"),
    5: ("commanding_structure", "#3f51b5"),
    6: ("road_structure", "#9c27b0"),
    7: ("resource_structure", "#ff9800"),
    8: ("fortress_structure", "#795548"),
    9: ("tunnel_boundary", "#e91e63"),
    10: ("fan_frame", "#607d8b"),
    11: ("other_structure", "#f44336"),
}


def data_uri(path):
    encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def png_uri(image):
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("无法编码地图覆盖图")
    return "data:image/png;base64," + base64.b64encode(encoded).decode("ascii")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def field_xy(side, u, v):
    if side == "B":
        return v, u
    return 2800.0 - v, 1500.0 - u


def load_map_assets(side):
    profile = load_profile(PROFILE_PATH)
    side_assets = profile["sides"][side]
    directory = Path(profile["_directory"])
    map_path = directory / side_assets["image"]["file"]
    mask_path = directory / side_assets["mask"]["file"]
    points_path = directory / side_assets["points"]["file"]
    points = json.loads(points_path.read_text(encoding="utf-8"))

    terrain_manifest_path = TERRAIN_DIR / "manifest.json"
    terrain_manifest = json.loads(terrain_manifest_path.read_text(encoding="utf-8"))
    if (terrain_manifest.get("profile") != "rmuc2027-v1.0.0-terrain1"
            or terrain_manifest.get("display_manifest_sha256") != sha256(DISPLAY_MANIFEST)):
        raise ValueError("CAD 区域标签未绑定到当前 2027 地图显示资产")
    region_name = f"regions_{'red' if side == 'R' else 'blue'}_bottom.png"
    region_path = TERRAIN_DIR / region_name
    if sha256(region_path) != terrain_manifest["files"][region_name]["sha256"]:
        raise ValueError(f"地形区域标签校验失败：{region_path}")

    map_image = cv2.imread(str(map_path), cv2.IMREAD_COLOR)
    mask = cv2.imread(str(mask_path), cv2.IMREAD_COLOR)
    region_ids = cv2.imread(str(region_path), cv2.IMREAD_GRAYSCALE)
    expected_shape = (profile["image_size"][1], profile["image_size"][0])
    if (map_image is None or mask is None or region_ids is None
            or map_image.shape[:2] != expected_shape
            or mask.shape[:2] != expected_shape
            or region_ids.shape != expected_shape
            or not set(np.unique(region_ids)).issubset(REGIONS)
            or not np.isin(mask, (0, 255)).all()
            or np.any(mask[:, :, 0] != 0) or np.any(mask[:, :, 2] != 0)):
        raise ValueError("地图素材尺寸、掩码编码或区域编号不一致")

    mask_overlay = np.zeros((*expected_shape, 4), dtype=np.uint8)
    selected = mask[:, :, 1] > 0
    mask_overlay[selected] = (20, 220, 70, 115)

    region_overlay = np.zeros((*expected_shape, 4), dtype=np.uint8)
    for region_id, (_, color) in REGIONS.items():
        red, green, blue = bytes.fromhex(color[1:])
        selected = region_ids == region_id
        region_overlay[selected] = (blue, green, red, 135)

    return {
        "profile": profile,
        "binding": profile_binding(profile, side),
        "points": points,
        "map_uri": data_uri(map_path),
        "mask_uri": png_uri(mask_overlay),
        "regions_uri": png_uri(region_overlay),
        "map_image": map_image,
    }


def load_calibration(path, binding, map_shape):
    matrix_path = Path(path).resolve()
    validate_map_calibration(matrix_path, binding)
    points_path = calibration_points_path(matrix_path)
    with np.load(points_path, allow_pickle=False) as archive:
        matrices = np.asarray(archive["matrices"], dtype=np.float64)
        image_points = np.asarray(archive["image_points"], dtype=np.float64)
        map_points = np.asarray(archive["map_points"], dtype=np.float64)
        image_size = None
        if {"image_width", "image_height"}.issubset(archive.files):
            image_size = (
                int(np.asarray(archive["image_width"]).item()),
                int(np.asarray(archive["image_height"]).item()),
            )
    if (matrices.shape != (2, 3, 3) or image_points.ndim != 3
            or map_points.shape != image_points.shape or image_points.shape[0] != 2
            or image_points.shape[1] < 4 or image_points.shape[2] != 2
            or not np.isfinite(matrices).all()
            or not np.isfinite(image_points).all() or not np.isfinite(map_points).all()):
        raise ValueError("标定点 NPZ 的矩阵或点位结构无效")
    if image_size is not None and min(image_size) <= 0:
        raise ValueError("标定点 NPZ 的相机图像尺寸无效")
    if image_size is not None and (
            np.any(image_points[:, :, 0] < 0)
            or np.any(image_points[:, :, 0] >= image_size[0])
            or np.any(image_points[:, :, 1] < 0)
            or np.any(image_points[:, :, 1] >= image_size[1])):
        raise ValueError("相机图像标定点超出已记录的图像尺寸")

    errors = []
    projected_points = []
    loo_errors = []
    loo_projected_points = []
    image_coverage = []
    map_coverage = []
    for layer in range(2):
        source_points = image_points[layer].astype(np.float32)
        target_points = map_points[layer].astype(np.float32)
        projected = cv2.perspectiveTransform(
            source_points.reshape(-1, 1, 2),
            matrices[layer].astype(np.float64),
        ).reshape(-1, 2)
        residuals = np.linalg.norm(projected - target_points, axis=1)
        if (not np.isfinite(projected).all()
                or np.any(target_points[:, 0] < 0)
                or np.any(target_points[:, 0] >= map_shape[1])
                or np.any(target_points[:, 1] < 0)
                or np.any(target_points[:, 1] >= map_shape[0])
                or np.any(projected[:, 0] < 0) or np.any(projected[:, 0] >= map_shape[1])
                or np.any(projected[:, 1] < 0) or np.any(projected[:, 1] >= map_shape[0])):
            raise ValueError(f"第 {layer + 1} 层投影点落在地图边界外")
        projected_points.append(projected.tolist())
        errors.append(residuals.tolist())
        map_hull = cv2.convexHull(target_points)
        map_coverage.append(100.0 * cv2.contourArea(map_hull) / (map_shape[0] * map_shape[1]))
        if image_size is not None:
            image_hull = cv2.convexHull(image_points[layer].astype(np.float32))
            image_coverage.append(100.0 * cv2.contourArea(image_hull) / (image_size[0] * image_size[1]))
        else:
            image_coverage.append(None)

        layer_loo_errors = [None] * len(source_points)
        layer_loo_predictions = [None] * len(source_points)
        if len(source_points) >= 5:
            for held_out in range(len(source_points)):
                keep = np.arange(len(source_points)) != held_out
                try:
                    loo_matrix, _ = cv2.findHomography(source_points[keep], target_points[keep], method=0)
                except cv2.error:
                    loo_matrix = None
                if loo_matrix is None or not np.isfinite(loo_matrix).all():
                    continue
                prediction = cv2.perspectiveTransform(
                    source_points[held_out:held_out + 1].reshape(-1, 1, 2),
                    loo_matrix,
                ).reshape(2)
                if not np.isfinite(prediction).all():
                    continue
                layer_loo_predictions[held_out] = prediction.tolist()
                layer_loo_errors[held_out] = float(np.linalg.norm(prediction - target_points[held_out]))
        loo_errors.append(layer_loo_errors)
        loo_projected_points.append(layer_loo_predictions)
    return {"path": str(matrix_path), "map_points": map_points.tolist(),
            "projected_points": projected_points, "errors": errors,
            "loo_projected_points": loo_projected_points, "loo_errors": loo_errors,
            "image_coverage_percent": image_coverage, "map_coverage_percent": map_coverage}


def point_rows(side, points, calibration=None):
    rows = []
    for layer_index, layer in enumerate(points["map_points"]):
        for index, (u, v) in enumerate(layer):
            field_x, field_y = field_xy(side, u, v)
            fit_error = calibration["errors"][layer_index][index] if calibration else None
            loo_error = calibration["loo_errors"][layer_index][index] if calibration else None
            fit_text = f"{fit_error:.2f}" if fit_error is not None else "—"
            loo_text = f"{loo_error:.2f}" if loo_error is not None else "—"
            rows.append(
                f"<tr><td>L{layer_index + 1}-{index + 1}</td>"
                f"<td>({u:.1f}, {v:.1f})</td>"
                f"<td>({field_x:.1f}, {field_y:.1f})</td>"
                f"<td>{fit_text}</td><td>{loo_text}</td></tr>"
            )
    return "\n".join(rows)


def error_summary(calibration):
    if calibration is None:
        return "<p class='muted'>未加载 2027 标定矩阵。候选点可检查坐标与素材方向；当前不代表已完成外参标定。</p>"
    sections = []
    for index, layer in enumerate(calibration["errors"]):
        values = np.asarray(layer, dtype=np.float64)
        loo_values = np.asarray(
            [value for value in calibration["loo_errors"][index] if value is not None],
            dtype=np.float64,
        )
        loo_text = (
            f"留一验证 {loo_values.mean():.2f}/{np.percentile(loo_values, 95):.2f}/"
            f"{loo_values.max():.2f} 地图像素（有效 {len(loo_values)}/{len(layer)} 点）"
            if len(loo_values) else "留一验证不可用（每层至少需要 5 点）"
        )
        image_coverage = calibration["image_coverage_percent"][index]
        image_coverage_text = (
            f"相机图像点凸包覆盖 {image_coverage:.1f}%"
            if image_coverage is not None else "相机图像覆盖率未记录"
        )
        map_coverage = calibration["map_coverage_percent"][index]
        sections.append(
            f"<li>第 {index + 1} 层：拟合残差均值/P95/最大值 "
            f"{values.mean():.2f}/{np.percentile(values, 95):.2f}/{values.max():.2f} 地图像素；"
            f"{loo_text}；{image_coverage_text}；地图点凸包覆盖 {map_coverage:.1f}%。</li>"
        )
    return ("<p>拟合残差使用参与求解的点；留一验证每次留出一个点重新拟合，再预测该点。"
            "两项都不是独立现场精度验收，覆盖率只描述点位分布，不设未核实的通过阈值。</p><ul>"
            + "".join(sections) + "</ul>")


def region_legend():
    entries = []
    for region_id, (name, color) in REGIONS.items():
        entries.append(
            f"<span><i style='background:{color}'></i>{region_id} {html.escape(name)}</span>"
        )
    return "\n".join(entries)


def make_report(assets, calibration, output):
    profile = assets["profile"]
    side = assets["binding"]["side"]
    map_height, map_width = assets["map_image"].shape[:2]
    projections = calibration["projected_points"] if calibration else [[], []]
    loo_projections = calibration["loo_projected_points"] if calibration else [[], []]
    report_points = {"map_points": calibration["map_points"]} if calibration else assets["points"]
    point_data = json.dumps({
        "layers": report_points["map_points"],
        "projections": projections,
        "looProjections": loo_projections,
    }, ensure_ascii=False)
    calibration_line = (
        f"矩阵：{html.escape(calibration['path'])}" if calibration else "当前没有 2027 外参矩阵"
    )
    title_side = "红方" if side == "R" else "蓝方"
    summary = error_summary(calibration)
    rows = point_rows(side, report_points, calibration)
    points_heading = "本次标定点与红蓝坐标换算" if calibration else "候选点与红蓝坐标换算"
    report = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>2027 {title_side}地图检查</title>
<style>
body{{font:15px/1.55 system-ui,sans-serif;margin:0;background:#10151c;color:#e7edf4}}main{{max-width:1440px;margin:auto;padding:24px}}
h1,h2{{margin:0 0 12px}}.layout{{display:grid;grid-template-columns:minmax(320px,620px) minmax(320px,1fr);gap:24px;align-items:start}}
.panel{{background:#1b2430;border:1px solid #2c3b4b;border-radius:12px;padding:16px;margin-bottom:16px}}
canvas{{display:block;width:auto;max-width:100%;max-height:78vh;margin:auto;border:1px solid #9aa8b5;background:#222}}
select{{font:inherit;padding:8px;background:#10151c;color:#e7edf4;border:1px solid #526578;border-radius:6px}}
table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}th,td{{padding:6px 8px;border-bottom:1px solid #354453;text-align:left}}
.legend{{display:flex;flex-wrap:wrap;gap:8px 14px}}.legend span{{white-space:nowrap}}.legend i{{display:inline-block;width:12px;height:12px;margin-right:5px;border-radius:2px}}
.muted{{color:#a8b6c5}}code{{overflow-wrap:anywhere}}.notice{{color:#ffd58a}}@media(max-width:850px){{.layout{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>2027 {title_side}地图检查</h1>
<p class="muted">只读离线报告 · 档案 <code>{html.escape(profile['id'])}</code> · 坐标系 <code>{html.escape(profile['coordinate_system'])}</code> · 图像 {map_width}×{map_height}</p>
<div class="layout"><section class="panel">
<label for="view">地图视图 </label><select id="view"><option value="map">底图与标定点</option><option value="mask">两层选择掩码</option><option value="regions">CAD 区域标签</option></select>
<canvas id="map" width="{map_width}" height="{map_height}"></canvas>
<p class="muted">外框表示地图显示图边界；网格每 250 cm。第一层为黄色，第二层为青色。紫红线/圆为拟合残差；橙色虚线/方块为留一预测残差。</p>
</section><section>
<div class="panel"><h2>标定状态</h2><p>{html.escape(calibration_line)}</p>{summary}
<p class="notice">图纸坐标、CAD 区域和当前参考坐标尚未通过现场测量验证；拟合残差不是独立误差。</p></div>
<div class="panel"><h2>{points_heading}</h2>
<p class="muted">地图像素 (u,v) → 参考场地厘米 (X,Y)：{'(v,u)' if side == 'B' else '(2800−v,1500−u)'}。此换算沿用当前参考图公式，不代表裁判坐标已验收。</p>
<table><thead><tr><th>点</th><th>标定地图 (u,v) px</th><th>参考 (X,Y) cm</th><th>拟合残差 px</th><th>留一误差 px</th></tr></thead><tbody>{rows}</tbody></table></div>
<div class="panel"><h2>地形区域编号</h2><div class="legend">{region_legend()}</div>
<p class="muted">区域来自 CAD 顶视分类，不等同于可通行区、规则禁区或相机遮挡区。</p></div>
<div class="panel"><h2>资产校验</h2><p>地图：<code>{assets['binding']['map_sha256']}</code></p>
<p>掩码：<code>{assets['binding']['mask_sha256']}</code></p><p>候选点：<code>{assets['binding']['points_sha256']}</code></p>
<p>地图档案／矩阵哈希绑定：{('已校验' if calibration else '未提供')}</p></div>
</section></div></main>
<script>
const mapSource={json.dumps(assets['map_uri'])};
const maskSource={json.dumps(assets['mask_uri'])};
const regionsSource={json.dumps(assets['regions_uri'])};
const points={point_data};
const side={json.dumps(side)};
const canvas=document.getElementById('map'),ctx=canvas.getContext('2d');
const images={{}};
function loadImage(name,src){{return new Promise((resolve,reject)=>{{const image=new Image();image.onload=()=>{{images[name]=image;resolve()}};image.onerror=reject;image.src=src}})}}
function draw(){{
  const view=document.getElementById('view').value;
  ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(images.map,0,0);
  if(view==='mask'||view==='regions'){{ctx.drawImage(images[view],0,0)}}
  ctx.save();ctx.strokeStyle='rgba(255,255,255,.43)';ctx.fillStyle='white';ctx.lineWidth=2;ctx.font='24px sans-serif';
  for(let u=0;u<=1500;u+=250){{ctx.beginPath();ctx.moveTo(u,0);ctx.lineTo(u,2800);ctx.stroke();const y=side==='B'?u:1500-u;ctx.fillText('Y='+y,Math.min(u+5,1410),28)}}
  for(let v=0;v<=2800;v+=250){{ctx.beginPath();ctx.moveTo(0,v);ctx.lineTo(1500,v);ctx.stroke();const x=side==='B'?v:2800-v;ctx.fillText('X='+x,5,Math.max(25,v-5))}}
  ctx.strokeStyle='#ffdf8a';ctx.lineWidth=8;ctx.strokeRect(4,4,canvas.width-8,canvas.height-8);ctx.restore();
  const colors=['#ffdc3b','#2ddbf2'];
  for(let layer=0;layer<2;layer++){{
    const pts=points.layers[layer];
    for(let i=0;i<pts.length;i++){{const [u,v]=pts[i];
      if(points.projections[layer].length){{const [pu,pv]=points.projections[layer][i];ctx.strokeStyle='#ff4f9a';ctx.lineWidth=5;ctx.beginPath();ctx.moveTo(u,v);ctx.lineTo(pu,pv);ctx.stroke();ctx.fillStyle='#ff4f9a';ctx.beginPath();ctx.arc(pu,pv,12,0,Math.PI*2);ctx.fill()}}
      const loo=points.looProjections[layer][i];if(loo){{const [lu,lv]=loo;ctx.save();ctx.strokeStyle='#ffad42';ctx.lineWidth=4;ctx.setLineDash([10,8]);ctx.beginPath();ctx.moveTo(u,v);ctx.lineTo(lu,lv);ctx.stroke();ctx.setLineDash([]);ctx.fillStyle='#ffad42';ctx.fillRect(lu-10,lv-10,20,20);ctx.restore()}}
      ctx.fillStyle=colors[layer];ctx.strokeStyle='#15202a';ctx.lineWidth=5;ctx.beginPath();ctx.arc(u,v,15,0,Math.PI*2);ctx.fill();ctx.stroke();
      ctx.font='bold 25px sans-serif';ctx.lineWidth=5;ctx.strokeStyle='#15202a';ctx.strokeText(`L${{layer+1}}-${{i+1}}`,u+18,v-12);ctx.fillStyle='white';ctx.fillText(`L${{layer+1}}-${{i+1}}`,u+18,v-12);
    }}
  }}
}}
Promise.all([loadImage('map',mapSource),loadImage('mask',maskSource),loadImage('regions',regionsSource)]).then(draw);
document.getElementById('view').addEventListener('change',draw);
</script></body></html>"""
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", choices=("R", "B"), required=True, help="报告阵营")
    parser.add_argument("--calibration", type=Path,
                        help="可选的 2027 calibration-2027/{red,blue}.npy")
    parser.add_argument("--output", type=Path, default=Path("map2027-check.html"),
                        help="自包含 HTML 报告路径")
    args = parser.parse_args()

    try:
        assets = load_map_assets(args.side)
        calibration = (load_calibration(args.calibration, assets["binding"],
                                        assets["map_image"].shape)
                       if args.calibration else None)
        output = make_report(assets, calibration, args.output)
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    print(f"已生成 {args.side} 方 2027 地图检查页：{output}")
    if calibration is None:
        print("未提供 2027 标定矩阵；仅检查候选点、资产、区域标签与坐标换算。")
    else:
        print(f"拟合点残差：{calibration['path']}")


if __name__ == "__main__":
    main()
