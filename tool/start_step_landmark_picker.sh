#!/usr/bin/env bash
set -e
TOOL_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_ROOT/.." && pwd)
if [ -x "$PROJECT_ROOT/vision/.venv/bin/python" ]; then
    PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
else
    PYTHON=python3
fi
exec "$PYTHON" "$TOOL_ROOT/step_landmark_picker.py" "$@"
