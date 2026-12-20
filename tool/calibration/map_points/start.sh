#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
cd "$PROJECT_ROOT"
exec python3 -m tool.calibration.map_points.map_point_picker "$@"
