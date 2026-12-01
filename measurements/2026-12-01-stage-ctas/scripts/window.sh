#!/usr/bin/env bash
# window.sh - the x3d measurement window: a routing trace of real traffic, the placement A/B, and the
# production state put back at the end. Detached, machine free:
#
#   cd /l33tcore/l33t-Engines/Infernix/tuning/x3d
#   setsid nohup ./window.sh >/dev/null 2>&1 &
#   tail -f window-<date>.log                       (window-smoke.log in smoke mode)
#
# Modes
#   (none)       full window:  1 save state | 2 start-trace.sh | 3 trace-workload.py | 4 start-normal.sh
#                              | 5 the A/B | 6 restore the state + start-normal.sh
#   --resume     the A/B (5) and the final restore (6) only - what a window that died at step 5 needs
#   --smoke      the resume path, small and fast: 1 cycle, the arms, one 64-token request per arm, no
#               warm-up. Runs every real step: restart per arm with its switches, /health, the
#               startup-log check of the arm's switches, the request, the CSV row, start-normal.sh,
#               and the restore (stop, copy back from the backup, start). Ends the log with
#               `SMOKE OK` or `SMOKE FAILED: <step>`. Writes results-smoke.csv, window-smoke.log,
#               and replaces both at every smoke run.
#
# Options   --arm SPEC (repeatable) | --new-backup | --backup DIR | --cycles N | --warmup-tokens N
#           --date TAG | --dry-run | --help
#
#   --arm SPEC   one arm of the A/B, ab-driver.py's format: a bare name is the baseline, `name::KEY=VALUE`
#               is a switched arm. Repeat it for every arm; it replaces the default placement arms.
#   --new-backup with --smoke: write a FRESH state backup to state-backup-<date>/ (refuses if it exists),
#               use it for the restore, and put the state back from it at the end. Without it the smoke
#               run reads the newest existing backup, as --resume does.
#   --dry-run   runs the guards, prints the plan, the exact A/B command line and the duration
#               estimate, then stops: no engine contact, no restart, no copy
#
# The state backup folder (state-backup-<date>/)
#   full run, smoke --new-backup   writes it, and refuses to start if it already exists: a run never
#               writes into an existing backup folder, and never into the live state folder
#   resume, smoke   reads it, never writes it: it must exist with both state files, its two files are
#               fingerprinted (size + mtime) before the A/B and checked again at the end
#
# A failing step stops the run and reports the command's real exit code; the engine is put back on the
# production configuration, and in smoke mode the state is restored too. `*.cpu-rates` is never
# touched: it keeps one measured speed per placement, and the new ones must stay. Touch STOP in this
# folder to end the A/B between runs.
set -euo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$(dirname "$DIR")")                  # the engine folder (compose.yaml)
CACHE_HOST="/work/l33thub/Models/Cache"              # = /state in the container
STATE_FILES=(infernix-swift.prefix-cache infernix-swift.expert-state)
PY=${PYTHON:-python3}
API="http://127.0.0.1:${INFERNIX_HOST_PORT:-8080}"
RESTART_MEASURED_S=25                                # 17 s from `restart:` to `/health ok` on this box

DATE=$(date +%F)
MODE=full
DRY=0
CYCLES=""
WARMUP_TOKENS="${WARMUP_TOKENS:-0}"
BACKUP=""
TAG=""
NEWBACKUP=0
ARMS_OVERRIDE=()

need_arg() { [ "$#" -ge 2 ] && [ -n "$2" ] || { printf 'window.sh: %s chiede un valore\n' "$1" >&2; exit 2; }; }
usage() { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//;$d'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --resume)        MODE=resume; shift ;;
    --smoke)         MODE=smoke; shift ;;
    --backup)        need_arg "$@"; BACKUP=$2; shift 2 ;;
    --cycles)        need_arg "$@"; CYCLES=$2; shift 2 ;;
    --warmup-tokens) need_arg "$@"; WARMUP_TOKENS=$2; shift 2 ;;
    --date)          need_arg "$@"; TAG=$2; shift 2 ;;
    --arm)           need_arg "$@"; ARMS_OVERRIDE+=("$2"); shift 2 ;;
    --new-backup)    NEWBACKUP=1; shift ;;
    --dry-run)       DRY=1; shift ;;
    -h|--help)       usage; exit 0 ;;
    *) printf 'window.sh: opzione sconosciuta: %s (--help)\n' "$1" >&2; exit 2 ;;
  esac
