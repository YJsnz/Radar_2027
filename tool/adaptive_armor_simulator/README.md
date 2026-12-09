# 自适应装甲命中模拟器

运行 `./tool/adaptive_armor_simulator/start.sh` 打开 Qt 界面。需要 ROS 2 Humble、系统 Python、PyQt5、`rclpy` 与项目消息/融合节点；此脚本只启动模拟器，不会启动雷达站、裁判串口、SDR 或相机。

指定 ROS 域：`./tool/adaptive_armor_simulator/start.sh --domain-id 199`。具体操作与安全边界见 [总工具说明](../README.md#qt-装甲命中模拟器)。
