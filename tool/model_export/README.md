# 模型导出

在仓库根目录运行。脚本优先使用视觉虚拟环境，用户提供的相对路径按当前工作目录解析。

- `./tool/model_export/start.sh export --help` 查看上游 YOLOv5 导出参数。
- `./tool/model_export/start.sh static --help` 查看静态 ONNX 转换参数。默认读写 `vision/models/` 下的 armor 和 car。
- `./tool/model_export/start.sh batch --help` 查看动态 batch 装甲板引擎参数。

实际构建会覆盖对应输出。先核对 GPU 和 TensorRT 版本，保留已验证的引擎。原有三个 Python 入口仍可通过相对符号链接调用。
