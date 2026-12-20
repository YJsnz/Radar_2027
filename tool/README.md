# 开发工具

## 目录索引

代码按可独立启动的工具分目录；每个目录有自己的 `README.md` 和 `start.sh`。忽略的大模型、棋盘数据和离线结果统一保留在 `tool/data/`，整理代码不会移动或重写这些本机资产。

| 工具 | 目录 | 用途 |
|---|---|---|
| 自适应装甲模拟 | [`simulator/`](simulator/README.md) | ROS/Qt 命中事件演示 |
| 相机内参标定 | [`calibration/intrinsics/`](calibration/intrinsics/README.md) | MindVision 采样和 K/D 解算 |
| 双层地图选点 | [`calibration/map_points/`](calibration/map_points/README.md) | 双层地图候选点 |
| STEP 三维地标配对 | [`calibration/landmarks/`](calibration/landmarks/README.md) | CAD 点与图像像素配对 |
| 地图资产处理 | [`map_processing/assets/`](map_processing/assets/README.md) | CAD、地形、掩码和显示图 |
| 雷达专用网格 | [`map_processing/mesh/`](map_processing/mesh/README.md) | 网格减负、PLY 导出、基准 |
| CAD 合成投影 | [`../experiments/projection/cad/`](../experiments/projection/cad/README.md) | 虚拟图像与投影模型对照 |
| PnP 地形求交 | [`pnp/`](pnp/README.md) | 合成验证与射线求交 API |
| 地图检查报告 | [`map_processing/check/`](map_processing/check/README.md) | 离线地图/标定审阅页 |
| 模型导出 | [`model_export/`](model_export/README.md) | YOLOv5 导出、静态和动态 TensorRT 引擎 |

## 实验文件管理

- 一次性检查放在系统临时目录。需要反复验证的行为写入对应模块的测试目录。
- 网格重建和投影对照使用独立的输出目录，按实验日期和用途命名。保留原始输入、独立测量、配套清单和报告引用的图片。比较文件内容和路径引用后再清理副本。
- 当前网格基准读取 `tool/data/map2027/radar-lite-v1-verified/`，第三版过滤工具读取 `radar-lite-v2-delivery/`。PnP 运行时还需要完整的 `field.glb`。这些本机输入与 `tool/data/intrinsics/` 下的相机档案均不随 Git 分发。

## 2027 地图双层选点

运行 `./tool/calibration/map_points/start.sh`，依赖系统 Python 3 和 PyQt5。默认显示带地胶的 2027 V1.0.0 蓝方在下地图；可用 `--side R` 从红方在下开始，也可在窗口内切换。

1. 选择第一层（黄色）或第二层（青色），左键点击地图添加点，按添加顺序编号，不限制数量。
2. 拖动圆点调整位置；滚轮、加减按钮或缩放百分比输入框均可调整地图大小，拖动地图空白处平移。默认地图随窗口大小自动适应；手动缩放后保留设定比例，点击“适应窗口”恢复自动适应。拖动左右分隔条调整操作区与地图区宽度。
3. 选中圆点后按 Delete 或点击“删除选中点”，也可撤销当前层的末点。
4. 点击“保存 JSON…”选择保存位置，默认 `tool/data/map2027_points_B.json` 或 `map2027_points_R.json`。红蓝视角的点集在窗口内分别保留，**需要分别保存**；关闭时提示未保存修改。

JSON 的 `map_points[0]`、`map_points[1]` 分别是两层的 `[x, y]` 数组。坐标始终为 **1500×2800 原图像素**，左上角为原点，X 向右、Y 向下，不受窗口缩放影响；同时记录地图路径、版本、方向和 SHA-256。当前工具仅新建并保存点位，不加载旧 JSON，不求解标定矩阵，不接入主流程或修改运行配置。默认数据目录已被 Git 忽略。

界面启用 Qt 高分屏缩放，初始窗口限制在屏幕可用范围内，操作区按字体所需宽度布局；小窗口可滚动操作区访问全部按钮。缩放百分比以 Qt 逻辑像素计，100% 表示一个地图像素对应一个逻辑像素。

验证（2026-11-13）：离屏 Qt 操作验证了点击添加、两层切换、选中不重复添加、缩放后的原图坐标、移动越界限制、删除、红蓝点集独立保留和 JSON 保存；界面截图已检查。此工具不代表真实相机标定或现场精度验收完成。

