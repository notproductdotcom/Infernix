#!/usr/bin/env bash
# start-anatomy.sh - restart the engine with the anatomy configuration (anatomy project only).
#
# The same restart path as tuning/x3d/start-engine.sh - production command line from prod.args plus
# the extra args given here - with two additions:
#   * any number of `--env KEY=VALUE`, exported for compose (the production compose.yaml knows only
#     the placement and warming switches; compose.anatomy.yaml passes the replay-bench one through);
#   * any number of `--compose <file>`, added as extra `-f` compose files (compose.anatomy.yaml for
#     phases A and A', compose.profile.yaml for phase B).
#
#   start-anatomy.sh --env INFERNIX_TMP_REPLAY_BENCH=1099511627776 \
#                    -- --request-log-jsonl /state/anatomy/requests-a.jsonl          # phase A
#   start-anatomy.sh -- --request-log-jsonl /state/anatomy/requests-a2.jsonl         # phase A'
#   start-anatomy.sh --compose "$PWD/compose.profile.yaml" \
#                    -- --request-log-jsonl /state/anatomy/requests-b.jsonl          # phase B
#
# DRY_RUN=1 prints the command and exits without touching the container.
# Every restart is appended to anatomy-start.log. Exit 0 = engine healthy.
# Never run it from an agent session: the engine serves that session.
set -uo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$(dirname "$(dirname "$DIR")")")   # the engine folder (compose.yaml)
LOG="$DIR/anatomy-start.log"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-900}"
API="http://127.0.0.1:${INFERNIX_HOST_PORT:-8080}"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$LOG"; }
die() { log "FATAL $*"; exit 1; }

ENVS=(); EXTRA=(); EXTRA_COMPOSE=()
while [ $# -gt 0 ]; do
  case "$1" in
    --env)     [ $# -ge 2 ] || die "--env needs KEY=VALUE"; ENVS+=("$2"); shift 2 ;;
    --compose) [ $# -ge 2 ] || die "--compose needs a file"; [ -f "$2" ] || die "compose file '$2' missing"; EXTRA_COMPOSE+=("$2"); shift 2 ;;
    --) shift; while [ $# -gt 0 ]; do EXTRA+=("$1"); shift; done ;;
    *)  EXTRA+=("$1"); shift ;;
  esac
done

[ -s "$DIR/../prod.args" ] || die "prod.args is missing (expected $DIR/../prod.args)"
PROD_ARGS=$(tr -s ' \n' ' ' < "$DIR/../prod.args" | sed 's/^ //; s/ $//')

export I_MODEL=swift
export I_ARGS="$PROD_ARGS${EXTRA[*]+ ${EXTRA[*]}}"
# Every x3d switch is exported on every start: an empty value is the engine's "not set".
export INFERNIX_TMP_CPU_PLACEMENT="${INFERNIX_TMP_CPU_PLACEMENT:-}"
export INFERNIX_TMP_CPU_WARM="${INFERNIX_TMP_CPU_WARM:-}"
export INFERNIX_TMP_REPLAY_BENCH="${INFERNIX_TMP_REPLAY_BENCH:-}"
for kv in ${ENVS[@]+"${ENVS[@]}"}; do export "$kv"; done

COMPOSE_ARGS=(-f "$ROOT/compose.yaml")
for f in ${EXTRA_COMPOSE[@]+"${EXTRA_COMPOSE[@]}"}; do COMPOSE_ARGS+=(-f "$f"); done

if [ "${DRY_RUN:-0}" = 1 ]; then
  echo "DRY_RUN: (cd $ROOT && I_MODEL=$I_MODEL I_ARGS='$I_ARGS'"
  echo "         INFERNIX_TMP_CPU_PLACEMENT='${INFERNIX_TMP_CPU_PLACEMENT}'"
  echo "         INFERNIX_TMP_CPU_WARM='${INFERNIX_TMP_CPU_WARM}'"
  echo "         INFERNIX_TMP_REPLAY_BENCH='${INFERNIX_TMP_REPLAY_BENCH}'"
  echo "         docker compose ${COMPOSE_ARGS[*]} up -d --force-recreate infernix)"
  exit 0
fi

cd "$ROOT" || die "cannot enter $ROOT"
log "restart: replay_bench='${INFERNIX_TMP_REPLAY_BENCH}' placement='${INFERNIX_TMP_CPU_PLACEMENT}' warm='${INFERNIX_TMP_CPU_WARM}' compose='${COMPOSE_ARGS[*]}' args='$I_ARGS'"
if ! docker compose "${COMPOSE_ARGS[@]}" up -d --force-recreate infernix >>"$LOG" 2>&1; then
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
