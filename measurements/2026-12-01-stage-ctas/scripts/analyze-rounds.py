#!/usr/bin/env python3
"""Per-round expert traffic for an x3d A/B run, paired against the baseline.

    python3 analyze-rounds.py --date 2026-12-01

The campaign CSV has per-request counts (routed_delta, hits_delta, cpu_served) but no round count, so
the round count is taken from the engine's own request log: every request_done row carries
`speculative.rounds`. Rows are matched to CSV rows by finish time (+/- 60 s) and by
prompt/completion token counts.

Derived, per request:  rounds, jobs a round = routed_delta / rounds,
                       hits a round, cpu a round,
                       pcie a round = (routed_delta - hits_delta - cpu_served) / rounds
Then, per arm x class: paired difference against the baseline inside each cycle (mean, sd, t, signs),
exactly as analyze.py does for the campaign metrics. Writes a CSV, prints a short table.

Nothing from the request log's text fields is read or printed.
"""
from __future__ import annotations

import argparse, csv, json, math, pathlib, statistics, sys

HERE = pathlib.Path(__file__).resolve().parent
LOG_DEFAULT = "/work/l33thub/Models/Cache/x3d-ab.jsonl"
METRICS = ["rounds", "jobs_per_round", "hits_per_round", "cpu_per_round", "pcie_per_round",
           "toks_per_round", "ms_per_round"]


def load_rows(csv_path: pathlib.Path) -> list[dict]:
    out = []
    for r in csv.DictReader(csv_path.open(encoding="utf-8")):
        if r["status"] != "ok" or r["warmup"] == "1":
            continue
        out.append(r)
    return out