分辨率适配验证（2026-11-13）：在离屏 Qt 的 1×、2× 缩放下，分别检查 640×480、1024×640、1920×1080、3840×2160 逻辑窗口；确认地图自动适应完整可用区域、操作区无横向裁切、手动比例在窗口调整后保留、分隔条生效、拖点跟随鼠标且保存仍使用原图坐标。已检查截图，尚未在用户实际多屏桌面上复验。

## 2027 地图检查报告

从仓库根目录运行：

```bash
./tool/map_processing/check/start.sh --side B --output /tmp/map2027-blue.html
./tool/map_processing/check/start.sh --side R --output /tmp/map2027-red.html
```

报告会校验共享地图档案、底图、两层 mask 和点集，显示标定候选点、250 cm 参考网格、地图边界、两层 mask、CAD 地形区域编号及该侧像素到参考场地坐标的换算。HTML 内嵌素材，保存后可离线打开。区域类别用于 CAD 几何审阅，不代表可通行区、规则禁区或相机遮挡区。

有符合当前地图档案的两层外参矩阵时，可追加 `--calibration vision/calibration-2027/blue.npy`（红方使用 `red.npy`）。工具会校验矩阵与 `_points.npz` 的地图绑定和哈希，并使用 NPZ 中本次实际标定地图点展示拟合残差向量。报告列出每层拟合残差均值/P95/最大值、逐点留一误差及相机图像点/地图点凸包覆盖率；留一误差通过每次留出一个点、用其余点重拟合后计算。覆盖率用于审阅点位分布，不设置未经现场验证的通过阈值。拟合和留一误差都不是独立现场精度验收。当前无真实 2027 外参矩阵时，报告只显示候选点和素材状态，不虚构残差。

2026-11-21 已生成红、蓝两侧离线报告，检查档案哈希、图像尺寸、候选点、区域标签和各侧坐标换算；没有可用于真实残差核验的 2027 矩阵，也未做现场坐标精度验收。2026-11-26 扩展了矩阵报告的留一误差和点位覆盖诊断；真实矩阵路径仍待现场标定后验收。

## 2027 CAD 合成投影与软件验证

从仓库根目录运行：

```bash
./experiments/projection/cad/start.sh render
```

默认同时生成红、蓝两侧虚拟视角；可用 `--side B` 或 `--side R` 单独运行。工具从 `docs/UTF-8__RMUC2027_V1.0.0.stp` 开始，校验源文件 SHA-256 和网格缓存 `geometry.json` 的来源绑定，再使用由该 STEP 转出的 `field.glb` 网格缓存渲染。场地几何、部件颜色都取自 STEP；不再叠加手册渲染图或其他地胶贴图。预览关闭方向光照，并对暗部做显示抬升，避免深色材质和黑背景融在一起；这些显示处理不修改 STEP，也不模拟真实相机响应。

工具读取 `vision/intrinsic_runtime.yaml` 当前指向的 K/D 和红蓝两侧 2027 候选点，生成畸变图、共享去畸变链路输出图、两层单应映射图及 `report.json`，检查资产绑定、畸变点反算、生产 `BoundCameraIntrinsics.apply()` remap、CAD 到红蓝地图坐标转换，以及 `findHomography` / `perspectiveTransform` 和留一点残差计算。输出位于被 Git 忽略的 `tool/data/cad_synthetic_projection/`。

STEP 中的深色地胶保留为深灰；视野外背景改为中性浅灰。图中深色区域来自 STEP 自身 CAD 材质，不是投影阴影；关闭光照和抬升暗部后，轮廓、白色标线与标定点更容易辨认。

虚拟位姿由 [cad_synthetic_camera_2027.yaml](../experiments/projection/cad/cad_synthetic_camera_2027.yaml) 指定，并强制 `synthetic_only: true`。它不是相机实际安装位置；当前 K/D 仍是待独立几何核验的候选。报告中的合成留一点残差只用于看软件与两层模型的行为，不能当成现场误差或比赛矩阵；生成的合成位姿和单应矩阵不得复制到运行配置。

验证（2026-11-21）：使用 VTK 相机视角角度和窗口中心匹配 K/D 候选；红、蓝各 12 个 CAD 点全部投影在图像内，VTK 实际渲染点与 OpenCV 投影最大差 3.62 px。CAD→地图公式最大偏差小于 0.001 px；OpenCV 畸变点反算和生产 remap 均通过。去畸变误差及各层留一点残差写入报告；较大的 L2 数值属于虚拟机位和候选点非共面条件下的模型诊断，不能解释为现场精度。图像由核验过的 STEP 源及其颜色缓存生成，真实相机/场地验证仍未完成。

