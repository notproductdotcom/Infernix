# 2026-11-30 — CCD-aware placement and warming of the predicted CPU misses

What the `x3d` branch of Infernix changes on a Ryzen 9 9950X3D + RTX 5090 box, measured.
Model: Swift 1.5 Qwen3.8-Flash-Next NVFP4 Dense8, DFlash2 drafter, nvfp4 KV, 2 lanes, 262K context.
Build `infernix:local-sm120a`, tag `x3d`, commit `991ce84f`, CUDA 13.4.3.

**Verdict: every `INFERNIX_TMP_*` switch stays off.** No placement beat the baseline on decode
beyond this machine's noise, and the warming gate failed, so the warming A/B was never run. No
change to `compose.yaml`, no restart owed.

| measured | result |
|---|---|
| host-time accounting in decode (the branch's first commit, no switch) | a real **host 7.2 %** in decode (peak 11.5), not the 100 % the old log claimed |
| `INFERNIX_TMP_CPU_PLACEMENT=vcache,8` | decode **−0.75 %** pooled over 24 pairs = noise; host 6.5 % vs 7.2 %, 23 of 24 pairs negative — a CPU-usage change, not a speed change |
| `INFERNIX_TMP_CPU_PLACEMENT=ccd,8` | decode **−0.02 %** pooled, with **+4.8 % on the short prose class and −3.7 % on the 118K agentic class** (no positive pair there) |
| `INFERNIX_TMP_CPU_WARM` | **gate failed**: recall 11.8 % (`per_layer 4`, 33 MiB) and 19.3 % (`per_layer 8`, 66 MiB) against a 30 % gate, precision 12.6-15.3 % → the A/B was not run |

## Configuration of the A/B

6 cycles × 3 arms × 4 measured requests, temperature 0, seed 20261130, 1024-token cap, identical
prompts on every arm, arm order rotated each cycle, `--warmup-tokens 1024` after every restart, one
request at a time, production switches (`INFERNIX_TMP_CPU_PLACEMENT`, `INFERNIX_TMP_CPU_WARM`) empty
on the baseline arm. Four prompt classes: short (~5K tokens), code (~7.5K), prose_it (~3.5K),
agentic (~118K, served from the prefix cache). The prompt texts are not published here.

Every restart printed the line that proves the arm: see `startup-lines-2026-11-30.txt` (18 starts,
6 per arm; no `CPU warming` line anywhere).

## Files

| file | what it is |
|---|---|
| `report-2026-11-30.md` | the campaign report: settings, the startup proof, every verdict, the recommended switch values |
| `analysis-placement-2026-11-30.md` | the placement analysis: paired differences per class and cycle, the cold-cache run, the same-output check |
| `analysis-placement-2026-11-30.csv` | the same table machine-readable: one row per (metric, arm, class) |
| `warm-recall-2026-11-30.log` | the output of `tools/expert_cache_replay.warm_recall` on a routing trace of real conversations — the gate that failed |
| `startup-lines-2026-11-30.txt` | the startup lines that prove which switches were active, one pair per arm start |
| `scripts/` | the harness: `ab-driver.py` (restarts per arm, startup check, one CSV row per request), `analyze.py` (paired differences), `start-engine.sh` / `start-normal.sh` (the restart paths), `prod.args` (the production command line) |

## Reproducing

```
./scripts/start-engine.sh --env INFERNIX_TMP_CPU_PLACEMENT=ccd,8
python3 scripts/ab-driver.py --cycles 6 --warmup-tokens 1024 \
    --arm baseline \
    --arm 'ccd8::INFERNIX_TMP_CPU_PLACEMENT=ccd,8' \
    --arm 'vcache8::INFERNIX_TMP_CPU_PLACEMENT=vcache,8'
python3 scripts/analyze.py --csv results-2026-11-30.csv
```

It needs the machine to itself for ~1 h: the driver restarts the engine on every arm, and ends with
`start-normal.sh`.

## Things this campaign did not settle

- **Bit identity across placements.** The arms produced different token sequences in all 24
  comparison cells, with a common prefix of ~8 % of the tokens, and the same output recurs across
  arms and cycles — that reads as the engine's own near-tie flips at temperature 0, not as
  placement, and one run per arm per cycle cannot separate the two.
- **Warming** needs a better predictor than the routing sequence (the design's GPU-side next-layer
  top-16 is the route left); that is kernel work, not a switch.
