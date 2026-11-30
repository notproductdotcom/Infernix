#!/usr/bin/env python3
"""Cross-check the three anatomy phases: the round clock (A), the uninstrumented arm (A') and nsys (B).

Reads the three per-request CSVs written by anatomy.py and the two JSON summaries written by
analyze_rounds.py, prints one table per quantity and writes `crosscheck.csv`.

Usage: crosscheck.py <dir with anatomy-<date>-{A,A2,B}.csv> <sum-agentic.json> <sum-short.json>
"""
import csv
import json
import sys
import os


def rows(path):
    with open(path) as f:
        return [r for r in csv.DictReader(f)]


def num(r, k):
    v = r.get(k, '')
    return float(v) if v not in ('', None) else None


def main(adir, sums):
    date = None
    for p in os.listdir(adir):
        if p.startswith('anatomy-') and p.endswith('-A.csv'):
            date = p[len('anatomy-'):-len('-A.csv')]
    A = {r['class']: r for r in rows(os.path.join(adir, f'anatomy-{date}-A.csv')) if r['kind'] == 'measured'}
    A2 = {r['class']: r for r in rows(os.path.join(adir, f'anatomy-{date}-A2.csv')) if r['kind'] == 'measured'}
    B = {r['class']: r for r in rows(os.path.join(adir, f'anatomy-{date}-B.csv')) if r['kind'] == 'measured'}
    S = {json.load(open(p))['class']: json.load(open(p)) for p in sums}

    out = []
    for cls in ('agentic', 'short'):
        a, a2, b, s = A[cls], A2[cls], B[cls], S[cls]
        ms_round = {p: num(r, 'decode_ms') / float(r['rounds']) for p, r in
                    (('A', a), ("A'", a2), ('B', b))}
        spec = num(b, 'spec_rounds')
        acc = num(b, 'accepted_tokens')
        row = {
            'class': cls,
            'A_tok_s': float(a['decode_tok_s']), 'A2_tok_s': float(a2['decode_tok_s']),
            'B_tok_s': float(b['decode_tok_s']),
            'A2_vs_A_pct': round(100 * (float(a2['decode_tok_s']) / float(a['decode_tok_s']) - 1), 2),
            'B_vs_A2_pct': round(100 * (float(b['decode_tok_s']) / float(a2['decode_tok_s']) - 1), 2),
            'A_rounds': int(a['rounds']), 'A2_rounds': int(a2['rounds']), 'B_rounds': int(b['rounds']),
            'A_ms_round': round(ms_round['A'], 3), "A2_ms_round": round(ms_round["A'"], 3),
            'B_ms_round': round(ms_round['B'], 3),
            'B_nsys_median_round_ms': round(s['round_ms']['median'], 3),
            'B_gpu_idle_ms': round(s['gpu_idle_ms']['median'], 3),
            'B_gpu_idle_pct': round(100 * s['gpu_idle_ms']['median'] / s['round_ms']['median'], 2),
            'A_ms_round_device': round(num(a, 'ms_round_device'), 3),
            'A_ms_round_wait': round(num(a, 'ms_round_wait'), 3),
            'A_ms_round_computed': round(num(a, 'ms_round_computed'), 3),
            'A_ms_round_host_gap': round(num(a, 'ms_round_host_gap'), 3),
            'A_cpu_wait_share_pct': round(100 * num(a, 'ms_round_wait') / num(a, 'ms_round_device'), 2),
            'B_cpu_wait_ms_median': round(s['categories_ms_per_round']['cpu_wait']['median'], 3),
            'B_cpu_wait_share_of_mean_round_pct': round(
                s['categories_ms_per_round']['cpu_wait']['sum_share_pct'], 2),
            'B_cpu_wait_share_of_median_round_pct': round(
                100 * s['categories_ms_per_round']['cpu_wait']['median'] / s['round_ms']['median'], 2),
            'B_ms_round_mean': round(s['round_ms']['mean'], 3),
            'A_tokens_per_round': round(float(a['output_tokens']) / float(a['rounds']), 3),
            'A2_tokens_per_round': round(float(a2['output_tokens']) / float(a2['rounds']), 3),
            'B_tokens_per_round': round(float(b['output_tokens']) / float(b['rounds']), 3),
            'B_accepted_per_spec_round': round(acc / spec, 3),
            'B_spec_rounds': int(spec), 'B_rounds_per_s': round(1000 / ms_round['B'], 2),
            'A_hit_pct': round(float(a['expert_hit_pct']), 2), 'B_hit_pct': round(float(b['expert_hit_pct']), 2),
            'A2_hit_pct': round(float(a2['expert_hit_pct']), 2),
            'B_cpu_served_per_round': round(float(b['cpu_served']) / float(b['rounds']), 1),
            'A_host_exposed_pct': round(100 * float(a['host_exposed_s']) / float(a['decode_s']), 2),
            'B_host_exposed_pct': round(100 * float(b['host_exposed_s']) / float(b['decode_s']), 2),
            'B_host_pct_mean': float(b['host_pct_mean']),
            'B_cpu_compute_ms_median': round(s['cpu_compute_ms']['median'], 3),
            'B_cpu_calls_per_round': round(s['cpu_calls_per_round'], 1),
            'B_cpu_compute_exposed_pct': s['cpu_compute_exposed_pct'],
        }
        out.append(row)

    keys = list(out[0])
    with open(os.path.join(adir, f'anatomy-{date}-crosscheck.csv'), 'w') as f:
        f.write(','.join(keys) + '\n')
        for r in out:
            f.write(','.join(str(r[k]) for k in keys) + '\n')
    for r in out:
        print(f"=== {r['class']}")
        for k in keys[1:]:
            print(f"  {k:26s} {r[k]}")


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2:])
