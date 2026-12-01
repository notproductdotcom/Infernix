#!/usr/bin/env python3
"""x3d A/B analysis: paired differences against the baseline inside each cycle.

    python3 analyze.py                          # results-*.csv, decode_tok_s, temperature 0
    python3 analyze.py --date 2026-11-30 --metrics decode_tok_s,ttft_ms --temp all
    python3 analyze.py --csv results-dryrun.csv

Within a cycle every arm meets the baseline once per class, so the pair is (arm, baseline) in the same
cycle - the machine's drift between cycles cancels out. Reported per arm and per class: number of
pairs, the two means, the mean difference, its standard deviation, the mean relative difference, the
paired t (mean / (sd / sqrt n)), the sign count (pairs ahead / behind), and the worst pair (the
smallest relative difference, with the cycle it came from). The last table shows the baseline's own
spread across cycles, which is the noise a difference has to beat.

With n = 6, a paired t over 3.0 and 6/6 pairs on one side is the usual bar for "beyond the noise" here,
as this machine's session drift is recorded as +/- 5-11 %.
"""
from __future__ import annotations

import argparse
import csv
import math
import pathlib
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_METRICS = ["decode_tok_s", "prefill_tok_s", "ttft_ms", "acceptance_pct",
                   "expert_hit_pct", "cpu_served_per_1k_routed", "host_pct_mean"]
NUMERIC = set(DEFAULT_METRICS) | {"prompt_tokens", "output_tokens", "lane_wait_s", "wall_s"}


def load(paths: list[pathlib.Path]) -> list[dict]:
    rows = []
    for path in paths:
        with path.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r.get("status") != "ok" or r.get("warmup") == "1":
                    continue
                for k in NUMERIC:
                    if r.get(k) not in (None, "", "None"):
                        r[k] = float(r[k])
                rows.append(r)
    return rows


def cell_mean(rows: list[dict], arm: str, cls: str, temp: str, metric: str) -> float | None:
    vals = [r[metric] for r in rows
            if r["arm"] == arm and r["class"] == cls and str(r["temperature"]) == temp
            and isinstance(r.get(metric), float)]
    return statistics.fmean(vals) if vals else None


def pairs(rows: list[dict], arm: str, base: str, cls: str, temp: str, metric: str):
    cycles = sorted({r["cycle"] for r in rows})
    out = []
    for c in cycles:
        sub = [r for r in rows if r["cycle"] == c]
        a = cell_mean(sub, arm, cls, temp, metric)
        b = cell_mean(sub, base, cls, temp, metric)
        if a is None or b is None or b == 0:
            continue
        out.append((c, a, b, a - b, 100.0 * (a - b) / b))
    return out


def pair_stats(p):
    """(mean diff, sd, paired t, pairs ahead, pairs behind) of one arm/class/metric."""
    diffs = [x[3] for x in p]
    m = statistics.fmean(diffs)
    sd = statistics.stdev(diffs) if len(diffs) > 1 else 0.0
    t = (m / (sd / math.sqrt(len(diffs)))) if sd > 0 and len(diffs) > 1 else float("nan")
    return m, sd, t, sum(1 for d in diffs if d > 0), sum(1 for d in diffs if d < 0)


def report(rows: list[dict], base: str, metric: str, temps: list[str], classes: list[str],
           arms: list[str], out) -> None:
    out(f"\n=== {metric}: paired difference vs '{base}', inside each cycle")
    out(f"{'arm':<12} {'class':<9} {'T':<4} {'n':>3} {'base':>10} {'arm':>10} "
        f"{'mean diff':>10} {'sd':>8} {'t':>6} {'sign':>6} {'mean %':>8} {'worst %':>8} {'cycle':>6}")
    for arm in arms:
        if arm == base:
            continue
        for cls in classes:
            for temp in temps:
                p = pairs(rows, arm, base, cls, temp, metric)
                if not p:
                    continue
                rels = [x[4] for x in p]
                worst = min(p, key=lambda x: x[4])
                mean_d, sd, t, ahead, behind = pair_stats(p)
                out(f"{arm:<12} {cls:<9} {temp:<4} {len(p):>3} {statistics.fmean([x[2] for x in p]):>10.1f} "
                    f"{statistics.fmean([x[1] for x in p]):>10.1f} {mean_d:>10.2f} {sd:>8.2f} {t:>6.2f} "
                    f"{f'{ahead}/{behind}':>6} {statistics.fmean(rels):>7.1f}% {worst[4]:>7.1f}% {worst[0]:>6}")
                for c, a, b, d, rel in p:
                    out(f"{'':<12} pair  cycle={c} arm={a:.1f} base={b:.1f} diff={d:+.2f} ({rel:+.1f}%)")


