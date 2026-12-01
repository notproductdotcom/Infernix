# Stage-CTA campaign — 2026-12-01 (session 7)

Model: Swift 1.5 Qwen3.8-Flash-Next NVFP4 Dense8, DFlash2 drafter, nvfp4 KV, 2 lanes, 262K context.
Hardware: Ryzen 9 9950X3D, RTX 5090 32 GB on PCIe 5.0 **x16**, 62 GB RAM, CachyOS.
Build under measure: `infernix:local-sm120a`, tag `origin/x3d`, commit `623e4db7`, built
2026-12-01T00:38:04+01:00, CUDA 13.4.3, port 8080. No engine code was changed, no lossy option was
used, `mem_limit` / `--ram-free-mib` / `--host-context-mib` / the profiles were untouched.

## What was measured, and why

The 2026-11-30 anatomy of a decode round put the biggest single share of it in copying the missed
experts from RAM into VRAM: `stage_kernel` 3.29 ms (agentic) / 5.91 ms (short), plus the copy
engines' landings 1.70 / 2.75 ms, correlation with the round's wall 0.94 / 0.87, and a removal gain
of **+21 % / +24 %** of decode tok/s. The stage kernel ran at ~19 GB/s on this box's **x16** link.
Its CTA count — 16 CTAs, i.e. a 256 KiB window of host reads in flight — was fitted upstream on a
**x8** link, where 16 CTAs filled it and 32 measured −1.7 %. `origin/x3d` commit `623e4db7` turned it
into a switch, `INFERNIX_TMP_STAGE_CTAS=<n>` (1-170, default 16, same bits: the kernel strides by
`gridDim.x`).

**Hypothesis:** a wider window of host reads saturates the x16 link better, so the copy of missed
experts finishes sooner and the round gets shorter.

