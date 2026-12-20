# 2027 地图资源索引

本页说明地图资产的用途、制作来源与运行入口。目录保留现有路径，避免影响标定、视觉、Dashboard 和生成工具中的资源引用。

## 当前运行档案

- 档案：`radio/apps/match_rx/web/assets/map2027/profile.json`
- 档案 ID：`rmuc2027-v1.0.0-display1-two-layer5`
- 运行入口：`vision/map_runtime.yaml` 引用上述档案；`vision/map_assets.py` 校验资源哈希并为标定、比赛和 Dashboard 提供同一套地图绑定。
- 坐标范围：参考场地 `2800 × 1500 cm`；红蓝竖图为 `1500 × 2800 px`。
- 物理状态：档案中的 `physical_validation` 为 `false`。当前图纸坐标与软件方向已核对，现场边界、相机外参和投影精度仍待实场验收。

运行档案目录是标定与比赛实际读取的封存包，包含红蓝显示图、两层掩码、点集和横向地图。改动地图时应先更新对应制作资产，再同步封存包和 `profile.json` 的 SHA-256；不要只改运行副本。

## 资产目录

| 路径 | 内容 | 使用方式 |
|---|---|---|
| `rmuc2027-v1.0.0-overhead.jpg` | 规则手册图 4-1 提取的原始俯视渲染图，981×559 px | 外观参考；不能直接作为按场地尺寸标定的地图 |
| `cad-v1.0.0/` | STEP 派生的 CAD 正交图、部件清单、顶面高度数据和清单 | 几何及部件参考；不是相机标定结果或可通行区域图 |
| `display-v1.0.0/` | 与 CAD 画布配准的地胶底图、红蓝方向图、SVG、配准记录和清单 | 当前运行档案显示图的制作源 |
| `terrain-v1.0.0/` | 12 类 CAD 区域、坡面与结构审阅标签和预览 | 离线地形审阅；类别图不直接作为运行时两层掩码 |
| `two-layer-v1.0.0/` | 黑绿掩码、地胶叠加、新旧对照和局部检查图 | 当前运行时两层选层掩码的制作源；黑色选第一层，绿色选第二层 |
| `../../radio/apps/match_rx/web/assets/map2027/` | `profile.json` 与所需运行资产的封存副本 | 标定、比赛与 Dashboard 共用的运行包 |
| `../../docs/2027-adaptation/map2027-selected-points-v1/` | 红蓝两侧各两层六点、点位依据与审阅示意图 | 点集权威记录；运行包内 `points_R.json` / `points_B.json` 是对应副本 |

## 来源关系

```text
规则手册图 4-1 ─┐
                 ├─> display-v1.0.0 ───────────────┐
官方 STEP ─> cad-v1.0.0 ─> terrain-v1.0.0          ├─> assets/map2027/ + profile.json ─> 运行
                         └> two-layer-v1.0.0 ─────┤
点位说明与候选点 ──────────────────────────────────┘
```

CAD、显示图、地形审阅和两层掩码分别维护自己的版本清单。运行档案将当前使用的显示图、掩码、点集和坐标信息绑定，并记录每个部署文件的 SHA-256。三方向图片的坐标关系和来源细节见各目录 `manifest.json` 及 [地图资产处理记录](../../docs/2027-adaptation/map2027_asset_processing.md)。

## 使用约定

- 标定和比赛通过 `vision/map_runtime.yaml` 选择运行档案；Dashboard 从同一 `assets/map2027/` 目录读取素材。
- 运行时 `map_mask27.png` 对应蓝方在下，`map_mask27_red.png` 对应红方在下。仅用纯黑绿掩码做两层选层。
- `regions_*.png`、`ramp_candidates_*.png`、`surface_review.png`、`overlay_blue.png`、`comparison.png` 和局部检查图用于审阅，不填入运行时掩码路径。
- `cad-v1.0.0/top_surface.npz` 描述 CAD 顶层表面，包含屋顶等结构，不能直接解释为机器人可通行地面。
- 更新底图、掩码或点集后，应同步运行包、档案哈希和标定绑定；资产变化后需重新核对标定矩阵。不要把候选点或合成机位结果当作现场标定。

## 生成与记录

- CAD 转换：`python3 tool/map_processing/assets/export_2027_map.py`，依赖 STEP 源文件和 CAD 处理依赖。
- 地胶显示图：`./tool/map_processing/assets/start.sh display`。
- 地形审阅资产：`./tool/map_processing/assets/start.sh terrain`；说明见 [地形候选分区记录](../../docs/2027-adaptation/map2027_terrain_regions.md)。
- 两层掩码：`./tool/map_processing/assets/start.sh mask`；说明见 [两层掩码说明](../../docs/2027-adaptation/map2027_two_layer_mask.md)。
- CAD 与显示图坐标、来源和配准：见 [地图资产处理记录](../../docs/2027-adaptation/map2027_asset_processing.md)。
- 点位候选和说明：见 [红蓝标定点说明](../../docs/2027-adaptation/map2027_calibration_points.md) 与 [运行档案接入说明](../../docs/2027-adaptation/map2027_runtime_integration.md)。

原始 STEP 来源、版本与 SHA-256 记录在 [STEP 初检记录](../../docs/2027-adaptation/map2027_step_intake.md)。当前工作区提供的 `docs/UTF-8__RMUC2027_V1.0.0.stp` 是本地输入文件，未纳入本次资源整理提交；需要从原始 CAD 重建时，应另行保管该源文件及所需处理依赖。

2026-11-26 资源核对：运行档案引用的 7 个文件（横向地图、红蓝显示图、红蓝掩码、红蓝点集）与各制作目录/点位归档副本的 SHA-256 一致；没有移动或改写地图数据。本次整理只更新资源索引，不代表现场几何或标定验收。
