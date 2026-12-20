#!/usr/bin/env bash
set -eo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../../.." && pwd)
MINDVISION_ENV_FILE="${MINDVISION_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/shark-radar/mindvision.env}"

if [ -r /opt/ros/humble/setup.bash ]; then
    # shellcheck disable=SC1091
    source /opt/ros/humble/setup.bash
fi
if [ -r "$MINDVISION_ENV_FILE" ]; then
    # shellcheck disable=SC1090
    source "$MINDVISION_ENV_FILE"
fi
if [ -n "${MINDVISION_SDK_ROOT:-}" ] && [ -d "$MINDVISION_SDK_ROOT" ]; then
    sdk_python=$(find "$MINDVISION_SDK_ROOT" -type f -name mvsdk.py -print -quit)
    sdk_library=$(find "$MINDVISION_SDK_ROOT" -type f -iname '*mvsdk*.so*' -print -quit)
    if [ -n "$sdk_python" ]; then
        export PYTHONPATH="$(dirname -- "$sdk_python")${PYTHONPATH:+:$PYTHONPATH}"
    fi
    if [ -n "$sdk_library" ]; then
        export LD_LIBRARY_PATH="$(dirname -- "$sdk_library")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
fi

export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
CALIBRATION_PYTHON="$PROJECT_ROOT/vision/.venv/bin/python"
if [ ! -x "$CALIBRATION_PYTHON" ]; then
    CALIBRATION_PYTHON=$(command -v python3)
fi
cd "$PROJECT_ROOT"
exec "$CALIBRATION_PYTHON" -m tool.calibration.intrinsics.intrinsic_calibration "$@"
