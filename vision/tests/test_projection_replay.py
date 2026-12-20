"""用本地蓝方演示资产回归投影到遮挡保持的链路，不启动设备或 ROS。"""
import ast
from pathlib import Path
import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import yaml

from camera_calibration import validate_map_calibration
from gated_kalman import HybridGatedKalmanFilter
from map_assets import apply_map_runtime, map_binding, simulation_pose_path
from pnp_runtime import PnPTerrainRuntime


VISION = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", params=["two_layer_mask", "pnp_3d"])
def projection(request):
    config = yaml.safe_load((VISION / "config.yaml").read_text(encoding="utf-8"))
    config["global"]["state"] = "B"
    config = apply_map_runtime(config)
    if request.param == "two_layer_mask":
        path = Path(config["paths"]["calibration"]["blue"])
        if not path.exists():
            pytest.skip("未安装本机蓝方演示矩阵")
        validate_map_calibration(path, map_binding(config, "B"))
        with np.load(path.with_name("blue_points.npz")) as points:
            if (str(points["camera_mode"]), int(points["image_width"]),
                    int(points["image_height"])) != ("test", 2440, 1613):
                pytest.skip("当前矩阵不属于蓝方演示图像域")
        ground, high = np.load(path)
        mask = cv2.imread(config["paths"]["map_images"]["mask"])
        return dict(calibration_strategy=request.param, M_ground=ground, M_height_r=high,
                    mask_image=mask, width=mask.shape[1]-1, height=mask.shape[0]-1)

    test = dict(config["global"]["test"], test_pnp=True)
    pose = simulation_pose_path(request.param, test)
    if not pose.exists():
        pytest.skip("未安装本机蓝方模拟位姿")
    pnp = config["calibration"]["pnp"]
    runtime = PnPTerrainRuntime(pose, "B", (2440, 1613), allow_test_only=True,
                                expected_pairs_path=pnp["pairs_path"],
                                expected_intrinsics_session=pnp["intrinsics_session"])
    assert runtime.pose["test_only"]
    return dict(calibration_strategy=request.param, pnp_runtime_projection=runtime)


def replay_functions(projection, clock):
    # main.py 导入时会初始化相机、串口和推理引擎，只加载本次回放所需的函数定义。
    path = VISION / "main.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {"project_image_point_to_map", "add_position_measurement",
             "update_occlusion_hold", "apply_occlusion_hold"}
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    scope = dict(projection, np=np, cv2=cv2, time=clock, img_x=2440, img_y=1613,
                 HybridGatedKalmanFilter=HybridGatedKalmanFilter, position_lock=threading.Lock(),
                 filter=HybridGatedKalmanFilter(clock=clock.time), compare_filter=None,
                 occlusion_hold_cache={}, occlusion_hold_enabled=True,
                 occlusion_hold_max_time=3, guess_list={})
    exec(compile(tree, str(path), "exec"), scope)
    return scope


@pytest.mark.parametrize("speed", [0, 1], ids=["fixed", "moving"])
def test_projection_and_hold(projection, speed):
    clock = SimpleNamespace(now=0.0)
    clock.time = lambda: clock.now
    scope = replay_functions(projection, clock)
    for frame in range(161):
        clock.now = frame / 40
        scope["frame_index"] = frame
        point = scope["project_image_point_to_map"](1200 + speed * frame, 900)
        assert point is not None
        assert scope["add_position_measurement"]("R1", *point)
        output = scope["filter"].get_all_data()["R1"]
        # 这里只测滤波相对输入投影的偏差，不代表实场精度。
        assert np.linalg.norm(np.subtract(output, point)) <= (2 if speed else 1e-6)

    clock.now += 0.025
    assert not scope["add_position_measurement"]("R1", 100, 100)
    clock.now += 2
    assert scope["filter"].get_all_data() == {}
    assert scope["apply_occlusion_hold"]({}) == {"R1": output}
    clock.now += 1
    assert scope["apply_occlusion_hold"]({}) == {}
