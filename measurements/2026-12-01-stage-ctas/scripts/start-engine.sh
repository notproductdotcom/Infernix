#!/usr/bin/env bash
# start-engine.sh - the one restart path for the x3d project.
#
# What it does: production command line (prod.args, captured from `./infernix.sh swift sweat --print`)
# plus any extra args, with the two x3d switches exported, then `docker compose up -d --force-recreate`
# and a /health poll. Every restart is appended to x3d-start.log.
#
#   start-engine.sh                                  production line, switches off
#   start-engine.sh --route-trace /state/routes.bin  production line + extra args
#   start-engine.sh --env INFERNIX_TMP_CPU_PLACEMENT=ccd,8 --env INFERNIX_TMP_CPU_WARM=4,3
#   start-engine.sh --env INFERNIX_TMP_STAGE_CTAS=32
#
# DRY_RUN=1 prints what it would run and exits without touching the container.
#
# Used by start-normal.sh, start-trace.sh and ab-driver.py. Exit 0 = engine healthy.
# Never run it from an agent session: the engine serves that session.
set -uo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$(dirname "$DIR")")             # the engine folder (compose.yaml)
LOG="$DIR/x3d-start.log"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-900}"                   # the engine loads 57-77 GB before /health
API="http://127.0.0.1:${INFERNIX_HOST_PORT:-8080}"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$LOG"; }
die() { log "FATAL $*"; exit 1; }

ENVS=(); EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --env) [ $# -ge 2 ] || die "--env needs KEY=VALUE"; ENVS+=("$2"); shift 2 ;;
    --) shift; while [ $# -gt 0 ]; do EXTRA+=("$1"); shift; done ;;
    *) EXTRA+=("$1"); shift ;;
  esac
done

[ -s "$DIR/prod.args" ] || die "prod.args is missing or empty (regenerate: ./infernix.sh swift sweat --print)"
PROD_ARGS=$(tr -s ' \n' ' ' < "$DIR/prod.args" | sed 's/^ //; s/ $//')

export I_MODEL=swift
export I_ARGS="$PROD_ARGS${EXTRA[*]+ ${EXTRA[*]}}"
# The switches are always exported: an empty value is the engine's "not set" (core/temporary_switches.cpp).
export INFERNIX_TMP_CPU_PLACEMENT="${INFERNIX_TMP_CPU_PLACEMENT:-}"
export INFERNIX_TMP_CPU_WARM="${INFERNIX_TMP_CPU_WARM:-}"
export INFERNIX_TMP_STAGE_CTAS="${INFERNIX_TMP_STAGE_CTAS:-}"
for kv in ${ENVS[@]+"${ENVS[@]}"}; do export "$kv"; done

if [ "${DRY_RUN:-0}" = 1 ]; then
  echo "DRY_RUN: (cd $ROOT && I_MODEL=$I_MODEL I_ARGS='$I_ARGS'"
  echo "         INFERNIX_TMP_CPU_PLACEMENT='${INFERNIX_TMP_CPU_PLACEMENT}'"
  echo "         INFERNIX_TMP_CPU_WARM='${INFERNIX_TMP_CPU_WARM}'"
  echo "         INFERNIX_TMP_STAGE_CTAS='${INFERNIX_TMP_STAGE_CTAS}' docker compose up -d --force-recreate infernix)"
  exit 0
fi

cd "$ROOT" || die "cannot enter $ROOT"
log "restart: placement='${INFERNIX_TMP_CPU_PLACEMENT}' warm='${INFERNIX_TMP_CPU_WARM}' stage_ctas='${INFERNIX_TMP_STAGE_CTAS}' args='$I_ARGS'"
if ! docker compose up -d --force-recreate infernix >>"$LOG" 2>&1; then
  die "docker compose up failed (see $LOG)"
fi

deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
while :; do
  if curl -fsS -m 3 "$API/health" 2>/dev/null | grep -q '"ok"'; then
    log "health ok ($(basename "$0"))"
    exit 0
  fi
  state=$(docker inspect -f '{{.State.Status}}' infernix 2>/dev/null || echo missing)
  case "$state" in
    exited|dead|missing) docker logs --tail 25 infernix >>"$LOG" 2>&1 || true; die "container is '$state' (tail in $LOG)" ;;
  esac
  [ "$(date +%s)" -lt "$deadline" ] || die "no /health within ${HEALTH_TIMEOUT}s"
  sleep 5
done
