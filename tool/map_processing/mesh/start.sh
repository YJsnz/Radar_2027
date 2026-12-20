#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON=$(command -v python3); fi

usage() {
    cat <<'EOF'
用法：./tool/map_processing/mesh/start.sh <命令> [参数]

命令：
  simplify [参数]    创建第一版部件筛选网格
  refine [参数]      创建第二版资源区抽稀网格
  filter-v3 [参数]   按固定部件清单生成第三版网格
  colored-ply [参数] 导出 CloudCompare/ccViewer 彩色 PLY
  benchmark [参数]   测量模型初始化与射线速度
EOF
}

if [ "$#" -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
command_name=$1
shift
cd "$PROJECT_ROOT"
case "$command_name" in
    simplify) exec "$PYTHON" -m tool.map_processing.mesh.simplify_2027_radar_mesh "$@" ;;
    refine) exec "$PYTHON" -m tool.map_processing.mesh.refine_2027_radar_mesh "$@" ;;
    filter-v3) exec "$PYTHON" -m tool.map_processing.mesh.filter_2027_radar_mesh_v3 "$@" ;;
    colored-ply) exec "$PYTHON" -m tool.map_processing.mesh.export_2027_colored_ply "$@" ;;
    benchmark) exec "$PYTHON" -m experiments.projection.benchmark_2027_radar_mesh "$@" ;;
    *) usage >&2; exit 2 ;;
esac
