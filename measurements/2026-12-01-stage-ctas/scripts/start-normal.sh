#!/usr/bin/env bash
# start-normal.sh - put the engine back to the production command line, switches off.
# The safe end state of every measurement run. Restarts the engine: ~2-10 min, cold expert cache.
set -uo pipefail
DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
export INFERNIX_TMP_CPU_PLACEMENT="" INFERNIX_TMP_CPU_WARM="" INFERNIX_TMP_STAGE_CTAS=""
exec "$DIR/start-engine.sh"
