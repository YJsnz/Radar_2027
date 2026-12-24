# 模型导出

在仓库根目录运行。脚本优先使用视觉虚拟环境，用户提供的相对路径按当前工作目录解析。

- `./tool/model_export/start.sh export --help` 查看上游 YOLOv5 导出参数。
- `./tool/model_export/start.sh static --help` 查看静态 ONNX 转换参数。默认读写 `vision/models/` 下的 armor 和 car。
- `./tool/model_export/start.sh batch --help` 查看动态 batch 装甲板引擎参数。

实际构建会覆盖对应输出。先核对 GPU 和 TensorRT 版本，保留已验证的引擎。原有三个 Python 入口仍可通过相对符号链接调用。

## 本机动态装甲板引擎

在仓库根目录运行 `bash tool/model_export/start.sh batch --local-cache`，用默认的 `vision/models/armor.pt` 构建 320×320、batch 1/8/16（最小/最优/最大）的引擎。启动 HKUST Tracker 时优先使用匹配权重、TensorRT 版本及 GPU 架构的本机缓存。更换环境或权重后重新运行命令。缓存不提交，原有模型文件保留。日志显示 `320x320 dynamic batch` 表示已启用。动态形状不捕获 CUDA Graph，普通推理仍支持动态批处理。
