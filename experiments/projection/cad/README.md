# CAD 合成投影工具

统一入口：`./experiments/projection/cad/start.sh --help`。`render` 生成虚拟相机视图和软件链路报告；`compare` 对照单应映射、双层掩码与 CAD 网格首交。虚拟机位配置在 `cad_synthetic_camera_2027.yaml`，不得当作真实相机外参。

使用 `vision/.venv/` 的 OpenCV、NumPy、PyYAML、VTK 依赖。报告写入忽略的 `tool/data/cad_synthetic_projection/`；结果边界见 [投影模型离线对照](../../../docs/2027-adaptation/map2027_projection_accuracy_review.md)。