### 2027 PnP 位姿到地形求交

`tool/pnp/pnp_terrain_projector.py` 将像素点按 OpenCV 的 `K/D` 还原为相机射线，用 PnP 的 `R/t` 变换到 CAD 坐标，与完整 2027 `field.glb` 的第一可见三角面求交，再输出 CAD XYZ 毫米、场地 XY 厘米和阵营地图像素 `[u, v]`。`R/t` 约定为 `X_camera = R * X_CAD + t`，其中 `t` 为 CAD 毫米。

像素输入必须与内参图像域匹配：原始畸变图传原始 `K/D`；已 remap 图传 remap 输出 `K` 和零畸变系数。蓝方地图坐标为 `[field_y_cm, field_x_cm]`，红方为 `[1500-field_y_cm, 2800-field_x_cm]`，保留浮点像素，不裁剪越界结果。

默认 `candidate_only=False` 返回几何首交点。设为 `True` 时仅接受地形标签 1～8 且首交三角面坡度小于 35°的候选；检查在首交后执行，遇到墙/结构会拒绝，不会穿过它寻找后方地面。这些标签和坡度阈值只是审阅候选，不证明可通行，也不是官方门槛。返回结果包含部件、区域、坡度、交点距离和无效原因。

调用方式：

```python
from tool.pnp.pnp_terrain_projector import build_default_projector

projector = build_default_projector()  # 建立一次，后续帧复用
results = projector.project_pixels(
    pixels_xy, K, D, R, t, side="B", image_size_px=(1280, 1024),
    candidate_only=True,
)
# results[i] 中有效地图点为 map_uv_px；CAD交点为 cad_xyz_mm。
```

完整网格和候选标签必须先存在本机资产缓存中：`tool/data/map2027/field.glb`、`vision/images-2027/cad-v1.0.0/` 与 `vision/images-2027/terrain-v1.0.0/`。工具校验网格、CAD 清单和部件区域标签哈希；全模型保留减负版本删除的部件用于遮挡求交。场景只需初始化一次并复用。

### 2027 STEP 三维地标拾取与图像配对

启动独立窗口：

```bash
./tool/calibration/landmarks/start.sh
```

窗口默认读取版本清单绑定的 `tool/data/map2027/radar-lite-v3/radar-review.glb`，以 CAD XYZ 毫米显示。模型上按住 Shift 并左键拾取三角面交点；填写稳定可辨认的特征描述，并指定“拟合点”或“独立检查点”。载入照片后，选择对应地标并点“为选中地标配图像点”，再在照片中点击同一特征；图片可缩放和平移。JSON 保存模型/清单/STEP 来源哈希、部件路径、CAD XYZ、图像像素、照片来源角色和点用途。

没有 2027 实拍时可只保存三维地标。也可载入旧赛季图演练交互，但来源会标为演练，不能当作 2027 对应点。工具不求解 PnP，不校准特征，也不宣称现场精度；网格表面点击继承当前离散模型精度，需人工确认地标唯一、固定、可见且可重复定位。实际图像配对和相机内参核验后，才能进入 PnP 求解与独立检查。

本机运行条件：Python、PyQt5、VTK、NumPy；启动脚本优先使用 `vision/.venv/`。输出路径默认在被 Git 忽略的 `tool/data/map2027/`，请通过保存对话框确认实际文件位置。

### 2027 PnP 求解与比赛投影接入

双层掩码方案不使用 PnP 位姿文件。三维 PnP 方案中，“标定”读取地标配对 JSON 和内参会话来生成当前阵营的位姿文件；只有“比赛”启动时才要求该阵营对应的位姿文件。生成文件位于被 Git 忽略的 `tool/data/`，属于本机标定产物，不会随代码提交；红蓝两侧需分别生成。

启动台“标定策略”选择“三维 PnP”后：

1. 选择已保存的地标配对 JSON 和内参采集会话，点击“标定”。
2. 工具按 `role=fit` 的点执行 `solvePnPRansac` 与 LM 精化，用 `role=check` 点独立计算重投影误差；输出每个点的重投影叠加图和阵营专用位姿 JSON。
3. 可以勾选“求交验证”，加载完整场地网格，用图像像素、K/D、R/t 求首个可见三角面的交点，并保存阵营地图叠加图与逐点 JSON 结果。
4. “比赛”入口按阵营加载位姿文件，检查图像尺寸、模型与 CAD 清单哈希后，将视觉锚点接入同一地形首交 API。无网格交点的检测不会作为有效位置进入滤波。

