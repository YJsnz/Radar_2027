# 地图与标定检查报告

运行 `./tool/map_processing/check/start.sh --side B --output /tmp/map2027-blue.html`；红方将 `B` 改为 `R`。报告自包含，可离线打开。提供已绑定当前地图版本的实际矩阵时，可再传 `--calibration`。

依赖 `vision/.venv` 中的 OpenCV、NumPy 和视觉项目模块。报告中的 CAD 区域用于几何审阅，不代表规则禁区、可通行性或实地定位精度。详细说明见 [总工具说明](../../README.md#2027-地图检查报告)。
