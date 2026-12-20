# PnP 到地形求交

统一入口：`./tool/pnp_terrain_projection/start.sh --help`。`solve` 可从配对 JSON 和内参会话求位姿，并可选对完整地形网格做射线首交；`simulate` 和 `validate` 是合成验证命令；`api-check` 只检查求交 API 能否导入，不会读取大网格。默认完整模型初始化资源开销较大。

API、坐标约定、图像域与首交点语义见 [总工具说明](../README.md#2027-pnp-位姿到地形求交)。启动台三维策略已接入求解和比赛主循环投影，但旧赛季/未审核配对只生成测试专用位姿；README 中的现场精度、同段回放和生产启用 TODO 仍未完成。
