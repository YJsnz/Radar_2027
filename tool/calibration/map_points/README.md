# 2027 双层地图选点

运行 `./tool/calibration/map_points/start.sh`。默认蓝方在下；传 `--side R` 从红方在下开始。窗口中红蓝分别保存，导出点坐标始终对应 1500×2800 原图像素。

依赖系统 Python 3 与 PyQt5。默认候选 JSON 位于 Git 忽略的 `tool/data/`。交互步骤与标定边界见 [总工具说明](../../README.md#2027-地图双层选点)。
