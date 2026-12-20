#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then PYTHON=$(command -v python3); fi

usage() {
    cat <<'EOF'
用法：./experiments/projection/cad/start.sh <命令> [参数]

命令：
  render [参数] 生成红蓝虚拟相机视图与软件链路报告
  compare [参数] 对照单应映射、双层掩码与 CAD 首交点
EOF
}

if [ "$#" -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
command_name=$1
shift
cd "$PROJECT_ROOT"
case "$command_name" in
    render) exec "$PYTHON" -m experiments.projection.cad.cad_synthetic_projection "$@" ;;
    compare) exec "$PYTHON" -m experiments.projection.cad.evaluate_2027_projection_models "$@" ;;
    *) usage >&2; exit 2 ;;
esac
