# 相机内参标定

运行 `./tool/calibration/intrinsics/start.sh`。棋盘、曝光、相机身份、镜头/对焦和输出目录填写在同目录的 `intrinsic_calibration.yaml`。启动脚本加载 ROS 环境、本机 MindVision SDK 环境变量和 `vision/.venv`。

先核实实物棋盘与相机，标定报告和输出限制见 [内参标定操作说明](INTRINSIC_CALIBRATION.md)；比赛运行时的统一去畸变见 [运行时接入说明](../../../docs/2027-adaptation/intrinsic_runtime_integration.md)。