位姿默认保存到 `tool/data/map2027/pnp-pose-{side}.json`。当前演练配对是 `2026_rehearsal`、未审核，且内参来源图像为 1280×1024、配对照片为 2440×1613；按尺寸缩放 K 和 RANSAC 失败后全点拟合，只能用于图像/视频测试。配对点若来自共享去畸变/remap 后的帧，要勾选对应像素域选项，此时求解器使用同一输出 K 和零 D；运行时会拒绝像素域不一致的位姿。生成的测试位姿在实时相机模式会被拒绝，且测试专用位姿不会开启裁判串口或 ROS 遥测。完整网格射线初始化实测峰值 RSS 约 1.43 GiB，首交阶段约 10 秒；需要为启动进程留出内存。

等价命令行示例：

```bash
./tool/pnp/start.sh solve \
  --pairs tool/data/map2027/step-landmarks-v1.json \
  --intrinsics-session tool/data/intrinsics/20261119T092303Z-c2e877ea \
  --output 'tool/data/map2027/pnp-pose-{side}.json' \
  --side B --allow-intrinsics-resize --allow-test-fallback --raycast
```

研发演练结果（2026-12-13）：使用本地候选 K/D 和旧赛季照片，缩放因子为 X=1.90625、Y=1.57520；RANSAC 未达到6个内点门槛，测试模式才使用9个拟合点回退，拟合 RMS 64.07 px；4 个检查点 RMS 52.24 px。配对像素中 11/13 条射线命中有效地图范围；但首交点相对配对 CAD 点的三维偏差 RMS 约10.57 m，说明本组点、图片和内参不匹配。该结果只证明数据能完成求解、首交与地图坐标计算，不证明位姿准确或可定位实际机器人。叠加图、逐点报告与生成位姿在本机忽略目录中，不随 Git 提交。

端到端合成检查：

```bash
./tool/pnp/start.sh validate \
  --samples-per-region 40 \
  --output tool/data/map2027/pnp-terrain-projection.json
```

脚本需要本机保存的40张棋盘采集会话 `tool/data/intrinsics/20261119T092303Z-c2e877ea/`。检查用8个合成地标求PnP并注入1个错配，再将原始畸变像素和对应去畸变像素分别投到完整网格。每侧200个网格三角面样本；可见自身首交点时CAD位置误差P95约0.0041～0.0046 mm，地图误差P95小于0.00045 px；结构遮挡、非候选首交和画面外样本单独统计。该测试与报告使用同一CAD、内参和虚拟位姿，不代表现场误差。完整模型射线基准进程峰值约1.22 GiB；该工具当前用于离线校准验证，没有接入比赛主循环。

### 投影模型离线对照

从仓库根目录运行：

```bash
./experiments/projection/cad/start.sh compare
```

工具对红、蓝两侧各从 CAD 顶面栅格抽取 8 类几何区域、每类默认 240 个样本，在虚拟相机视角中将已知 CAD XYZ 投影到图像。它逐点检查当前 STEP 网格的首个交点，只对图像内且网格首交点与样本相差不超过 50 mm 的可见点计分。比较四种结果：12 个锚点拟合的单张单应、第一层单应、按当前两层 mask 选层的两张单应，以及 CAD 网格首交点转换出的地图位置。

可用 `--side B` / `--side R` 单独运行、`--samples-per-region` 调整采样数；输入 STEP、CAD/地形/显示清单、共享地图 mask、点集和虚拟机位均做版本或哈希校验。默认输出在 Git 忽略的 `tool/data/cad_synthetic_projection/model_comparison/`：`report.json` 保存汇总与来源哈希，CSV 保留逐点坐标和误差，PNG 在地图上显示当前两层模型误差。map pixels 与厘米仅在本参考图名义尺度上近似对应。

2026-11-21 离线验证：红蓝两侧各生成 1,920 个样本，分别有 874/876 个在虚拟视角内可见并参与统计。当前两层方案的地图误差均值/P95/max 为蓝方 63.15/264.45/370.69、红方 69.72/269.89/362.79；网格首交点参考为蓝方 2.49/4.69/5.00、红方 2.45/4.70/4.99。网格首交点的约 5 px 偏差主要受 1 cm 顶面栅格与网格采样影响。数值只对配置的虚拟相机位姿有效；地形标签包括结构部件，不表示可通行性，射线实现也不是比赛运行代码。

## 迈德威视内参标定