done

if [ -z "$CYCLES" ]; then
  if [ "$MODE" = smoke ]; then CYCLES=1; else CYCLES=6; fi
fi

# the arms: a bare name is the baseline, `name::KEY=VALUE` is a switched arm (ab-driver.py's format)
ARMS=(baseline
      'ccd8::INFERNIX_TMP_CPU_PLACEMENT=ccd,8'
      'vcache8::INFERNIX_TMP_CPU_PLACEMENT=vcache,8')
if [ "${#ARMS_OVERRIDE[@]}" -gt 0 ]; then ARMS=("${ARMS_OVERRIDE[@]}"); fi
BASELINE=baseline
WORKLOAD_ARGS=(--tokens 30000 --synth-agentic 0 --code-rounds 0 --prose-rounds 0 --short-rounds 0)
AB_EXTRA=()
if [ "$MODE" = smoke ]; then
  AB_EXTRA=(--requests 1 --max-tokens 64 --no-warmup)
fi

if [ "$MODE" = smoke ]; then
  WLOG="$DIR/window-smoke.log"
  RESULTS=smoke
else
  WLOG="$DIR/window-$DATE.log"
  RESULTS=${TAG:-$DATE}
fi

# who writes the backup: the full window, and a smoke run asked for a fresh one
WRITE_BACKUP=0
if [ "$MODE" = full ]; then WRITE_BACKUP=1; fi
if [ "$MODE" = smoke ] && [ "$NEWBACKUP" = 1 ]; then WRITE_BACKUP=1; fi
if [ "$NEWBACKUP" = 1 ] && [ "$MODE" = resume ]; then
  printf 'window.sh: --new-backup vale solo con --smoke (--resume legge il backup, non lo scrive)\n' >&2
  exit 2
fi

newest_backup() {
  local d best=""
  for d in "$DIR"/state-backup-*; do
    [ -d "$d" ] || continue
    if [ -z "$best" ] || [[ "$d" > "$best" ]]; then best=$d; fi
  done
  printf '%s' "$best"
}

if [ -z "$BACKUP" ]; then
  if [ "$WRITE_BACKUP" = 1 ]; then BACKUP="$DIR/state-backup-$DATE"; else BACKUP=$(newest_backup); fi
