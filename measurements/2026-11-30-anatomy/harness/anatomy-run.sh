#!/usr/bin/env bash
# anatomy-run.sh - where the time of a decode round goes: one detached run, phases A, A', B, restore.
#
#   cd /l33tcore/l33t-Engines/Infernix/tuning/x3d/anatomy
#   ./anatomy-run.sh --dry-run                      # guards + image build + nsys smoke, no engine contact
#   setsid nohup ./anatomy-run.sh >/dev/null 2>&1 &  # the run itself; the machine must be free
#   tail -f anatomy-$(date -u +%F).log
#
# The steps, in order:
#   0  guards: prompts, prod.args, docker, images, free space, engine healthy and idle
#   1  build infernix:profile (the production image + the Nsight Systems CLI) - never touches
#      infernix:local-sm120a
#   2  nsys smoke: launch + start + stop on a throwaway container, same flags, no extra capabilities
#   3  phase A  - production command line + INFERNIX_TMP_REPLAY_BENCH=1099511627776 (2^40: the
#                 expert residency never freezes inside the run) + --request-log-jsonl; the agentic
#                 and the short class, each warmed by the same request unmeasured, then measured
#   4  phase A' - the same command line with the switch off: the price of the round clock, in tok/s
#   5  phase B  - the same engine under `nsys launch`, one report per measured request
#   6  restore  - start-normal.sh, production configuration, switches off
#
# Every restart is a real restart (~20 s to `engine ready` on this machine, plus the health poll).
# Any failing step restores the production configuration and leaves the reason in the log.
#
# Options: --dry-run, --rebuild (build the image even if it exists), --date YYYY-MM-DD.
set -uo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
X3D=$(dirname "$DIR")
ROOT=$(dirname "$(dirname "$DIR")")                       # the engine folder (compose.yaml)
DATE=${DATE:-$(date -u +%F)}
LOG="$DIR/anatomy-$DATE.log"
STATE=/work/l33thub/Models/Cache                            # = /state in the container
ANATOMY_STATE="$STATE/anatomy"
REPLAY_BENCH=1099511627776                                  # 2^40, the switch's maximum
CLASSES=agentic,short
MAX_TOKENS=1024
DRY=0
REBUILD=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --rebuild) REBUILD=1; shift ;;
    --date) DATE="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
die() { say "FAILED: $*"; exit 1; }

restore() {
  say "restore: production configuration (start-normal.sh)"
  "$X3D/start-normal.sh" && say "restore: engine healthy, switches off" || say "restore: start-normal.sh FAILED, check the engine by hand"
}

on_fail() {
  local rc=$1 step=$2
  say "step '$step' failed (exit $rc)"
  restore
  say "ENDED WITH FAILURE at step: $step"
  exit "$rc"
}

# ----------------------------------------------------------------- guards
guards() {
  say "guards"
  [ -s "$X3D/prompts/manifest.json" ] || die "prompts/manifest.json missing"
  [ -s "$X3D/prod.args" ] || die "prod.args missing"
  for f in agentic.json short.txt; do
    [ -s "$X3D/prompts/$f" ] || die "prompts/$f missing"
  done
  command -v docker >/dev/null || die "docker not on PATH"
  docker inspect infernix >/dev/null 2>&1 || die "the 'infernix' container does not exist"
  docker image inspect infernix:local-sm120a >/dev/null 2>&1 || die "infernix:local-sm120a missing"
  local free_state free_root
  free_state=$(df -BG --output=avail "$STATE" | tail -1 | tr -dc '0-9')
  free_root=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
  [ "$free_state" -ge 50 ] || die "only ${free_state} GB free on $STATE (the nsys reports need ~10)"
  [ "$free_root" -ge 10 ] || die "only ${free_root} GB free on / (the profile image needs ~2)"
  mkdir -p "$ANATOMY_STATE" && chmod 777 "$ANATOMY_STATE" || die "cannot create $ANATOMY_STATE"
  local running
  running=$(curl -s -m 5 localhost:8080/metrics | sed -n 's/^infernix_requests_running //p' | head -1)
  [ "${running:-?}" = "0" ] || say "guards: note - the engine reports running=${running:-?}; the run will wait for the lanes to empty"
  curl -s -m 5 localhost:8080/health | grep -q '"ok"' || die "/health is not ok"
  say "guards ok: ${free_state} GB free on $STATE, ${free_root} GB on /"
}

