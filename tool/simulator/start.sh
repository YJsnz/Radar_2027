#!/usr/bin/env bash
set -eo pipefail

TOOL_DIR=$(CDPATH= cd -- "$(dirname -- "$(realpath -- "$0")")" && pwd)
PROJECT_ROOT=$(CDPATH= cd -- "$TOOL_DIR/../.." && pwd)
if [ -r /opt/ros/humble/setup.bash ]; then
    # shellcheck disable=SC1091
    source /opt/ros/humble/setup.bash
fi
export PYTHONPATH="$PROJECT_ROOT/radio/src/rm_radio_ros:$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
cd "$PROJECT_ROOT"
exec /usr/bin/python3 -m tool.simulator.armor_simulator "$@"
