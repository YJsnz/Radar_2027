#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON=$(command -v python3); fi

usage() {
    cat <<'EOF'
用法：./tool/map_processing/assets/start.sh <命令> [参数]

命令：
  mesh [参数]       从官方 STEP 导出 CAD 网格/参考图
  render [参数]     由 CAD 网格渲染正交参考图
  terrain [参数]    生成地形审阅分区
  mask [参数]       生成双层掩码
  display [参数]    配准并导出地胶显示图
EOF
}

if [ "$#" -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
command_name=$1
shift
cd "$PROJECT_ROOT"
case "$command_name" in
    mesh|render) exec "$PYTHON" -m tool.map_processing.assets.export_2027_map "$command_name" "$@" ;;
    terrain) exec "$PYTHON" -m tool.map_processing.assets.build_2027_terrain "$@" ;;
    mask) exec "$PYTHON" -m tool.map_processing.assets.build_2027_two_layer_mask "$@" ;;
    display) exec "$PYTHON" -m tool.map_processing.assets.prepare_2027_display_map "$@" ;;
    *) usage >&2; exit 2 ;;
esac