# ----------------------------------------------------------------- estimate
estimate() {
  local img=0
  docker image inspect infernix:profile >/dev/null 2>&1 && img=1
  say "estimate"
  say "  image build:        $([ $img = 1 ] && echo 'infernix:profile exists (skipped)' || echo '~3-8 min (448 MB download, 1.2 GB installed)')"
  say "  nsys smoke:         ~1 min"
  say "  3 restarts (A, A', B): ~1-3 min each, measured 20 s to 'engine ready' + health poll"
  say "  requests:           8 requests (warm+measured x 2 classes x 3 phases), 1024 tokens each ~10 s"
  say "  nsys reports:       2 stops, ~1 min each to write the report"
  say "  restore:            ~1-3 min"
  say "  TOTAL: $([ $img = 1 ] && echo '~15-25 min' || echo '~20-40 min') (the image build and the 4 restarts dominate)"
}

# ----------------------------------------------------------------- steps
step_build() {
  say "step 1: infernix:profile"
  if [ "$REBUILD" = 0 ] && docker image inspect infernix:profile >/dev/null 2>&1; then
    say "  exists: $(docker image inspect -f '{{.Id}}' infernix:profile | cut -c8-19) (use --rebuild to redo it)"
    return 0
  fi
  ( cd "$DIR" && docker build -t infernix:profile -f Dockerfile.profile . ) 2>&1 | tail -4 \
    || die "docker build failed"
  docker image inspect infernix:profile >/dev/null || die "infernix:profile missing after build"
  say "  built: $(docker image inspect -f '{{.Size}}' infernix:profile | awk '{printf "%.1f GB", $1/1e9}')"
}

step_smoke() {
  say "step 2: nsys smoke (launch + start + stop, no extra capabilities, engine untouched)"
  docker rm -f anatomy-nsys-smoke >/dev/null 2>&1
  docker run -d --name anatomy-nsys-smoke --gpus all --entrypoint sh infernix:profile \
    -c 'nsys launch --session-new=anatomy --trace=cuda,nvtx,osrt --cuda-graph-trace=node sleep 120' >/dev/null \
    || { docker rm -f anatomy-nsys-smoke >/dev/null 2>&1; die "nsys launch did not start"; }
  sleep 8
  docker inspect -f '{{.State.Running}}' anatomy-nsys-smoke | grep -q true \
    && say "  nsys launch: target running, $(docker inspect -f '{{.State.Status}}' anatomy-nsys-smoke)" \
    || { docker logs anatomy-nsys-smoke 2>&1 | tail -3; docker rm -f anatomy-nsys-smoke >/dev/null 2>&1; die "nsys launch died"; }
  docker exec anatomy-nsys-smoke nsys start --session=anatomy -o /tmp/smoke --sample=none \
    --cpuctxsw=none --force-overwrite=true >/dev/null 2>&1 \
    || { docker rm -f anatomy-nsys-smoke >/dev/null 2>&1; die "nsys start failed"; }
  sleep 3
  docker exec anatomy-nsys-smoke nsys stop --session=anatomy >/dev/null 2>&1 \
    || { docker rm -f anatomy-nsys-smoke >/dev/null 2>&1; die "nsys stop failed"; }
  size=$(docker exec anatomy-nsys-smoke stat -c %s /tmp/smoke.nsys-rep 2>/dev/null)
  say "  report written: ${size:-?} bytes"
  docker rm -f anatomy-nsys-smoke >/dev/null 2>&1
  say "  smoke ok: the session workflow works with the default capabilities"
}

