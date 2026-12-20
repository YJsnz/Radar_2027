# 实验与复核

从仓库根目录执行。数据保留在原有位置，实验脚本不参与比赛默认启动。

| 目录 | 入口与用途 |
|---|---|
| [vision](vision/) | [视觉推理基线](vision/vision_inference_baseline_20261121.md)。运行下方测试复核滤波和本机投影 |
| [projection](projection/) | `./experiments/projection/cad/start.sh --help` 查看合成投影与模型对比 |
| [radio](radio/) | 无线电实测和增益扫描，参见[台架说明](../radio/README.md)。脚本可能启动实际发射，先核对设备及实验条件 |

## 离线视觉检查

```bash
(cd vision && .venv/bin/python -m pytest -q -rs tests/test_gated_kalman.py tests/test_projection_replay.py)
```

投影回放依赖本地蓝方测试矩阵与模拟位姿。缺少资产时对应测试会跳过。

## 投影和网格实验

```bash
./tool/pnp/start.sh simulate --help
./tool/pnp/start.sh validate --help
./tool/map_processing/mesh/start.sh benchmark --help
```

这些命令只查看参数。运行实验时为每次输出指定独立路径，参考[工具说明](../tool/README.md)。