| arm | switch | stage CTAs / window of host reads |
|---|---|---|
| `baseline` | none (production) | 16 (the engine's default), 256 KiB |
| `stage32` | `INFERNIX_TMP_STAGE_CTAS=32` | 32, 512 KiB |
| `stage48` | `INFERNIX_TMP_STAGE_CTAS=48` | 48, 768 KiB |
| `stage64` | `INFERNIX_TMP_STAGE_CTAS=64` | 64, 1 MiB |

## Verdict: no arm wins. `INFERNIX_TMP_STAGE_CTAS` stays off.

Nothing beat the baseline beyond this machine's noise. The best pooled mean over the 24 paired
requests (4 classes × 6 cycles) is **+1.04 % with t = 0.88** (`stage64`), signs 13 ahead / 11 behind;
the baseline's own spread across cycles is 4.7 % (code) to 13.1 % (short), so a ~1 % mean is not a
difference. Excluding the one cold-cache run (below) the three arms collapse onto each other: +0.94 /
+0.79 / +0.73 % (32 / 48 / 64 CTAs), all with balanced signs.

The round clock agrees: per-round decode ms moved by +0.1 % / +2.8 % / +0.5 % (32 / 48 / 64) and the
PCIe-served jobs per round by +6 % / +16 % / +17 %, both with signs that flip by class and |t| < 1.5 —
the copy of the missed experts did **not** get faster, and it did **not** change how many experts
arrive over PCIe. So the staging window at 16 CTAs is not the limit on this box, and the anatomy's
+21…+24 % (which is what you get if staging disappears *entirely*) is not reachable by widening it:
that gain needs fewer misses (a bigger VRAM frame pool, better admission/eviction, a better miss
predictor), not a wider copy.

Consequences: no value recommended, `compose.yaml` unchanged, no confirmation run on the anatomy
harness. Every `INFERNIX_TMP_*` switch is empty in production.

## Configuration of the A/B

`window.sh --resume --backup state-backup-2026-12-01 --cycles 6 --warmup-tokens 1024` with the four
arms above. A/B 2026-12-01T00:05:45Z → 00:33:24Z (27 min 39 s for 24 runs, ~69 s per run including
the restart), state restore + production restart + final check 00:33:24 → 00:33:44Z.

6 cycles × 4 arms × 4 measured requests, temperature 0, seed 20261130, 1024-token output cap,
identical prompts on every arm, one request at a time, 1024 warm-up tokens after every restart, arm
order rotated each cycle (1: stage64, baseline, stage48, stage32 · 2: baseline, stage64, stage32,
stage48 · 3: stage32, stage64, stage48, baseline · 4: stage32, stage64, baseline, stage48 · 5: stage32,
stage64, stage48, baseline · 6: baseline, stage32, stage64, stage48).

Four prompt classes: `short` (~5K tokens), `code` (~7.5K), `prose_it` (~3.5K), `agentic` (~118K,
served from the prefix cache). The prompt texts are not published.

**The arms really ran:** 24 startup lines, 6 per arm — every switched start printed
`temporary switches | INFERNIX_TMP_STAGE_CTAS=<n>` with its own number, every baseline start printed
no switch line (see `startup-lines-2026-12-01.txt`). `ab-driver.py`'s `check_startup` enforces that
before an arm's first request. All 120 CSV rows carry `engine_commit = 623e4db7` and `status = ok`;
the campaign log has no errors after the run's start.

## Primary result: decode tok/s, paired inside each cycle

`analyze.py --csv results-2026-12-01.csv --metrics decode_tok_s` — full table in
`analysis-stage-ctas-2026-12-01.md` / `.csv`. Means and paired statistics per arm × class:

| arm | class | base mean | arm mean | mean % | t | signs | worst pair |
|---|---|---|---|---|---|---|---|
| stage32 | agentic | 161.6 | 161.7 | +0.1 % | +0.02 | 3/3 | −5.9 % (c4) |
| stage32 | code | 154.8 | 155.8 | +0.6 % | +0.56 | 4/2 | −2.5 % (c4) |
| stage32 | prose_it | 157.6 | 158.5 | +0.6 % | +0.37 | 3/3 | −3.0 % (c3) |
| stage32 | short | 167.7 | 166.4 | −0.4 % | −0.22 | 3/3 | −13.2 % (c1) |
| stage48 | agentic | 161.6 | 161.4 | −0.0 % | −0.05 | 3/3 | −8.0 % (c1) |
| stage48 | code | 154.8 | 155.8 | +0.7 % | +0.67 | 5/1 | −3.7 % (c2) |
| stage48 | prose_it | 157.6 | 161.5 | **+2.5 %** | **+1.63** | 5/1 | −3.5 % (c2) |
| stage48 | short | 167.7 | 164.6 | −1.5 % | −0.59 | 2/4 | −10.0 % (c5) |
| stage64 | agentic | 161.6 | 162.7 | +0.8 % | +0.29 | 3/3 | −5.5 % (c3) |
| stage64 | code | 154.8 | 156.3 | +1.0 % | +0.54 | 3/3 | −5.2 % (c4) |
| stage64 | prose_it | 157.6 | 159.5 | +1.3 % | +0.61 | 4/2 | −7.1 % (c2) |
| stage64 | short | 167.7 | 169.1 | +1.1 % | +0.31 | 3/3 | −6.5 % (c5) |

Pooled over the 24 pairs per arm:

| arm | CTAs | n | base | arm | mean % | t | signs |
|---|---|---|---|---|---|---|---|
| stage32 | 32 | 24 | 160.4 | 160.6 | +0.26 % | +0.11 | 13/11 |
| stage48 | 48 | 24 | 160.4 | 160.8 | +0.41 % | +0.22 | 15/9 |
| stage64 | 64 | 24 | 160.4 | 161.9 | +1.04 % | +0.88 | 13/11 |

The bar used here is |t| ≥ 3, all 6 pairs on one side, and a mean gain above the baseline's own spread
— on **every** class. No arm passes on any class. The best single cell, `stage48` on `prose_it`
(+2.5 %, 5/1), is well inside that class's own 7.0 % spread.

Baseline's own spread across cycles (the noise to beat): agentic 11.2 %, code 4.7 %, prose_it 7.0 %,
short 13.1 %.

Dose-response (does the effect grow with the CTA count?): pooled mean % 0.26 → 0.41 → 1.04, pooled
per class: agentic 0.1 → −0.0 → 0.8, code 0.6 → 0.7 → 1.0, prose_it 0.6 → 2.5 → 1.3 (peak at 48),
short −0.4 → −1.5 → 1.1. Only `code` is monotone; the pooled tilt is 0.8 % across a quadrupling of the
window and it does not survive the cold-cache exclusion below. There is no dose-response worth
following, and no peak to chase.

## The cold-cache run, and the robustness check

Cycle 1's `stage64` run started with a cold prefix cache: all four of its classes report
`cached_tokens = 0` (every other measured row in the campaign hits 117 744 / prompt). That run alone
drives `stage64`'s prefill/TTFT/host means (agentic TTFT 11 917 ms vs the baseline's 135 ms mean,
host 32.9 % vs 8.1 %, prefill 9 881 tok/s): a full 118K prefill is host- and PCIe-heavy, it is a
cache state, not a stage-CTA effect. Its `decode_tok_s` is measured on the decode window only, so the
primary table is unaffected.

Re-running the pooled pairs on cycles 2-6 only:

| arm | decode tok/s | acceptance | host % |
|---|---|---|---|
| stage32 | +0.94 % (t +1.08, 11/9) | +0.35 % (t +0.18) | −2.45 % (t −1.33) |
| stage48 | +0.79 % (t +0.77, 13/7) | +1.83 % (t +0.95) | −1.81 % (t −1.08) |
| stage64 | +0.73 % (t +0.66, 10/10) | +0.53 % (t +0.24) | −3.67 % (t −1.77) |

Three arms, one indistinguishable pile at ~+0.8 %. The "bigger window is better" tilt in the full-data
table is that one cold run.

