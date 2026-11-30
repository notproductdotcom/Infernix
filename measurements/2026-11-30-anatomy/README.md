# 2026-11-30 — decode round anatomy

**What was measured.** Where the time of a decode round goes, on the production configuration (no
`INFERNIX_TMP_*` switch), for two request classes: an `agentic` one at ~118K prompt tokens and a
`short` one at ~5K, 1024 output tokens at temperature 0, one request at a time, each measured
request preceded by the same request unmeasured so its prefix and expert caches are warm. Three
phases: **A** with the engine's decode-round clock (`INFERNIX_TMP_REPLAY_BENCH`, the rounds' device
time and the CPU-expert waits inside it), **A′** the same line with the switch off, **B** the same
engine under `nsys launch --trace=cuda,nvtx,osrt --cuda-graph-trace=node`, one report per measured
request. Rounds are the engine's own `decode` NVTX ranges; the GPU's work in each round is
classified by CUDA-graph membership and kernel name into the design's §8.3 categories.

**Why.** The placement and warming campaign (`../2026-11-30-placement-warming/`) gained nothing, so
the assumption behind it — that the GPU spends much of a round waiting for CPU-served expert misses
— needed to be measured.

**Build.** `infernix:local-sm120a`, fork branch `x3d` at `991ce84f`, CUDA 13.4.3, RTX 5090,
Ryzen 9 9950X3D. Phase B ran from `infernix:profile` (the same image + the Nsight Systems CLI).
No engine code change, no lossy option, one run per class per phase.

**Verdict.**

* The GPU has work to do **98.4 %** of the round; it idles 0.19 ms inside a round (1.4–1.6 %) and the
  host leaves **9 µs** between rounds. Decode here is bound by the GPU, not by the host.
* The GPU waits for the CPU-served experts **5.5–8.5 %** of a round (round clock 5.46 % / 7.56 %;
  nsys 0.78 / 0.90 ms of an 11.6 / 13.7 ms round); 23–24 % of the CPU team's compute is exposed. That
  is the ceiling of the whole CPU-side line of work: about +7 % of tok/s if the waits vanished.
* What the round is really made of is **moving expert weights from RAM into VRAM**: `stage_kernel` +
  the CSF-record expansions + the copy engines' landings. Removing it would buy **+21 % to +28 %**;
  the round's length correlates with it at 0.87–0.94. At 89.3 % / 86.5 % expert hits that is 18 / 35
  experts a round arriving over PCIe, beside 782 / 775 VRAM hits.
* The only other part over the 10 % bar: the **dense projections of the 48 layers** (+12.9 % /
  +11.0 %). Then, below the bar: routed-expert kernels +8.0 % / +5.1 %, the CPU wait +7.0 % / +7.6 %,
  the hyper-connection mixers +6.7 % / +5.9 %, attention +4.3 % / +2.7 %, the DFlash2 proposal
  +3.0 % / +2.8 %, the LM head +3.2 % / +3.0 %, and under 1 % for the commit context, sampling, the
  PLE n-gram gate and the small kernels.

**Caveats carried.** `--cuda-graph-trace=node` inflates absolute times (the proportions are the
result, and they agree with the round clock's absolute CPU-wait time); phase A's rounds are not
production's rounds, because the round clock freezes the draft-length prior; one run per class per
phase, and this machine drifts ±5–11 % between sessions; the categories overlap by design (PDL
chaining, copy engines, the staging fork stream) so their sums are 1.6× the round, and the "gain if
removed" numbers are lower bounds and not additive.

**Files.** `report-2026-11-30.md` (the analysis, with the tables); `scripts/analyze_rounds.py`,
`scripts/make_tables.py`, `scripts/crosscheck.py` (the scripts, run on `nsys export --type sqlite`
outputs); `rounds-<class>.csv` (one row per round: wall, verify width, GPU busy/idle, every
category, the CPU side, the host ranges); `categories.csv`, `by-width.csv`, `kernels-<class>.csv`,
`staging-<class>.csv`, `summary-<class>.json`; `round-clock.csv` (the engine's `replay bench:` lines,
one per request); `crosscheck.csv` and `anatomy-2026-11-30-{A,A2,B}.csv` (the three phases side by
side, one row per request); `anatomy-2026-11-30-startup-{A,A2,B}.txt` (the lines proving which
switches were on); `harness/` (the run script, the request driver, the restart path, the two compose
overrides, the profile Dockerfile, the harness README).

The `.nsys-rep` reports and their SQLite exports are not published, and nothing here contains prompt,
request or response text.
