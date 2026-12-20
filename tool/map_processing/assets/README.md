# 2027 地图资产处理

统一入口：`./tool/map_processing/assets/start.sh --help`。可用命令：`mesh`、`render`、`terrain`、`mask`、`display`。例如 `./tool/map_processing/assets/start.sh terrain --help` 查看地形分区生成参数。

默认用 `vision/.venv/bin/python`，缺少时退回系统 `python3`。依赖清单也放在本目录。输出使用仓库既有 `vision/images-2027/` 和被 Git 忽略的 `tool/data/map2027/`；来源校验与处理步骤见 [地图资产说明](../../../docs/2027-adaptation/map2027_asset_processing.md)。
