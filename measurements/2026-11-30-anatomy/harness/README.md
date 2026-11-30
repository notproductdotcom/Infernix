# anatomy — where the time of a decode round goes

The placement and warming A/Bs gained nothing, so the assumption behind them (the GPU spends much of
a round waiting for CPU-served expert misses) was measured here. Measured answer: it waits **5.5-8.5 %**
of a round, the GPU is busy 98.4 % of it, and the round's length is driven by expert weights coming
from RAM. This harness measures, per decode round:

| quantity | where it comes from |
|---|---|
| the round's wall time | the request's decode seconds / the request's decode rounds (`--request-log-jsonl`, `engine_timing.decode`) |
| how much of it the GPU computes | the engine's round clock: device time per round minus the CPU waits inside it (`INFERNIX_TMP_REPLAY_BENCH`) |
| how much the GPU waits for the CPU | the same line: the CPU-expert waits added inside the round |
| how much the host spends between rounds | wall − device (and, as a cross-check, `engine_timing.decode.host_exposed_seconds` and the `throughput` line's `host %`) |
| on what the GPU computes | phase B: one Nsight Systems report per measured request, CUDA graph nodes traced |

The categories are the design's: `docs/maintainer/qwen3_8-flash-next-design.md` §8.3 (K1a…K7b per
layer, and the per-token budget) and §19.2 "Profile at the defaults" (tg512: dense GEMV 5.5 ms,
stage 3.2, CPU wait 2.9, expert kernels 3.5, LM head and router 1.8, small kernels ~2.1, intra-graph
gaps 0.8 — a round of ~19 ms), and `docs/maintainer/dflash.md` (a DFlash2 round: draft 583 µs of
device time, commit context 50 µs).

## Files

| file | what it does |
|---|---|
| `anatomy-run.sh` | the one detached run: guards → image build → nsys smoke → phase A → phase A' → phase B → `start-normal.sh`. Logs every step, prints its estimate, restores production on any failure. `--dry-run`, `--rebuild`, `--date` |
| `anatomy.py` | one phase per call: sends the requests (warm then measured, per class), reads the engine's request log and the round-clock lines, drives `nsys start`/`nsys stop`, writes one CSV row per request |
| `start-anatomy.sh` | the restart path for the three phases: production args + extras + `--env` switches + extra compose files (a copy of `../start-engine.sh` with those two additions) |
| `report-<date>.md` | the result: the round's anatomy, the cross-check with the round clock, the conclusion |
| `scripts/` | the analysis: `analyze_rounds.py` (rounds → categories), `make_tables.py`, `crosscheck.py`, and the per-round CSVs it writes |
| `compose.anatomy.yaml` | override that passes `INFERNIX_TMP_REPLAY_BENCH` through (the production compose.yaml declares only the placement and warming switches) |
| `compose.profile.yaml` | override for phase B: image `infernix:profile` and the engine command wrapped in `nsys launch` |
| `Dockerfile.profile` | `infernix:profile` = the running image + the Nsight Systems CLI from the CUDA apt repository (never touches `infernix:local-sm120a`) |
| `anatomy-<date>.log` | the run's log (UTC); `anatomy-<date>.dry-run.log` for the dry run |
| `anatomy-<date>-<phase>.csv` | one row per request: rates, rounds, device/wait/computed/wall/host-gap per round, experts, drafts, report path |
| `anatomy-<date>-startup-<phase>.txt` | the startup lines that prove what was on in each phase (`temporary switches | INFERNIX_TMP_REPLAY_BENCH=…`) |

## The phases

* **A** — production command line + `INFERNIX_TMP_REPLAY_BENCH=1099511627776` (2^40) +
  `--request-log-jsonl`. At every request's end the engine logs the decode rounds' device time and
  the CPU-expert waits inside it (`release()` in `program_impl.h`, `core/round_clock.h`); the values
  are cumulative since startup, so a request's own share is the delta against the previous line.
* **A'** — the same command line with the switch off. This is the price of the round clock, in
  tok/s, and the arm the absolute numbers of phase A are compared against.
