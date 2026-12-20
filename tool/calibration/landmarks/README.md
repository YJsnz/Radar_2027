# STEP 三维地标与图片配对

运行 `./tool/calibration/landmarks/start.sh`，可追加 `--image /path/to/frame.png`。默认模型为 `tool/data/map2027/radar-lite-v3/radar-review.glb`，须先把本机忽略的地图缓存拷贝到位。

依赖 Python、PyQt5、VTK、NumPy；优先使用 `vision/.venv/`。工具拾取 CAD 毫米坐标并按 ID 配图像像素，不负责 PnP 求解。操作与限制见 [总工具说明](../../README.md#2027-step-三维地标拾取与图像配对)。
