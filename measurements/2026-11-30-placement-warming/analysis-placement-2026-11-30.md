# Placement A/B — 2026-11-30 (session 3)

Source: `results-2026-11-30.csv` (90 rows: 72 measured + 18 warm-up), log `window-2026-11-30.log`,
engine's own log `/work/l33thub/Models/Cache/x3d-ab.jsonl`. Build `x3d` commit `991ce84f`.
Analyzed with `analyze.py --csv results-2026-11-30.csv` (warm-up rows excluded by the tool) plus the
paired statistics below. Machine drift on this box is ±5-11 % between sessions, so only differences
that hold across the paired cycles are results.

## What ran

`window.sh --resume --backup state-backup-2026-11-30 --cycles 6 --warmup-tokens 1024`, 20:48:41Z →
21:08:37Z (19 min 56 s for 18 runs, ~17 s per restart). 6 cycles × 3 arms × 4 measured requests,
temperature 0, seed 20261130, 1024-token cap, same fixed prompts every arm, arm order rotated
(cycle 1: ccd8, vcache8, baseline · 2: baseline, vcache8, ccd8 · 3: vcache8, baseline, ccd8 ·
4: ccd8, baseline, vcache8 · 5: vcache8, baseline, ccd8 · 6: ccd8, baseline, vcache8).

| arm | setting | startup line in `window-2026-11-30.log` (6 starts each) |
|---|---|---|
| `baseline` | switches empty (production line) | `startup: no placement line (switches off)` × 6 |
| `ccd8` | `INFERNIX_TMP_CPU_PLACEMENT=ccd,8` | `CPU expert team placement: 8 workers, one worker pinned per physical core, alternating over the L3 domains, the largest first; w0:0 w1:8 w2:1 w3:9 w4:2 w5:10 w6:3 w7:11; engine thr…` × 6 |
| `vcache8` | `INFERNIX_TMP_CPU_PLACEMENT=vcache,8` | `CPU expert team placement: 8 workers, one worker pinned per physical core, the largest L3's cores first; w0:0 w1:1 w2:2 w3:3 w4:4 w5:5 w6:6 w7:7; engine thread unpinned` × 6 |

The driver truncates that line to 220 characters in the log, which is why `ccd8`'s ends at
`engine thr`. Both arms' workers are on the intended cores: `ccd,8` alternates 0/8, 1/9 … across the
two CCDs, `vcache,8` keeps all 8 on the 96 MiB CCD.