fi
case "$BACKUP" in /*) ;; *) BACKUP="$DIR/$BACKUP" ;; esac

say() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$WLOG"; }
die() { say "FALLO: $*"; say "il run non parte: nulla e' stato toccato"; exit 2; }

# --- guards: who may write the backup folder -------------------------------------------------------
guard_backup() {
  case "$BACKUP" in
    "$CACHE_HOST"|"$CACHE_HOST"/*)
      die "il backup non puo' stare in $CACHE_HOST: li' c'e' lo stato vivo del motore" ;;
  esac
  if [ "$WRITE_BACKUP" = 1 ]; then
    if [ -e "$BACKUP" ]; then
      die "il run completo dovrebbe scrivere il backup in $BACKUP, che esiste gia': nessun run scrive \
in una cartella di backup esistente (riprendi con --resume, o scegli --backup <cartella nuova>)"
    fi
    return 0
  fi
  if [ -z "$BACKUP" ] || [ ! -d "$BACKUP" ]; then
    die "modalita' $MODE: legge lo stato da $BACKUP e non lo scrive mai, ma la cartella non esiste \
(state-backup-<date>/ accanto a window.sh, o --backup <cartella>)"
  fi
  local f
  for f in "${STATE_FILES[@]}"; do
    if [ ! -s "$BACKUP/$f" ]; then
      die "modalita' $MODE: $BACKUP/$f manca o e' vuoto: non c'e' niente da ripristinare, e la cartella \
di backup non viene mai scritta da questo script"
    fi
  done
}

backup_fingerprint() {
  local f
  for f in "${STATE_FILES[@]}"; do
    if [ -e "$BACKUP/$f" ]; then stat -c '%n %s %y' "$BACKUP/$f"; else printf '%s MANCANTE\n' "$f"; fi
  done
}
BACKUP_FP=""
snapshot_backup() { BACKUP_FP=$(backup_fingerprint); }
check_backup_untouched() {
  local now; now=$(backup_fingerprint)
  if [ "$now" != "$BACKUP_FP" ]; then
    say "ATTENZIONE: il backup in $BACKUP e' cambiato durante il run, non deve succedere:"
    printf '%s\n' "$now" | tee -a "$WLOG"
    return 1
  fi
  say "backup intatto: $(printf '%s' "$now" | tr '\n' ';')"
  return 0
}

# --- the steps -------------------------------------------------------------------------------------
restore_prod() {
  say "ripristino la configurazione di produzione (start-normal.sh)"
  if "$DIR/start-normal.sh" >>"$WLOG" 2>&1; then
    say "motore di nuovo in produzione (/health ok)"
  else
    say "ATTENZIONE: start-normal.sh e' fallito, il motore NON e' in produzione: vedi $WLOG e x3d-start.log"
  fi
}

restore_state() {
  local f need free
  need=$(stat -c %s "${STATE_FILES[@]/#/$BACKUP/}" | awk '{s+=$1} END {print s+0}')
  free=$(df -B1 -P "$CACHE_HOST" 2>/dev/null | awk 'NR == 2 {print $4}' || true)
  if [ -n "$free" ] && [ "$free" -lt $((need + 104857600)) ]; then
    say "FALLO: spazio libero in $CACHE_HOST: $free byte, ne servono $((need + 104857600))"
    return 1
  fi
  say "fermo il motore per rimettere lo stato di produzione (docker compose stop -t 120)"
  if ! ( cd "$ROOT" && docker compose stop -t 120 infernix ) >>"$WLOG" 2>&1; then
    say "FALLO: docker compose stop. Il motore puo' essere su': lo stato NON e' stato ripristinato,"
    say "il backup resta in $BACKUP. Ripetere a mano: stop, copia, ./start-normal.sh"
    return 1
  fi
  for f in "${STATE_FILES[@]}"; do
    # the cache dir is ours, the files are the engine's (root): replace them, do not overwrite in place.
    # cp -p keeps the backup's size and mtime, so the restored file is checkable against the backup.
    if rm -f "$CACHE_HOST/$f" && cp -p "$BACKUP/$f" "$CACHE_HOST/$f" && chmod 644 "$CACHE_HOST/$f"; then
      say "ripristinato $f ($(du -h "$CACHE_HOST/$f" | cut -f1))"
    else
      say "FALLO: ripristino di $f"
      return 1
    fi
  done
  say "*.cpu-rates non toccato: tiene la velocita' misurata di ogni placement, anche i nuovi"
}

verify_restored() {
  local f b c ok=1
  for f in "${STATE_FILES[@]}"; do
    b=$(stat -c '%s %y' "$BACKUP/$f" 2>/dev/null || echo mancante)
    c=$(stat -c '%s %y' "$CACHE_HOST/$f" 2>/dev/null || echo mancante)
    say "stato $f: backup [$b] | in uso [$c]"
    if [ "$b" != "$c" ]; then ok=0; fi
  done
  if [ "$ok" = 1 ]; then
    say "stato ripristinato: dimensioni e tempi identici al backup"
  else
    say "ATTENZIONE: stato ripristinato diverso dal backup, confronta le due righe per file"
    return 1
  fi
}

final_check() {
  local envs h
  envs=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' infernix 2>/dev/null \
         | grep -E '^INFERNIX_TMP[A-Z_]*=.+' || true)
  if [ -n "$envs" ]; then
    say "ATTENZIONE: switches ancora attivi nel contenitore: $(printf '%s' "$envs" | tr '\n' ' ')"
    return 1
  fi
  say "switches spenti: $(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' infernix 2>/dev/null \
      | grep -E '^INFERNIX_TMP' | tr '\n' ' ')"
  h=$(curl -fsS -m 5 "$API/health" 2>/dev/null || true)
  case "$h" in
    *'"ok"'*) say "motore in produzione e sano: $h" ;;
    *) say "ATTENZIONE: /health non risponde: '$h'"; return 1 ;;
  esac
  check_backup_untouched
  verify_restored
}

fail_path() {
  local label=$1 rc=$2
  trap - ERR
  say "la sessione di misura si ferma qui."
  if [ "$MODE" = smoke ]; then
    # the smoke run must leave a clean machine: state back from the backup, then the engine up again
    say "modalita' smoke: ripristino anche lo stato di produzione (stop, copia dal backup, riavvio)"
    restore_state || true
  fi
  restore_prod
  check_backup_untouched || true
  if [ "$MODE" = smoke ]; then
    verify_restored || true
    say "SMOKE FAILED: $label"
  else
    say "STATO NON RIPRISTINATO: i file in $CACHE_HOST sono quelli della misura, il backup e' in $BACKUP"
    say "fine: $WLOG"
  fi
  exit "$rc"
}

on_err() {
  local rc=$?
  say "FALLO: comando in window.sh uscito con exit $rc: $BASH_COMMAND"
  fail_path "passo non previsto ($BASH_COMMAND)" "$rc"
}
trap on_err ERR

step() {
  local label=$1; shift
  say "--- inizio: $label"
  local rc=0
  "$@" >>"$WLOG" 2>&1 || rc=$?
  if [ "$rc" -ne 0 ]; then
    say "FALLO: $label (exit $rc)"
    say "comando: $*"
    fail_path "$label" "$rc"
  fi
  say "--- ok: $label"
}

save_state() {
  mkdir -p "$BACKUP"
  local f
  for f in "${STATE_FILES[@]}"; do
    if [ ! -e "$CACHE_HOST/$f" ]; then
      say "ATTENZIONE: $CACHE_HOST/$f non c'e' (il motore non l'ha ancora scritta)"
      return 1
    fi
    say "backup di $f ($(du -h "$CACHE_HOST/$f" | cut -f1))"
    docker cp "infernix:/state/$f" "$BACKUP/$f" || return 1
  done
  say "stato di produzione salvato in $(basename "$BACKUP")"
}

# --- the A/B command line, built once ---------------------------------------------------------------
ARM_ARGS=()
for a in "${ARMS[@]}"; do ARM_ARGS+=(--arm "$a"); done
AB_CMD=("$PY" "$DIR/ab-driver.py" --cycles "$CYCLES" --temp 0 --date "$RESULTS" \
        --baseline "$BASELINE" "${AB_EXTRA[@]+"${AB_EXTRA[@]}"}")
if [ "${#AB_EXTRA[@]}" -eq 0 ]; then AB_CMD+=(--warmup-tokens "$WARMUP_TOKENS"); fi
AB_CMD+=("${ARM_ARGS[@]}")

# --- go --------------------------------------------------------------------------------------------
if [ "$MODE" = smoke ]; then
  : >"$WLOG"
  rm -f "$DIR/results-smoke.csv"
fi
say "=== finestra di misura x3d, modalita' $MODE ($DATE) ==="
say "backup stato: $BACKUP ($([ "$WRITE_BACKUP" = 1 ] && echo 'scritto da questo run' || echo 'letto, mai scritto'))"
say "bracci: ${ARMS[*]} - baseline: $BASELINE - cicli: $CYCLES - warm-up: \
$([ "${#AB_EXTRA[@]}" -gt 0 ] && echo 'nessuno (smoke)' || echo "$WARMUP_TOKENS tokens")"
if [ "$MODE" = full ]; then say "traffico: ${WORKLOAD_ARGS[*]}"; fi
say "A/B: ${AB_CMD[*]}"

guard_backup
say "guardie ok"

# estimate: the driver's own numbers, with this machine's measured restart instead of its 150 s
AB_EST=$("$PY" "${AB_CMD[@]:1}" --print-estimate 2>>"$WLOG" || true)
AB_RUNS=$(sed -n 's/^[0-9]* cycles x [0-9]* arms = \([0-9]*\) runs.*/\1/p' <<<"$AB_EST")
AB_REQ=$(sed -n 's/^per run: restart ~[0-9]* s, measured requests ~\([0-9]*\) s.*/\1/p' <<<"$AB_EST")
AB_WARM=$(sed -n 's/^per run: .*warm-up ~\([0-9]*\) s$/\1/p' <<<"$AB_EST")
AB_MIN_DRIVER=$(sed -n 's/^minutes: \([0-9]*\)$/\1/p' <<<"$AB_EST")
AB_RUNS=${AB_RUNS:-$((CYCLES * ${#ARMS[@]}))}; AB_REQ=${AB_REQ:-0}; AB_WARM=${AB_WARM:-0}
AB_MIN_DRIVER=${AB_MIN_DRIVER:-$((AB_RUNS * 3))}
AB_MIN=$(( (AB_RUNS * (RESTART_MEASURED_S + AB_REQ + AB_WARM) + 5 + 59) / 60 ))

TR_MIN=0
if [ "$MODE" = full ]; then
  TR_MIN=$("$PY" "$DIR/trace-workload.py" --plan-only "${WORKLOAD_ARGS[@]}" 2>>"$WLOG" \
           | awk -F': ' '/^minutes/{print $2}') || true
  TR_MIN=${TR_MIN:-8}
  TR_MIN=$((TR_MIN * 2))                              # the traffic estimate counts one lane at a time
fi
TOT=$TR_MIN
if [ "$MODE" = full ]; then
  TOT=$((TOT + AB_MIN + 15))                          # + i restart fuori dal driver + le copie
  EXTRA_MIN=15
else
  EXTRA_MIN=2                                         # + stop, copia dello stato, riavvio
  if [ "$WRITE_BACKUP" = 1 ]; then EXTRA_MIN=4; fi    # + il docker cp dello stato vivo
  TOT=$((TOT + AB_MIN + EXTRA_MIN))
fi
if [ "$MODE" = full ]; then
  say "durata stimata: ${TR_MIN} min di traffico + ${AB_MIN} min di A/B = ~${TOT} min (~$((TOT / 60)) h \
$((TOT % 60)) m), fine prevista ~$(date -u -d "+${TOT} minutes" +%FT%TZ)"
else
  say "durata stimata: ${AB_MIN} min di A/B + ${EXTRA_MIN} min tra backup dello stato, stop, copia e riavvio = \
~${TOT} min, fine prevista ~$(date -u -d "+${TOT} minutes" +%FT%TZ)"
fi
say "il driver da' $(printf '%s' "$AB_EST" | tr '\n' ';' | sed 's/;$//') - qui il restart misurato \
su questa macchina e' ~$RESTART_MEASURED_S s, il driver ne assume 150"

if [ "$DRY" = 1 ]; then
  say "dry run: guardie e stima ok, nessun passo eseguito (nessun restart, nessuna copia)"
  if [ "$MODE" = full ]; then
    say "passi: 1 salvataggio stato -> 2 start-trace.sh -> 3 trace-workload.py -> 4 start-normal.sh -> \
5 A/B -> 6 ripristino stato + start-normal.sh"
  elif [ "$WRITE_BACKUP" = 1 ]; then
    say "passi: 0 salvataggio stato nuovo in $BACKUP -> 5 A/B (ab-driver.py) -> 6 ripristino stato \
(stop, cp dal backup, start-normal.sh) -> verifica finale"
  else
    say "passi: 5 A/B (ab-driver.py) -> 6 ripristino stato (stop, cp dal backup, start-normal.sh) -> \
verifica finale"
  fi
  exit 0
fi

if [ "$WRITE_BACKUP" = 1 ]; then
  step "salvataggio dello stato di produzione (motore in corso)" save_state
  snapshot_backup
fi
if [ "$MODE" = full ]; then
  step "2/6 avvio con --route-trace" "$DIR/start-trace.sh"
  TRACE=$(grep -o '/state/routes-[0-9A-Za-z._-]*' "$WLOG" | tail -1 || true)
  say "traccia: $TRACE (sul host: $CACHE_HOST/routes-*.bin)"
  step "3/6 traffico di lavoro (trace-workload.py)" "$PY" "$DIR/trace-workload.py" "${WORKLOAD_ARGS[@]}"
  step "4/6 stop della traccia, motore in produzione" "$DIR/start-normal.sh"
  step "5/6 A/B del placement (ab-driver.py, $CYCLES cicli x ${#ARMS[@]} bracci)" "${AB_CMD[@]}"
else
  if [ "$WRITE_BACKUP" = 0 ]; then snapshot_backup; fi
  step "5/6 A/B (ab-driver.py, $CYCLES cicli x ${#ARMS[@]} bracci)" "${AB_CMD[@]}"
fi
step "6/6 ripristino dello stato di produzione" restore_state
step "riavvio finale in produzione" "$DIR/start-normal.sh"
step "verifica finale (switches spenti, /health, backup intatto, stato = backup)" final_check

if [ "$MODE" = smoke ]; then
  say "SMOKE OK"
else
  say "fine: analisi in sessione 3 (recall dal trace + analyze.py --csv results-$RESULTS.csv)"
fi
