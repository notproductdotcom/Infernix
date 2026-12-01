# 2026-12-01 — wider staging window for the expert copy (`INFERNIX_TMP_STAGE_CTAS`)

The copy of the missed experts from RAM into VRAM is the biggest part of a decode round on this box
(2026-11-30 anatomy: `stage_kernel` 3.29 / 5.91 ms of the 11.6 / 13.7 ms round, removal gain
+21 % / +24 %). The kernel ran at ~19 GB/s on a PCIe 5.0 **x16** link with 16 CTAs — a 256 KiB window
of host reads in flight — a count fitted upstream on a **x8** link. Commit `623e4db7` made it a
switch; this campaign measured 16 / 32 / 48 / 64 CTAs on the x16.

**Verdict: no arm wins. The switch stays off, `compose.yaml` is unchanged.** The best pooled mean over
24 paired requests is +1.04 % with t = 0.88 (64 CTAs) against a baseline that spreads 4.7-13.1 %
across cycles by itself; the three arms collapse onto each other (+0.94 / +0.79 / +0.73 %) once the
campaign's one cold-cache run is excluded. Per-round decode time moved by +0.1 / +2.8 / +0.5 % and
the PCIe-served jobs per round by +6 / +16 / +17 %, with signs that flip by class and |t| < 1.5: the
copy got neither faster nor lighter. 16 CTAs are not the limit of this link — the +21…+24 % the
anatomy attached to staging needs **fewer misses** (bigger VRAM frame pool, better admission/eviction,
better miss prediction), not a wider copy window.

Model: Swift 1.5 Qwen3.8-Flash-Next NVFP4 Dense8, DFlash2 drafter, nvfp4 KV, 2 lanes, 262K context,
on a Ryzen 9 9950X3D + RTX 5090 32 GB. Build `infernix:local-sm120a`, tag `origin/x3d`, commit
`623e4db7`, CUDA 13.4.3. No engine code changed, no lossy option, memory limits untouched.

## Configuration of the A/B

6 cycles × 4 arms × 4 measured requests, temperature 0, seed 20261130, 1024-token output cap,
identical prompts on every arm, arm order rotated each cycle, `--warmup-tokens 1024` after every
restart, one request at a time. Classes: `short` (~5K tokens), `code` (~7.5K), `prose_it` (~3.5K),
`agentic` (~118K, served from the prefix cache). Prompt texts are not published. A/B
2026-12-01T00:05:45Z → 00:33:24Z.

All arms ran on the same build; the 24 startup lines in `startup-lines-2026-12-01.txt` are the proof
(6 per arm: every switched start printed `temporary switches | INFERNIX_TMP_STAGE_CTAS=<n>`, every
baseline start printed none — the driver stops a campaign on a mismatch).

| arm | switch | stage CTAs / window of host reads | decode tok/s, pooled 24 pairs |
|---|---|---|---|
| `baseline` | none | 16, 256 KiB | — |
| `stage32` | `INFERNIX_TMP_STAGE_CTAS=32` | 32, 512 KiB | +0.26 % (t +0.11, 13/11) |
| `stage48` | `INFERNIX_TMP_STAGE_CTAS=48` | 48, 768 KiB | +0.41 % (t +0.22, 15/9) |
| `stage64` | `INFERNIX_TMP_STAGE_CTAS=64` | 64, 1 MiB | +1.04 % (t +0.88, 13/11) |

## Files

| file | what it is |
|---|---|
| `report-2026-12-01-stage-ctas.md` | the campaign report: hypothesis, verdict, every table's reading, the cold-cache caveat, the run check |
| `analysis-stage-ctas-2026-12-01.md` | the full paired tables (decode + acceptance, CPU-served, hit rate, prefill, TTFT, host, per-round counts) |
| `analysis-stage-ctas-2026-12-01.csv`, `analysis-stage-ctas-secondary-2026-12-01.csv` | the same, machine-readable: one row per (metric, arm, class) |
| `analysis-rounds-2026-12-01.csv` | per round: rounds, jobs / hits / CPU-served / PCIe-served, tokens and ms a round |
| `results-2026-12-01.csv` | the campaign's per-request rows (counts and timings only, no request text) |
| `startup-lines-2026-12-01.txt` | the 24 startup lines proving which switch was active |
| `scripts/` | the harness: `window.sh` (the run: guards, state backup/restore, restarts), `ab-driver.py` (per-arm restart, startup proof, one CSV row per request), `analyze.py` / `analyze-pool.py` / `analyze-rounds.py` (the analysis), `start-engine.sh` / `start-normal.sh` (the restart paths), `live-check.py`, `prod.args` |

## Reproducing

```
./scripts/window.sh --resume --backup state-backup-2026-12-01 --cycles 6 --warmup-tokens 1024 \
    --arm baseline \
    --arm 'stage32::INFERNIX_TMP_STAGE_CTAS=32' \
    --arm 'stage48::INFERNIX_TMP_STAGE_CTAS=48' \
    --arm 'stage64::INFERNIX_TMP_STAGE_CTAS=64'

python3 scripts/analyze.py      --csv results-2026-12-01.csv --metrics decode_tok_s
python3 scripts/analyze-pool.py --date 2026-12-01 --ctas 32,48,64
python3 scripts/analyze-rounds.py --date 2026-12-01
```

It needs the machine to itself for ~30 min, and the prompts are not included.
