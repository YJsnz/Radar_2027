#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PICKER_PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$PICKER_PYTHON" ]; then
    PICKER_PYTHON=$(command -v python3)
fi
cd "$PROJECT_ROOT"
exec "$PICKER_PYTHON" -m tool.calibration.landmarks.step_landmark_picker "$@"