运行 `./tool/calibration/intrinsics/start.sh`。所有采集/棋盘参数在 [intrinsic_calibration.yaml](calibration/intrinsics/intrinsic_calibration.yaml) 填写，棋盘格行列数和实测方格边长默认留空；标定报告导出后，比赛与地图标定的统一去畸变配置见 [内参运行时接入说明](../docs/2027-adaptation/intrinsic_runtime_integration.md)，工具输出与边界见 [内参标定说明](calibration/intrinsics/INTRINSIC_CALIBRATION.md)。

## Qt 装甲命中模拟器

在 Qt 页面构造命中信息，经现有 ROS 事件话题发送给雷达融合节点，由雷达站计算统计、建议圆心与半径。Qt 和比赛接收台只展示回传结果。

### 启动

先更新并重启雷达站主程序/融合节点，让本次新增的模拟会话结束接口生效。需要现有 `rm_radar_integration` 节点正在运行，装甲会话空闲；网页显示还需要 Dashboard。模拟工具本身不启动相机、SDR 或裁判串口。

在仓库根目录执行：

```bash
./tool/simulator/start.sh
```

与雷达站使用非默认 ROS 域时，例如双方均使用 199：

```bash
./tool/simulator/start.sh --domain-id 199
```

脚本加载 `/opt/ros/humble`，使用系统 Python 3 和仓库源码；依赖项目已有的 PyQt5、rclpy、NumPy。它会为 PyQt5 设置自己的插件目录，不导入 OpenCV。工具不会更改 ROS 域以外的系统设置或安装依赖。

“开始模拟”仅在收到新鲜状态、发现唯一融合状态发布者且雷达站未绑定其他装甲会话时可用。若未就绪，检查主程序是否已启动、两端 ROS_DOMAIN_ID 是否一致，以及旧模拟是否已经结束；不需要用模拟裁判包欺骗比赛阶段。

### 操作

1. 设置己方、固定居中/算法选点、模拟检测面的毫米宽高。默认 100×100 mm 仅为示例，不是官方尺寸或实体标定。
2. 点击“开始模拟”。工具发送唯一会话，收到雷达站接纳回报后，再应用临时预览配置；自动请求关闭、实体几何未确认、规则边界未确认，不保存配置文件。
3. 选择命中方向：**来袭命中**指对方击中己方，用于圆心选点；**己方攻击命中**用于累计己方命中数与规则统计。填写 X/Y，或点击装甲图选择待发送的命中位置；再点“发送单发命中”。橙色十字是待发送命中位置，不能手选算法圆心。
4. “单发对应发射数”默认为 5，即该方向模拟实际发射 5 发，其中本次有 1 发命中。未命中的其余发射仍计入分母，不是裁判允许发弹量。工具每 0.5 秒发布最新累计发射统计/心跳；热点示例固定使用每次命中对应 5 发的分母。
5. 点击“发送热点示例（含历史样本）”，发送己方攻击 40 发、来袭 100 发，分别累计模拟发射 200/500 发；热点以当前 X/Y 为中心，散布由输入框指定。示例明确包含历史训练与近期验证样本，因此无需等满 30 秒即可看到算法圆。每次事件序号唯一，不将同点重复命中误当重复包。
6. 查看 Qt 的红色来袭点、蓝色虚线建议圆、远端已接收计数和等待原因；也可打开雷达站的 `/#armor`。网页模拟期间展示 Qt 临时配置，并禁用网页配置保存；结束后恢复正常操作。
7. 点击“结束模拟并恢复配置”，或正常关闭窗口。工具先等待自己的模拟会话被清空，再恢复开始前的运行配置；支持重复开始新会话。配置文件全程不改写。

单发/少量同点命中可能因样本不足或散布为零无法估计半径，这是现有算法的正常等待状态。工具不通过伪造半径或替换算法结果强行画圆。历史样本会随时间退出预测窗口，长时间演示时可再发示例或继续发送命中。

### 通信与边界

| 通道 | 方向 | 内容 |
|---|---|---|
| `/rm_radar_algorithm/armor_events` | Qt → 雷达站 | 原有 v1 内部 session/hit/shots，新增 end_session。 |
| `/rm_radar_algorithm/adaptive_armor_config` | Qt → 雷达站 | 原有 v1 配置；只用于临时预览及恢复。 |
| `/rm_radar_algorithm/adaptive_armor` | 雷达站 → Qt / Dashboard | 统计、点、建议圆、门控原因、错误；Qt 不独立计算圆。 |