def noise(rows: list[dict], base: str, metric: str, temps: list[str], out) -> None:
    out(f"\n=== the baseline's own spread across cycles, {metric} (the noise a difference must beat)")
    out(f"{'class':<9} {'T':<4} {'cycles':>6} {'mean':>10} {'sd':>8} {'min':>10} {'max':>10} {'spread %':>9}")
    for cls in sorted({r["class"] for r in rows}):
        for temp in temps:
            vals = [r[metric] for r in rows if r["arm"] == base and r["class"] == cls
                    and str(r["temperature"]) == temp and isinstance(r.get(metric), float)]
            if len(vals) < 2:
                continue
            m = statistics.fmean(vals)
            out(f"{cls:<9} {temp:<4} {len(vals):>6} {m:>10.1f} {statistics.stdev(vals):>8.2f} "
                f"{min(vals):>10.1f} {max(vals):>10.1f} {100 * (max(vals) - min(vals)) / m:>8.1f}%")


def write_csv(rows: list[dict], base: str, metrics: list[str], temps: list[str], path: pathlib.Path) -> None:
    arms = sorted({r["arm"] for r in rows})
    classes = sorted({r["class"] for r in rows})
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["metric", "arm", "class", "temperature", "n_pairs", "base_mean", "arm_mean",
                    "mean_diff", "sd_diff", "t_paired", "pairs_ahead", "pairs_behind",
                    "mean_pct", "worst_pct", "worst_cycle"])
        for metric in metrics:
            for arm in arms:
                if arm == base:
                    continue
                for cls in classes:
                    for temp in temps:
                        p = pairs(rows, arm, base, cls, temp, metric)
                        if not p:
                            continue
                        rels = [x[4] for x in p]
                        worst = min(p, key=lambda x: x[4])
                        mean_d, sd, t, ahead, behind = pair_stats(p)
                        w.writerow([metric, arm, cls, temp, len(p),
                                    statistics.fmean([x[2] for x in p]),
                                    statistics.fmean([x[1] for x in p]),
                                    mean_d, sd, t, ahead, behind,
                                    statistics.fmean(rels), worst[4], worst[0]])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="only results-<date>.csv")
    ap.add_argument("--csv", action="append", help="explicit CSV file(s) (default: results-*.csv)")
    ap.add_argument("--metrics", default="decode_tok_s",
                    help="comma-separated: " + ",".join(DEFAULT_METRICS))
    ap.add_argument("--temp", default="0.0", help="'0.0', '0.8', 'all' (default 0.0 = the greedy runs)")
    ap.add_argument("--baseline", default="baseline")
    ap.add_argument("--out", help="analysis CSV to write (default analysis-<date|all>.csv)")
    args = ap.parse_args()

    if args.csv:
        paths = [pathlib.Path(p) for p in args.csv]
    else:
        pattern = f"results-{args.date}.csv" if args.date else "results-*.csv"
        paths = sorted(HERE.glob(pattern))
    paths = [p for p in paths if p.exists()]
    if not paths:
        print("no results CSV found", file=sys.stderr)
        return 1
    rows = load(paths)
    if not rows:
        print("no usable rows (status=ok, warmup=0)", file=sys.stderr)
        return 1
    base = args.baseline
    if not any(r["arm"] == base for r in rows):
        print(f"baseline arm '{base}' is not in these results", file=sys.stderr)
        return 1
    temps = ["0.0", "0.8"] if args.temp == "all" else [args.temp]
    metrics = [m for m in args.metrics.split(",") if m]
    arms = sorted({r["arm"] for r in rows})
    classes = sorted({r["class"] for r in rows})
    out = print
    print(f"files: {', '.join(p.name for p in paths)}   rows: {len(rows)}   "
          f"cycles: {len({r['cycle'] for r in rows})}   arms: {', '.join(arms)}")
    for metric in metrics:
        report(rows, base, metric, temps, classes, arms, out)
    noise(rows, base, metrics[0], temps, out)
    out_path = HERE / (args.out or f"analysis-{'all' if not args.date else args.date}.csv")
    write_csv(rows, base, metrics, temps, out_path)
    print(f"\nwrote {out_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
