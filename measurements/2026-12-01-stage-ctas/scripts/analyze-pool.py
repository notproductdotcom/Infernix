#!/usr/bin/env python3
"""Pooled verdict + dose-response for an x3d A/B campaign.

    python3 analyze-pool.py --date 2026-12-01 --ctas 32,48,64

Three tables, for the metric given with --metric (default decode_tok_s):

1. per arm: the 24 pairs (4 classes x 6 cycles) pooled - mean % vs the baseline, paired t, signs;
2. the "beyond the noise" gate, class by class: |t| >= 3, all 6 pairs on one side, and a mean gain
   larger than the baseline's own spread across cycles. An arm passes only if every class passes;
3. dose-response: the pooled mean % of each arm in the order of the switch value (16 -> 32 -> 48
   -> 64), per class and pooled, so a trend and a peak are visible; plus the sign of the slope.

Uses analyze.py's pairing (arm vs baseline inside the same cycle). Reads only the campaign CSV.
"""
from __future__ import annotations

import argparse, math, pathlib, statistics, sys
import importlib.util

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("analyze_mod", HERE / "analyze.py")
analyze = importlib.util.module_from_spec(spec); spec.loader.exec_module(analyze)  # reuse load/pairs


def cta_of(arm: str, mapping: dict[str, int]) -> int:
    return mapping[arm]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", required=True)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--metric", default="decode_tok_s")
    ap.add_argument("--baseline", default="baseline")
    ap.add_argument("--ctas", default="32,48,64", help="switch values of the arms, in order (default 32,48,64)")
    ap.add_argument("--base-ctas", type=int, default=16, help="the baseline's value (default 16)")
    args = ap.parse_args()

    path = pathlib.Path(args.csv or f"results-{args.date}.csv")
    rows = analyze.load([path])
    arms = [a for a in sorted({r["arm"] for r in rows}) if a != args.baseline]
    classes = sorted({r["class"] for r in rows})
    vals = [int(v) for v in args.ctas.split(",")]
    mapping = {args.baseline: args.base_ctas, **dict(zip(arms, vals))}
    metric = args.metric

    # 1. pooled pairs per arm
    print(f"\n=== pooled pairs, metric {metric} (4 classes x 6 cycles), vs '{args.baseline}'")
    print(f"{'arm':<10} {'CTAs':>5} {'n':>3} {'base':>8} {'arm':>8} {'mean diff':>10} {'sd':>7} "
          f"{'t':>6} {'sign':>6} {'mean %':>8}")
    pooled = {}
    for arm in arms:
        p = []
        for cls in classes:
            p += analyze.pairs(rows, arm, args.baseline, cls, "0.0", metric)
        m, sd, t, ahead, behind = analyze.pair_stats(p)
        rels = [x[4] for x in p]
        bm = statistics.fmean([x[2] for x in p]); am = statistics.fmean([x[1] for x in p])
        pooled[arm] = statistics.fmean(rels)
        print(f"{arm:<10} {mapping[arm]:>5} {len(p):>3} {bm:>8.1f} {am:>8.1f} {m:>10.2f} {sd:>7.2f} "
              f"{t:>6.2f} {f'{ahead}/{behind}':>6} {statistics.fmean(rels):>7.2f}%")

    # 2. the gate, class by class
    spreads = {}
    for cls in classes:
        vals_c = [r[metric] for r in rows if r["arm"] == args.baseline and r["class"] == cls
                  and isinstance(r.get(metric), float)]
        spreads[cls] = 100 * (max(vals_c) - min(vals_c)) / statistics.fmean(vals_c)
    print(f"\n=== the gate: |t| >= 3, 6/6 on one side, mean % > the baseline's spread "
          f"({'  '.join(f'{c} {spreads[c]:.1f}%' for c in classes)})")
    print(f"{'arm':<10} " + " ".join(f"{c:>22}" for c in classes) + "   verdict")
    for arm in arms:
        cells = []; ok_all = True
        for cls in classes:
            p = analyze.pairs(rows, arm, args.baseline, cls, "0.0", metric)
            m, sd, t, ahead, behind = analyze.pair_stats(p)
            rel = statistics.fmean([x[4] for x in p])
            ok = abs(t) >= 3.0 and max(ahead, behind) == len(p) and abs(rel) > spreads[cls]
            ok_all &= ok
            cells.append(f"{rel:+6.1f}% t{t:+5.2f} {ahead}/{behind} {'OK' if ok else '-'}")
        print(f"{arm:<10} " + " ".join(f"{c:>22}" for c in cells) + f"   {'WIN' if ok_all else 'no'}")

    # 3. dose-response
    print(f"\n=== dose-response: mean % vs the baseline, {args.base_ctas} CTAs -> {', '.join(map(str, vals))}")
    print(f"{'class':<9}" + "".join(f"{mapping[a]:>9}" for a in arms) + "   slope   peak")
    order = sorted(arms, key=lambda a: mapping[a])
    for cls in classes + ["POOLED"]:
        series = []
        for arm in order:
            p = (analyze.pairs(rows, arm, args.baseline, cls, "0.0", metric) if cls != "POOLED"
                 else [x for c in classes for x in analyze.pairs(rows, arm, args.baseline, c, "0.0", metric)])
            series.append(statistics.fmean([x[4] for x in p]))
        xs = [mapping[a] for a in order]
        trend = "up" if series[-1] > series[0] + 0.3 else ("down" if series[-1] < series[0] - 0.3 else "flat")
        peak = xs[series.index(max(series))]
        mono = "monotone" if all(series[i] <= series[i + 1] for i in range(len(series) - 1)) or \
                            all(series[i] >= series[i + 1] for i in range(len(series) - 1)) else "non-monotone"
        print(f"{cls:<9}" + "".join(f"{v:>8.1f}%" for v in series) + f"   {trend:<6} {peak:>4}  ({mono})")
    print(f"\nbaseline's own spread across cycles, {metric}: " +
          "  ".join(f"{c} {spreads[c]:.1f}%" for c in classes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
