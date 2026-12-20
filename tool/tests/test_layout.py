"""旧调用方和新目录必须指向同一套工具及数据。"""

from tool import DATA_DIR, ROOT
from tool.calibration.intrinsics.intrinsic_core import load_settings


def test_legacy_tool_entrypoints():
    for old, new in {
        "intrinsic_calibration": "tool/calibration/intrinsics",
        "step_landmark_picker": "tool/calibration/landmarks",
        "map_point_picker": "tool/calibration/map_points",
        "map_asset_processing": "tool/map_processing/assets",
        "map_check": "tool/map_processing/check",
        "radar_mesh": "tool/map_processing/mesh",
        "pnp_terrain_projection": "tool/pnp",
        "adaptive_armor_simulator": "tool/simulator",
        "cad_projection": "experiments/projection/cad",
    }.items():
        legacy = ROOT / "tool" / old / "start.sh"
        assert legacy.samefile(ROOT / new / "start.sh")


def test_intrinsics_output_stays_in_shared_data():
    for directory in ("intrinsic_calibration", "calibration/intrinsics"):
        config = ROOT / "tool" / directory / "intrinsic_calibration.yaml"
        assert load_settings(config).output_root == DATA_DIR / "intrinsics"