来源固定为 `qt-armor-simulator`，会话 origin 固定 synthetic，坐标为左下角原点、向右 X、向上 Y 的非负整数毫米。所有点按每发等权计算；示例伤害不代表混合弹种的真实伤害。

新增 end_session 必须匹配当前比赛 ID、来源、schema、坐标系和时间，并且当前会话只能为 synthetic/replay、没有未核对请求。它不能清空 live 会话。录制保留原始事件和配置；离线回放将 origin 标成 replay，也能重放模拟结束事件。

工具不发布 `/rm_radar_algorithm/radar_cmd` 或裁判状态，不构造 0x0121/0x020E 帧；synthetic 输入也不能越过现有发令门控。来源名称用于区分预览流程，不是 ROS 身份认证。

若进程被强制杀死或关闭时雷达站已经不可达，无法确认结束和恢复。此时需核对并重启融合节点以清除遗留模拟会话、重新加载磁盘配置；不要把预览数据作为真实比赛输入。正常结束有确认流程，不依赖向真实裁判状态话题注入假包。

### 验证

2026-11-10 使用隔离 ROS 域、临时配置、真实融合节点、Dashboard 及离屏 Qt 按钮验证了接纳、单发/示例发送、统计/圆回传、固定居中、结束恢复、再次开始和正常关闭；原配置文件保持不变，裁判请求话题收到 0 条请求。包含模型、会话清理与联动的 16 项工具测试通过。

浏览器在隔离域 199、端口 8766 上核对网页显示 100 个来袭点和 1 个算法圆：建议中心约 (18,81) mm、半径 11.1 mm，保留“等待裁判状态”，未显示虚构的裁判生效圆；控制台无错误。上述均为合成演示，不是官方受击接口或实机加固联调验收。

## 雷达场地模型减负

2027三维地标PnP合成压力测试（仅软件数值验证，不使用场地照片）：`./tool/pnp/start.sh simulate --trials 100 --output tool/data/map2027/pnp-synthetic-test-new.json`。从本地40张SDK棋盘会话重新计算候选K/D，按红/蓝各8点拟合、4点留出，加入点击噪声和1个错配，进行RANSAC与LM精化；详见[可行性复核及边界](../docs/2027-adaptation/step_landmark_calibration_feasibility.md#2026-12-09减负第三版与合成-pnp-复核)。

第三版按用户截图删除中央悬空件7/8与两侧装配结构54/55/62/63：`./tool/map_processing/mesh/start.sh filter-v3 --preview`。输入绑定第二版，输出`tool/data/map2027/radar-lite-v3/`，剩余地形网格原样保留，约12.5万面。

第二版保留地形、只抽稀四个资源区部件：`./tool/map_processing/mesh/start.sh refine --output tool/data/map2027/radar-lite-v2-rebuilt --preview`。其他部件坐标与拓扑不变，输出颜色GLB和CAD毫米彩色法线PLY，约18.2万面。1～3万面目标和现场验收仍未完成。

ccViewer颜色查看版：`./tool/map_processing/mesh/start.sh colored-ply`，从已有减负GLB生成带RGB和顶点法线的CAD毫米PLY；默认输出`tool/data/map2027/radar-lite-v1-verified/radar-review-cad-mm-colored.ply`，拒绝覆盖。原投影PLY保持不变。

`./tool/map_processing/mesh/start.sh simplify --output tool/data/map2027/radar-lite-v1-rebuilt --preview`

依赖见 `requirements-radar-mesh.txt`；输出目录不能已存在，省略`--preview`可只导出网格。基于已核对GLB和81部件清单按固定版本筛选，输出颜色GLB、CAD毫米PLY和逐部件报告，不修改原始STEP或比赛配置。具体删除范围、单位和验证边界见[减负记录](../docs/2027-adaptation/radar_mesh_simplification.md)。

模型调用基准：`OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 ./tool/map_processing/mesh/start.sh benchmark --output tool/data/map2027/radar-lite-benchmark-new.json`。默认每模型三个独立进程，输出文件需不存在；方法和本机数据见[查询速度实测](../docs/2027-adaptation/radar_mesh_benchmark.md)。

第三版使用`--lite-dir tool/data/map2027/radar-lite-v3 --ply-name radar-review-cad-mm-colored.ply`并指定新报告路径。2026-12-09三轮实测GLB加载至首查约0.050秒，彩色PLY约0.067秒；预热单点约0.054毫秒、8点约0.057～0.058毫秒，仅CPU几何调用。