def load_rounds(log_path: pathlib.Path) -> list[dict]:
    ev = []
    for line in log_path.open(encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("event") == "request_done":
            ev.append(d)
    return ev


def import_time(s: str) -> float:
    import datetime
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def match(row: dict, ev: list[dict], window: int = 60) -> dict | None:
    t = import_time(row["ts_utc"])
    best = None
    for d in ev:
        dt = abs(d["timestamp_unix_ms"] / 1000.0 - t)
        if dt > window:
            continue
        res = d.get("result", {})
        if int(res.get("prompt_tokens", -1)) != int(row["prompt_tokens"]):
            continue
        if int(res.get("completion_tokens", -1)) != int(row["output_tokens"]):
            continue
        if best is None or dt < best[0]:
            best = (dt, d)
    return best[1] if best else None


def derive(row: dict, d: dict) -> dict:
    spec = d.get("speculative", {})
    rounds = spec.get("rounds") or 0
    routed = float(row["routed_delta"]); hits = float(row["hits_delta"])
    cpu = float(row["cpu_served"])
    pcie = routed - hits - cpu
    decode_ms = float(row["decode_ms"])
    out = {
        "rounds": rounds,
        "jobs_per_round": routed / rounds if rounds else None,
        "hits_per_round": hits / rounds if rounds else None,
        "cpu_per_round": cpu / rounds if rounds else None,
        "pcie_per_round": pcie / rounds if rounds else None,
        "toks_per_round": int(row["output_tokens"]) / rounds if rounds else None,
        "ms_per_round": decode_ms / rounds if rounds else None,
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", required=True)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--log", default=LOG_DEFAULT)
    ap.add_argument("--baseline", default="baseline")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    csv_path = pathlib.Path(args.csv or f"results-{args.date}.csv")
    rows = load_rows(csv_path)
    ev = load_rounds(pathlib.Path(args.log))
    per = []
    missing = 0
    for r in rows:
        d = match(r, ev)
        if d is None:
            missing += 1
            continue
        m = derive(r, d)
        m.update(cycle=r["cycle"], arm=r["arm"], cls=r["class"])
        per.append(m)
    if missing:
        print(f"warning: {missing} rows had no matching request_done", file=sys.stderr)

    arms = sorted({m["arm"] for m in per})
    classes = sorted({m["cls"] for m in per})

    def paired(arm, cls, metric, cycles):
        diffs = []
        for c in cycles:
            a = [m[metric] for m in per if m["arm"] == arm and m["cls"] == cls and m["cycle"] == c]
            b = [m[metric] for m in per if m["arm"] == args.baseline and m["cls"] == cls and m["cycle"] == c]
            if not a or not b or a[0] is None or b[0] is None:
                continue
            diffs.append((a[0], b[0], a[0] - b[0]))
        return diffs

    cycles_all = sorted({m["cycle"] for m in per})
    print("\n=== pooled over the 4 classes (24 pairs), per round")
    print(f"{'arm':<10} " + " ".join(f'{m:>16}' for m in METRICS))
    for arm in arms:
        if arm == args.baseline:
            continue
        cells = []
        for metric in METRICS:
            diffs = [d for cls in classes for d in paired(arm, cls, metric, cycles_all)]
            d = [x[2] for x in diffs]
            rels = [100 * x[2] / x[1] for x in diffs if x[1]]
            sd = statistics.stdev(d) if len(d) > 1 else 0.0
            t = statistics.fmean(d) / (sd / math.sqrt(len(d))) if sd > 0 and len(d) > 1 else float("nan")
            cells.append(f"{statistics.fmean(rels):+6.1f}% t{t:+5.2f}")
        print(f"{arm:<10} " + " ".join(f"{c:>16}" for c in cells))
    out_csv = pathlib.Path(args.out or f"analysis-rounds-{args.date}.csv")
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["metric", "arm", "class", "n_pairs", "base_mean", "arm_mean", "mean_diff",
                    "sd_diff", "t_paired", "pairs_ahead", "pairs_behind", "mean_pct", "worst_pct"])
        for metric in METRICS:
            print(f"\n=== {metric}: paired difference vs '{args.baseline}' (per round)")
            print(f"{'arm':<10} {'class':<9} {'n':>3} {'base':>9} {'arm':>9} {'mean diff':>10} "
                  f"{'sd':>7} {'t':>6} {'sign':>6} {'mean %':>8}")
            for arm in arms:
                if arm == args.baseline:
                    continue
                for cls in classes:
                    diffs = []
                    for c in sorted({m["cycle"] for m in per}):
                        a = [m[metric] for m in per if m["arm"] == arm and m["cls"] == cls and m["cycle"] == c]
                        b = [m[metric] for m in per if m["arm"] == args.baseline and m["cls"] == cls and m["cycle"] == c]
                        if not a or not b or a[0] is None or b[0] is None:
                            continue
                        diffs.append((a[0], b[0], a[0] - b[0]))
                    if not diffs:
                        continue
                    d = [x[2] for x in diffs]
                    m_ = statistics.fmean(d)
                    sd = statistics.stdev(d) if len(d) > 1 else 0.0
                    t = m_ / (sd / math.sqrt(len(d))) if sd > 0 and len(d) > 1 else float("nan")
                    rels = [100.0 * (x[2]) / x[1] for x in diffs if x[1]]
                    bm = statistics.fmean([x[1] for x in diffs])
                    am = statistics.fmean([x[0] for x in diffs])
                    ahead = sum(1 for x in d if x > 0); behind = sum(1 for x in d if x < 0)
                    mean_pct = statistics.fmean(rels) if rels else float("nan")
                    print(f"{arm:<10} {cls:<9} {len(diffs):>3} {bm:>9.2f} {am:>9.2f} {m_:>10.3f} "
                          f"{sd:>7.3f} {t:>6.2f} {f'{ahead}/{behind}':>6} {mean_pct:>7.1f}%")
                    w.writerow([metric, arm, cls, len(diffs), bm, am, m_, sd, t, ahead, behind,
                                mean_pct, min(rels) if rels else None])
    print(f"\nwrote {out_csv.name}  (rows matched: {len(per)}/{len(rows)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
