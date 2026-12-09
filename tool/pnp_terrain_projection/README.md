# PnP 到地形求交

统一入口：`./tool/pnp_terrain_projection/start.sh --help`。`simulate` 和 `validate` 是合成验证命令；`api-check` 只检查求交 API 能否导入，不会读取大网格。求交器本身通过 Python API 调用，默认完整模型初始化资源开销较大。

API、坐标约定、图像域与首交点语义见 [总工具说明](../README.md#2027-pnp-位姿到地形求交)；真实地标求解与比赛主循环接入仍按 README TODO 验收。
