#!/usr/bin/env bash
set -euo pipefail
here=$(dirname -- "$(realpath -- "$0")")
python="$here/../../vision/.venv/bin/python"
[[ -x "$python" ]] || python=python3
case "${1:-}" in
    export) script=export.py ;;
    static) script=onnx2engine.py ;;
    batch) script=build_armor_batch_engine.py ;;
    ""|-h|--help) echo "用法: $0 {export|static|batch} [参数]"; exit 0 ;;
    *) echo "未知导出模式 $1" >&2; exit 2 ;;
esac
shift
exec "$python" "$here/$script" "$@"