startup_proof() {  # $1 = phase tag: the startup lines that prove what was on
  local tag=$1
  docker logs infernix 2>&1 \
    | grep -E "temporary switches|CPU expert team placement|CPU warming|engine ready|CUDA graphs|model loaded|resident experts" \
    | tail -20 > "$DIR/anatomy-$DATE-startup-$tag.txt"
  say "  startup lines -> anatomy-$DATE-startup-$tag.txt"
}

check_startup() {  # $1 = phase
  local phase=$1 lines
  lines=$(docker logs infernix 2>&1 | grep -E "temporary switches|CPU warming" | head -5)
  case "$phase" in
    A)  echo "$lines" | grep -q "INFERNIX_TMP_REPLAY_BENCH=$REPLAY_BENCH" \
          || return 1
        say "  startup check: 'temporary switches | INFERNIX_TMP_REPLAY_BENCH=$REPLAY_BENCH' present" ;;
    A2) if echo "$lines" | grep -q "INFERNIX_TMP_REPLAY_BENCH"; then
          say "  startup check: the switch is ON in phase A' ($lines)"; return 1
        fi
        say "  startup check: no 'temporary switches' line, phase A' is clean" ;;
    B)  if echo "$lines" | grep -q "INFERNIX_TMP_REPLAY_BENCH"; then
          say "  startup check: the round-clock switch is on in phase B"; return 1
        fi
        docker top infernix 2>/dev/null | grep -q "nsys launch" \
          || { say "  startup check: the engine is not running under nsys launch"; return 1; }
        say "  startup check: phase B under 'nsys launch', round clock off" ;;
  esac
  # The placement and warming switches must be off in every phase (production switches).
  docker logs infernix 2>&1 | grep -qE "CPU expert team placement:|CPU warming:" \
    && { say "  startup check: a placement/warming switch is on"; return 1; }
  return 0
}

step_phase() {  # $1 = A | A2 | B
  local phase=$1 env_args=() compose_args=() logname extra
  # compose.anatomy.yaml is what lets the replay-bench switch reach the container (compose.yaml
  # declares only the placement and warming switches). compose.profile.yaml carries the same
  # passthrough plus the nsys-wrapped command, so phase B uses it alone.
  case "$phase" in
    A)  env_args=(--env "INFERNIX_TMP_REPLAY_BENCH=$REPLAY_BENCH"); compose_args=(--compose "$DIR/compose.anatomy.yaml"); logname="requests-a" ;;
    A2) env_args=(--env "INFERNIX_TMP_REPLAY_BENCH=");               compose_args=(--compose "$DIR/compose.anatomy.yaml"); logname="requests-a2" ;;
    B)  compose_args=(--compose "$DIR/compose.profile.yaml");         logname="requests-b" ;;
  esac
  extra=(--request-log-jsonl "/state/anatomy/$logname-$DATE.jsonl")
  say "step: phase $phase"
  DRY_RUN=$DRY "$DIR/start-anatomy.sh" ${env_args[@]+"${env_args[@]}"} ${compose_args[@]+"${compose_args[@]}"} -- "${extra[@]}" \
    || die "phase $phase: the engine did not come back healthy"
  [ "$DRY" = 1 ] && { python3 "$DIR/anatomy.py" --phase "$phase" --date "$DATE" --classes "$CLASSES" \
                        --max-tokens "$MAX_TOKENS" --dry-run; return 0; }
  startup_proof "$phase"
  check_startup "$phase" || die "phase $phase: the startup log does not confirm the configuration"
  python3 "$DIR/anatomy.py" --phase "$phase" --date "$DATE" --classes "$CLASSES" --max-tokens "$MAX_TOKENS" \
    || die "phase $phase: anatomy.py failed"
  if [ "$phase" = "B" ]; then
    say "  phase B: asking the engine to exit by itself (nsys does not forward SIGTERM: measured exit 137)"
    docker exec infernix sh -c 'kill -TERM $(pgrep -x infernix-serve | head -1)' 2>/dev/null
    for _ in $(seq 1 40); do
      docker inspect -f '{{.State.Running}}' infernix 2>/dev/null | grep -q false && break
      sleep 5
    done
    docker exec infernix sh -c 'kill -KILL $(pgrep -x infernix-serve | head -1)' 2>/dev/null
    sleep 5
    docker rm -f infernix >/dev/null 2>&1
  fi
  say "step phase $phase: done"
}

