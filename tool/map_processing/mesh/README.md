# 雷达场地网格工具

统一入口：`./tool/map_processing/mesh/start.sh --help`。命令 `simplify`、`refine`、`filter-v3`、`colored-ply`、`benchmark` 分别处理三版网格、导出彩色 PLY 和做速度基准。先对各命令加 `--help`，确认输入输出目录后再生成模型；导出脚本默认拒绝覆盖。

依赖清单为本目录的 `requirements-radar-mesh.txt`。模型缓存留在忽略的 `tool/data/map2027/`。模型保留、误差边界和复现命令见 [减负记录](../../../docs/2027-adaptation/radar_mesh_simplification.md) 与 [速度测试](../../../docs/2027-adaptation/radar_mesh_benchmark.md)。
