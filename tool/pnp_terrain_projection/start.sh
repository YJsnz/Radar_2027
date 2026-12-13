#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON=$(command -v python3); fi

usage() {
    cat <<'EOF'
用法：./tool/pnp_terrain_projection/start.sh <命令> [参数]

命令：
  solve [参数]   读取地标 JSON 与内参采集会话，解算并输出 PnP 位姿
  simulate [参数] 运行合成地标 PnP 鲁棒性检查
  validate [参数] 运行 PnP 到完整地形网格的合成端到端检查
  api-check       检查求交 API 及依赖导入（不加载大网格）

真实像素投影为 Python API：
  from tool.pnp_terrain_projection.pnp_terrain_projector import build_default_projector
EOF
}

if [ "$#" -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
command_name=$1
shift
cd "$PROJECT_ROOT"
case "$command_name" in
    solve) exec "$PYTHON" -m tool.pnp_terrain_projection.solve_2027_landmarks "$@" ;;
    simulate) exec "$PYTHON" -m tool.pnp_terrain_projection.simulate_2027_landmark_pnp "$@" ;;
    validate) exec "$PYTHON" -m tool.pnp_terrain_projection.validate_2027_pnp_terrain_projection "$@" ;;
    api-check) exec "$PYTHON" -c 'from tool.pnp_terrain_projection.pnp_terrain_projector import build_default_projector; print("PnP 地形求交 API 可导入；完整网格尚未加载")' ;;
    *) usage >&2; exit 2 ;;
esac