# ----------------------------------------------------------------- run
if [ "$DRY" = 1 ]; then
  exec >> "$DIR/anatomy-$DATE.dry-run.log" 2>&1
else
  exec >> "$LOG" 2>&1
fi
say "=== anatomy run, date $DATE, dry_run=$DRY ==="
say "log: $LOG"
guards
estimate

if [ "$DRY" = 1 ]; then
  step_build
  step_smoke
  for ph in A A2 B; do step_phase "$ph"; done
  say "DRY RUN: restore would run start-normal.sh (production, switches off)"
  say "DRY RUN OK"
  exit 0
fi

step_build || on_fail $? "build"
step_smoke || on_fail $? "nsys smoke"
step_phase A  || on_fail $? "phase A"
step_phase A2 || on_fail $? "phase A'"
step_phase B  || on_fail $? "phase B"
restore || on_fail $? "restore"

say "verdict (the pass criteria)"
python3 - "$DATE" "$DIR" <<'PY' || say "  verdict: the CSV check failed"
import csv, pathlib, sys
date, folder = sys.argv[1], pathlib.Path(sys.argv[2])
for phase in ("A", "A2", "B"):
    p = folder / f"anatomy-{date}-{phase}.csv"
    if not p.exists():
        print(f"  phase {phase}: NO CSV"); continue
    rows = list(csv.DictReader(p.open()))
    meas = [r for r in rows if r["kind"] == "measured"]
    ok = [r for r in meas if r["status"] == "ok"]
    print(f"  phase {phase}: {len(ok)}/{len(rows)} requests ok, {len(meas)} measured")
    for r in ok:
        print(f"    {r['class']:8s} {r['decode_tok_s']:>7} tok/s, {r['rounds']:>5} rounds, "
              f"decode {r['decode_ms']} ms")
        if phase == "A" and r["ms_round_device"]:
            print(f"      per round: device {r['ms_round_device']} ms = computed {r['ms_round_computed']}"
                  f" + CPU waits {r['ms_round_wait']}; wall {r['ms_round_wall']} ms,"
                  f" host gap {r['ms_round_host_gap']} ms")
PY
say "  reports (the analysis session runs 'nsys stats' on them, not this run):"
for rep in "$ANATOMY_STATE"/*.nsys-rep; do
  [ -e "$rep" ] || continue
  say "    $rep: $(stat -c %s "$rep") bytes"
done
curl -s -m 5 localhost:8080/metrics | grep -qE '^infernix_requests_running 0$' && say "  engine idle"

say "summary"
for f in "$DIR"/anatomy-"$DATE"-*.csv "$DIR"/anatomy-"$DATE"-startup-*.txt; do
  [ -e "$f" ] && printf '  %s  %s bytes\n' "$f" "$(stat -c %s "$f")"
done
say "  nsys reports:"
ls -la "$ANATOMY_STATE"/*.nsys-rep 2>/dev/null | awk -v d="$ANATOMY_STATE" '{printf "    %s (%.1f MB)\n", d"/"$9, $5/1e6}'
say "  request logs (never published): $(ls -la "$ANATOMY_STATE"/*.jsonl 2>/dev/null | wc -l) files, $(du -sh "$ANATOMY_STATE" 2>/dev/null | awk '{print $1}')"
curl -s -m 5 localhost:8080/health | grep -q '"ok"' && say "engine healthy, production configuration" || say "WARNING: /health is not ok"
say "ALL STEPS DONE"