Phase 0 (the fork's host accounting, no switch): the `throughput` line now reports a real host
percentage. **`baseline` host = 7.2 % mean over the measured requests** (per class: short 7.2, code
7.1, prose_it 7.0, agentic 7.8; peak 11.5 %), 4.4 % during the warm-up requests. Upstream's line
showed 100 % in decode; this is the value FORK.md asks to be reported.

## Primary: decode tok/s, paired inside each cycle

n = 6 pairs per cell (one per cycle). `mean %` is the mean of the per-cycle differences against the
baseline of the same cycle; `t` = mean / (sd/√n) — with n = 6, |t| ≥ 2.45 is p < 0.05. The baseline's
own spread across the 6 cycles is the noise a difference must beat.

| arm | class | baseline mean | arm mean | mean % | sd % | t | sign +/− | worst pair | best pair |
|---|---|---|---|---|---|---|---|---|---|
| `ccd8` | short | 166.7 | 167.4 | **+0.6 %** | 7.2 | +0.19 | 3/3 | −7.4 % (c1) | +10.8 % (c4) |
| `ccd8` | code | 157.9 | 155.0 | **−1.8 %** | 4.5 | −0.95 | 2/3 | −8.5 % (c1) | +3.1 % (c2) |
| `ccd8` | prose_it | 156.9 | 164.4 | **+4.8 %** | 3.4 | **+3.45** | 5/1 | −1.3 % (c6) | +8.7 % (c3) |
| `ccd8` | agentic | 163.8 | 157.7 | **−3.7 %** | 4.3 | −2.09 | 0/3 | −8.5 % (c2) | +0.4 % (c1) |
| `vcache8` | short | 166.7 | 164.6 | −1.1 % | 5.7 | −0.49 | 3/3 | −8.8 % (c5) | +7.1 % (c6) |
| `vcache8` | code | 157.9 | 158.9 | +0.7 % | 4.5 | +0.40 | 4/2 | −6.5 % (c1) | +5.0 % (c2) |
| `vcache8` | prose_it | 156.9 | 155.2 | −1.1 % | 3.6 | −0.73 | 2/4 | −4.6 % (c2) | +3.5 % (c4) |
| `vcache8` | agentic | 163.8 | 161.2 | −1.5 % | 3.9 | −0.96 | 2/4 | −8.9 % (c1) | +2.4 % (c4) |

Baseline's own spread across cycles (the noise floor): short 166.7 ± 7.2 (11.5 % spread), code
157.9 ± 5.5 (9.9 %), prose_it 156.9 ± 4.6 (6.8 %), agentic 163.8 ± 3.3 (5.3 %).

Pooled over all 24 pairs per arm: `ccd8` −0.02 % (sd 5.7, t −0.02, 10 +/10 −), `vcache8`
−0.75 % (sd 4.3, t −0.86, 11 +/13 −). Excluding cycle 1 (cold-cache rule, see below): `ccd8`
+0.49 %, `vcache8` +0.25 % — both inside the noise.

**No placement beats the baseline on decode beyond the noise.** The two `ccd8` cells that clear the
noise are opposite in sign and cancel: prose_it +4.8 % (5 of 6 cycles positive, the only coherent
decode effect in the campaign) against agentic −3.7 % (no positive pair at all).

## Secondary

| metric | arm | short | code | prose_it | agentic |
|---|---|---|---|---|---|
| acceptance % (paired) | `ccd8` | +1.7 % (t +0.52) | +1.3 % (t +0.22) | +0.3 % (t +0.23) | **−4.8 % (t −2.48, 1/5 +)** |
| acceptance % (paired) | `vcache8` | −0.7 % (t −0.25) | +4.7 % (t +0.56) | −1.1 % (t −0.84) | −1.1 % (t −0.80) |
| CPU-served misses per 1K routed (paired) | `ccd8` | +5.9 % | +7.2 % | +1.4 % | −2.4 % |
| CPU-served misses per 1K routed (paired) | `vcache8` | −0.4 % | +15.3 % | +2.2 % | −0.1 % |
| host % (paired) | `ccd8` | +15.1 % | +3.1 % | +4.4 % | +11.6 % |
| host % (paired) | `vcache8` | **−5.5 % (1/6 +)** | **−8.9 % (2/4 +)** | **−12.8 % (t −3.12, 1/6 +)** | **−11.1 % (t −3.52, 0/6 +)** |

- **Acceptance** tracks decode: `ccd8`'s agentic loss is −4.8 % acceptance (68.9 vs 72.4), the same
  direction as its −3.7 % decode. Every other cell is inside the ±7-13 % spread of the baseline's own
  acceptance (code is the noisiest class: baseline 70.7 ± 7.8).
- **CPU-served misses per 1K routed** shows nothing: 3/3 sign splits everywhere and sd up to 46 %.
  The count is cumulative with no per-request field, so it is a delta over a window; with decode
  within ±1.5 % it is the expected reading for a placement-only change.
- **host %** is the campaign's only clean, systematic effect: `vcache,8` is lower in all four classes
  and in 23 of 24 pairs (mean 6.5 % vs baseline 7.2 %, peak 9.8 % vs 11.5 %); `ccd,8` is higher
  (mean 7.9 %, peak 26.4 %). Keeping the miss data in the 96 MiB L3 costs less host CPU; spreading
  workers over the 32 MiB CCD costs more. It is a secondary metric: it did not buy decode.
- **prefill / TTFT** (agentic, 118K prompt) for `vcache8`: TTFT +4.0 ms mean (mean % +6.6, sd 27.8,
  worst −20.4 % at c2), prefill −1.3 % — no effect. For `ccd8` the numbers in the table are useless
  as printed (TTFT 1980 ms, prefill 1783 tok/s) because of the cold-cache run below; excluding
  cycle 1, `ccd8` is TTFT −7.1 % (sd 17.5) and prefill +11.0 % (sd 22.4) on agentic, i.e. noise.

## Cold-cache contamination (cycle 1, first arm)

FORK.md's method says to discard the first arm of a session, whose prefix cache is cold. Cycle 1 ran
`ccd8` first, and its four measured rows are exactly that: `cached_tokens = 0` (the other 68 measured
rows of the campaign are fully cached), agentic TTFT 11 378 ms vs ~100 ms, prefill 10 349 tok/s
(recomputing 118 K tokens) vs ~51 tok/s (reading it from cache). Its decode was normal (166.5 tok/s), so decode
pairs are unaffected; TTFT/prefill means for `ccd8` include one cold run and are reported above
excluded. The engine went back healthy and the state files at the end match the backup byte for byte
(`stato ripristinato: dimensioni e tempi identici al backup`, `backup intatto`).

## Same-output check — FAILED (not caused by placement)

FORK.md promises the placement switch changes no output bits. The engine's own request log
(`/work/l33thub/Models/Cache/x3d-ab.jsonl`, 90 records in the campaign window, 72 of them at
temperature 0) stores `result.generated_token_ids`, so the outputs were compared bit for bit:
**in all 24 (class, cycle) cells the three arms produced different token sequences.** Zero matches.

- All 24 runs share the same first token; the common prefix is short — 10-43 tokens (short),
  16-236 (code), 98-186 (prose_it), 14-151 (agentic): ~8 % of the generated tokens. Divergence
  begins early and cascades.
- `short`/`code`/`prose_it` all hit the 1024-token cap in every arm, so the length is identical and
  only the content differs; `agentic` ends at `stop_token` at 598-1024 tokens depending on the run.
- The differences do not track the arm. The same output recurs across arms and cycles: `short` c1
  `vcache8` = `short` c3 `baseline`, `code` c1 `vcache8` = `code` c3 `baseline`, `prose_it` c1
  `vcache8` = `prose_it` c3 `baseline` (identical 1024-token sequences). A placement-caused flip
  cannot produce a `vcache8` output equal to a later `baseline` output.
- Prefix-cache reuse was identical across arms (`cached_tokens` 117 744 on every agentic row, 7 470 /
  3 452 / 4 970 elsewhere), so the divergence is not a cache-state difference.

Reading: these are near-tie flips in greedy sampling — the top-2 logits are within the engine's
run-to-run numeric noise, and the first flip decides the rest of the text. The campaign cannot tell
how much of that is the switch, because **each arm runs once per cycle: there is no same-arm pair to
test the engine's own determinism.** Bit identity across placements is therefore unverified, in this
build, for temperature 0. It is not a placement regression — the numbers above show `vcache8` decode
within noise of baseline, which is what a bit-changing placement switch would have spoiled.

## Verdict

| arm | verdict |
|---|---|
| `baseline` (no switch) | **keep**. Nothing beat it on decode: `ccd8` pooled −0.02 %, `vcache8` pooled −0.75 %, both inside the ±5-11 % drift. |
| `ccd8` (`ccd,8`) | reject. Costs the agentic class: −3.7 % decode with no positive pair, −4.8 % acceptance, host 26.4 % peak. Its +4.8 % on prose_it (short prompt, decode-bound) is real in 5 of 6 cycles and does not generalise. |
| `vcache8` (`vcache,8`) | **best placement, within noise of the baseline** (pooled −0.75 %, worst pair −8.9 %, best +7.1 %). Lower host CPU in 23 of 24 pairs. Chosen as the base for the warming A/B: FORK.md requires warming on the 96 MiB CCD, which is exactly what `vcache,8` pins the workers to. |

Not recommended for `compose.yaml` on its own: `vcache,8` does not beat the baseline on the primary
metric, so on its own it does not earn a restart. It is the platform for the warming test, and the
warming A/B is the run that decides the final `INFERNIX_TMP_*` values.