* **B** — the same engine under `nsys launch --trace=cuda,nvtx,osrt --cuda-graph-trace=node`; one
  `nsys start` / `nsys stop` pair around each measured request, reports in `/state/anatomy/`.

Requests: the A/B prompt set's `agentic` (~119K tokens, served from the prefix cache) and `short`
classes, 1024 output tokens, temperature 0, one at a time, production switches (none). Each measured
request is preceded by the same request unmeasured, so its prefix is cached and the expert cache is
warm: the profiles cover decode, not prefill.

## Caveats to carry into the analysis

1. **The replay-bench switch freezes the draft-length control.** `program_impl.h:6802`: with the
   round clock on, `width_cost()` keeps its prior `kWidthCost`, so draft lengths follow acceptance
   only and the MTP width calibration is off. Phase A's rounds are therefore not production's rounds
   — that is exactly why phase A' exists, and why `rounds_by_draft_length` is recorded per request.
2. **The residency is *not* frozen** in phase A: `freeze_after_` is the switch's value, and 2^40 is
   never reached, so admission, eviction and landings run as in production (the log line says
   `residency not frozen`).
3. **`--cuda-graph-trace=node` slows graph launches.** In phase B the absolute times are inflated;
   only the proportions are the result.
4. `nsys launch` rejects `--sample`/`--cpuctxsw` (collection options since nsys 2021.5): `anatomy.py`
   passes them to `nsys start`. CPU sampling and context-switch tracing stay off, which is why the
   phase B container needs no extra capabilities — verified by `anatomy-run.sh`'s smoke step.
5. PID 1 in phase B is nsys, and nsys does not forward SIGTERM (measured: `docker stop` ends in
   SIGKILL). Phase B therefore stops the engine by sending SIGTERM to `infernix-serve` itself, so the
   caches are still saved on the way out.
6. Phase A and phase A' have one run each per class, as in the placement campaign: on this machine
   decode drifts ±5-11 % between sessions, so a single pair is an observation, not a result.

## Use

```fish
cd /l33tcore/l33t-Engines/Infernix/tuning/x3d/anatomy
./anatomy-run.sh --dry-run                       # guards + image build + nsys smoke, no engine contact
setsid nohup ./anatomy-run.sh >/dev/null 2>&1 &   # the run; the machine must be free
tail -f anatomy-(date -u +%F).log                # ends with ALL STEPS DONE
```

Pass criteria (printed by the run at the end): 4 ok requests per phase, phase A's rows carrying
`ms_round_device`/`ms_round_wait`/`ms_round_host_gap`, the startup line
`temporary switches | INFERNIX_TMP_REPLAY_BENCH=1099511627776` present in A and absent in A' and B,
two `.nsys-rep` files written, engine healthy with the production command line at the end.

## The analysis (done: `report-2026-11-30.md`)

Profiles live in `/work/l33thub/Models/Cache/anatomy/` (root-owned, hundreds of MB — never
`cat` them, and never in git). The analysis is in `scripts/`:

```fish
cd /l33tcore/l33t-Engines/Infernix/tuning/x3d/anatomy/scripts
# 1. export each report (the exports are not published either)
docker run --rm -v /work/l33thub/Models/Cache/anatomy:/a:ro -v /tmp/anatomy-sqlite:/w \
  --entrypoint nsys infernix:profile export --type sqlite -o /w/agentic.sqlite \
  /a/<date>-anatomy-B-agentic.nsys-rep
# 2. classify every round, then the tables and the cross-check
python3 analyze_rounds.py /tmp/anatomy-sqlite/agentic.sqlite agentic rounds-agentic.csv > sum-agentic.json
python3 make_tables.py sum-agentic.json sum-short.json .
python3 crosscheck.py .. sum-agentic.json sum-short.json
```

`analyze_rounds.py` documents the round boundaries (the `decode` NVTX range), the graph roles (the
DFlash2 proposal graph is the one with 64 nodes, the commit-context graphs those with ≤ 8) and the
kernel-name → category map, with the categories of the design's §8.3. Nothing prints raw traces.

Publishing follows `../../STATE.md` ("Publish results to the fork"): report, CSVs, scripts, the
round-clock lines, the startup lines — no prompts, no request logs, no `.nsys-rep`, no SQLite.