## Secondary metrics

Paired against the baseline, per class (`--metrics
acceptance_pct,cpu_served_per_1k_routed,expert_hit_pct,prefill_tok_s,ttft_ms,host_pct_mean`), and
`analyze-rounds.py` for the per-round counts (rounds come from the engine's own request log,
`speculative.rounds`; 96/96 rows matched):

| metric | what moved | what it means |
|---|---|---|
| acceptance % | biggest cell `stage48` code +6.3 % (t +1.61, 5/1); the baseline's own spread on code is 21.1 % | noise |
| expert hit % | `stage32` agentic +1.2 % (t +2.36, 6/0 ahead) — the only 6/0 in the campaign, and the expectation was that a wider window does **not** move the hit rate | small, unexplained, no decode counterpart (+0.1 %) |
| CPU-served per 1K routed | `stage32` short +12.0 % (t +1.51), `stage48` code +10.5 % (t +1.26), spread 7.8-40 % | noise |
| jobs per round (routed) | ±5 % with signs flipping by class, |t| ≤ 1.5 | the router is untouched, as expected |
| **PCIe-served jobs per round** | pooled +6.0 % (t −0.16) / +16.0 % (t +1.49) / +16.7 % (t +0.65) for 32/48/64 | the copy traffic did not change |
| **decode ms per round** | pooled +0.1 % / +2.8 % / +0.5 %, signs 2/4-4/2 | the round did not get shorter — the decisive negative |
| prefill tok/s, TTFT (agentic) | only the cold-cache run moves them; cycles 2-6: TTFT −3.7 / −4.9 / +12.5 % | noise |
| host % | 7.3-8.1 % everywhere; cycles 2-6: −2.5 / −1.8 / −3.7 % | noise, no cost and no saving |

The expectation the anatomy set — "a wider window should move the PCIe-served count and the round's
length" — is not met on either count.

## Files

| file | what it is |
|---|---|
| `report-2026-12-01-stage-ctas.md` | this report |
| `analysis-stage-ctas-2026-12-01.md` | the full paired tables (decode + the secondary metrics), with the per-pair rows |
| `analysis-stage-ctas-2026-12-01.csv` | the same, machine-readable: one row per (metric, arm, class) |
| `analysis-stage-ctas-secondary-2026-12-01.csv` | the secondary metrics' rows |
| `analysis-rounds-2026-12-01.csv` | per-round counts (rounds, jobs/hits/cpu/pcie per round, tokens and ms per round) |
| `startup-lines-2026-12-01.txt` | the 24 startup lines that prove which switch was active per arm |
| `results-2026-12-01.csv` | the campaign's per-request rows (counts and timings only, no text) |
| `scripts/` | `ab-driver.py`, `window.sh`, `analyze.py`, `analyze-pool.py`, `analyze-rounds.py`, `start-engine.sh`, `start-normal.sh`, `live-check.py`, `prod.args` |

## Reproducing

```
./window.sh --resume --backup state-backup-2026-12-01 --cycles 6 --warmup-tokens 1024 \
    --arm baseline \
    --arm 'stage32::INFERNIX_TMP_STAGE_CTAS=32' \
    --arm 'stage48::INFERNIX_TMP_STAGE_CTAS=48' \
    --arm 'stage64::INFERNIX_TMP_STAGE_CTAS=64'

python3 analyze.py     --csv results-2026-12-01.csv --metrics decode_tok_s
python3 analyze-pool.py --date 2026-12-01 --ctas 32,48,64      # pooled + gate + dose-response
python3 analyze-rounds.py --date 2026-12-01                    # per-round counts, needs the request log
```

It needs the machine to itself for ~30 min: the driver restarts the engine on every arm and ends with
`start-normal.sh`.

## Run check (what a fresh session verified before analysing)

* `window-2026-12-01.log`: no error after the run's start (00:05:45Z) except one cosmetic shell
  quoting bug in `start-engine.sh` (below); 120 rows `status=ok`, 24/24 cells complete, one engine
  commit on every row.
* 24/24 startup lines present, 6 per arm, matching each arm's requested value.
* Engine back in production: the three `INFERNIX_TMP_*` keys are empty in the container environment,
  `/health` = `{"status":"ok"}`, container healthy.
* State restored from `state-backup-2026-12-01/`: the log's final check shows
  `backup intatto` and both `stato <file>: backup [...] | in uso [...]` pairs identical; verified
  again in this session. `state-backup-2026-11-30/` is untouched.
* Fixed a cosmetic bug in `start-engine.sh`: the `log "restart: ..."` message was split across two
  lines without a continuation, so bash ran the second half as a command
  ("No such file or directory") and logged only half the line. It is one line now; dry-run and a
  sandboxed run (stubbed `docker`/`curl`) show the full `restart: placement='' warm=''
  stage_ctas='48' args='…'` line, a health poll that passes, and no "No such file".
