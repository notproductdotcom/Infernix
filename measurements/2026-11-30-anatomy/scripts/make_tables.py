#!/usr/bin/env python3
"""Write the report's tables and the publishable CSVs from the two JSON summaries.

Usage: make_tables.py <sum-agentic.json> <sum-short.json> <outdir>
Writes: removal-gain.csv, by-width.csv, categories.csv, round-clock.csv, and prints the markdown.
"""
import csv
import json
import os
import sys

CAT_LABEL = {
    'expert_staging': 'expert staging (RAM -> VRAM, GPU copy)',
    'landing_htod': 'landings host -> device (copy engine)',
    'evict_dtoh': 'evictions device -> host (copy engine)',
    'expert_compute': 'routed experts, VRAM hits (gate/up, down, encode)',
    'moe_router': 'MoE router and dispatch',
    'shared_expert_mlp': 'shared expert (dense MLP)',
    'dense_projection': 'dense projections (Q8/BF16 GEMV, GDN+QSA input/output)',
    'hyper_connection': 'hyper-connection mixers',
    'gdn': 'GDN recurrence and conv',
    'attention': 'attention (QSA scores, select, sparse attention)',
    'cpu_wait': 'cpu_wait_kernel (GPU waiting for CPU-served experts)',
    'dflash_proposal': 'DFlash2 proposal graph',
    'commit_context': 'commit context (accepted columns -> rings)',
    'lm_head': 'LM head',
    'sampling_accept': 'sampling and draft acceptance',
    'ple_ngram': 'PLE n-gram gate and embed',
    'small_kernels': 'small kernels (rmsnorm, top-k, lattice)',
    'other': 'other',
}


def main(sums, outdir):
    S = {}
    for p in sums:
        s = json.load(open(p))
        S[s['class']] = s
    classes = list(S)

    with open(os.path.join(outdir, 'categories.csv'), 'w') as f:
        w = csv.writer(f)
        w.writerow(['class', 'category', 'label', 'median_ms_per_round', 'p90_ms_per_round',
                    'sum_share_of_round_pct', 'exclusive_ms_per_round', 'exclusive_share_pct',
                    'toks_gain_pct_if_removed'])
        for c in classes:
            for k, v in sorted(S[c]['categories_ms_per_round'].items(),
                               key=lambda kv: -kv[1]['sum_share_pct']):
                g = v['removal_gain_pct_of_wall']
                w.writerow([c, k, CAT_LABEL.get(k, k), round(v['median'], 3), round(v['p90'], 3),
                            v['sum_share_pct'], round(v['exclusive_median'], 3),
                            v['exclusive_share_pct'], round(100 * g / (100 - g), 2)])

    with open(os.path.join(outdir, 'by-width.csv'), 'w') as f:
        keys = ['rounds', 'wall_ms', 'gpu_busy_ms', 'gpu_idle_ms', 'cpu_wait_ms',
                'expert_compute_ms', 'expert_staging_ms', 'landing_htod_ms', 'dense_ms',
                'cpu_compute_ms']
        w = csv.writer(f)
        w.writerow(['class', 'verify_width'] + keys)
        for c in classes:
            for k, v in sorted(S[c]['by_width'].items(), key=lambda kv: int(kv[0])):
                w.writerow([c, k] + [v[x] for x in keys])

    print('### Round shape\n')
    print('| | agentic | short |')
    print('|---|---:|---:|')
    rows = [
        ('rounds', lambda s: s['rounds']),
        ('decode wall (ms)', lambda s: s['total_wall_ms']),
        ('round, median (ms)', lambda s: round(s['round_ms']['median'], 2)),
        ('round, mean (ms)', lambda s: round(s['round_ms']['mean'], 2)),
        ('round, p90 (ms)', lambda s: round(s['round_ms']['p90'], 2)),
        ('GPU busy, median (ms)', lambda s: round(s['gpu_busy_ms']['median'], 2)),
        ('  of which kernels (ms)', lambda s: round(s['gpu_busy_kernels_ms']['median'], 2)),
        ('  of which copy engines (ms)', lambda s: round(s['gpu_busy_copy_ms']['median'], 2)),
        ('GPU idle inside the round (ms)', lambda s: round(s['gpu_idle_ms']['median'], 2)),
        ('  % of the round', lambda s: round(100 * s['gpu_idle_ms']['median'] /
                                             s['round_ms']['median'], 2)),
        ('host time between rounds, median (ms)', lambda s: s['host_gap_between_rounds_ms']['median']),
        ('host time between rounds, total (ms)', lambda s: s['host_gap_between_rounds_ms']['sum_ms']),
        ('categories summed (ms, > round: PDL)', lambda s: round(s['gpu_busy_sum_ms']['median'], 2)),
        ('time with >1 category running (ms)', lambda s: round(s['shared_overlap_ms_per_round'], 2)),
        ('CPU expert compute (ms, median)', lambda s: round(s['cpu_compute_ms']['median'], 2)),
        ('CPU expert calls per round', lambda s: round(s['cpu_calls_per_round'], 1)),
        ('rounds per second', lambda s: round(1000 / s['round_ms']['mean'], 1)),
    ]
    for label, f_ in rows:
        print(f"| {label} | {f_(S[classes[0]])} | {f_(S[classes[1]])} |")

    for c in classes:
        print(f'\n### Categories, {c} (median round {S[c]["round_ms"]["median"]:.2f} ms)\n')
        print('| part | median ms | p90 ms | % of round (summed) | '
              'exclusive ms | tok/s gain if removed |')
        print('|---|---:|---:|---:|---:|---:|')
        for k, v in sorted(S[c]['categories_ms_per_round'].items(),
                           key=lambda kv: -kv[1]['sum_share_pct']):
            if v['sum_share_pct'] < 0.05:
                continue
            g = v['removal_gain_pct_of_wall']
            print(f"| {CAT_LABEL.get(k, k)} | {v['median']:.3f} | {v['p90']:.3f} | "
                  f"{v['sum_share_pct']:.1f} | {v['exclusive_median']:.3f} | "
                  f"+{100 * g / (100 - g):.1f} % |")

        print(f'\n### By verify width, {c}\n')
        print('| width | rounds | round ms | GPU idle ms | CPU wait ms | expert compute ms | '
              'staging ms | landings ms | dense+HC+attn+GDN+shared ms | CPU compute ms |')
        print('|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
        for k, v in sorted(S[c]['by_width'].items(), key=lambda kv: int(kv[0])):
            print(f"| {k} | {v['rounds']} | {v['wall_ms']:.2f} | {v['gpu_idle_ms']:.2f} | "
                  f"{v['cpu_wait_ms']:.3f} | {v['expert_compute_ms']:.2f} | "
                  f"{v['expert_staging_ms']:.2f} | {v['landing_htod_ms']:.2f} | "
                  f"{v['dense_ms']:.2f} | {v['cpu_compute_ms']:.2f} |")

    # the round clock, as the engine's `replay bench:` line reports it (deltas per request)
    print('\n### Staging split\n')
    print('| | agentic | short |')
    print('|---|---:|---:|')
    keys = ['stage_kernel', 'memcpy_htod', 'expand_in_place_kernel', 'upload_pinned_kernel',
            'upload_pinned_when_kernel']
    for k in keys:
        print(f"| {k} ms/round (median) | " + ' | '.join(
            f"{S[c]['staging_parts_ms_per_round'].get(k, {}).get('median', 0):.3f}" for c in classes) + ' |')
        print(f"|   % of the round | " + ' | '.join(
            f"{S[c]['staging_parts_ms_per_round'].get(k, {}).get('share_of_wall_pct', 0):.1f}"
            for c in classes) + ' |')


def round_clock(outdir):
    """The round clock as the engine's `replay bench:` line gives it (phase A), one row per request.

    anatomy.py read that line from the engine log at each request's end and stored the request's own
    share (the delta against the previous line, cumulative since startup) in anatomy-<date>-A.csv.
    """
    adir = os.path.dirname(os.path.abspath(outdir))
    date = next(p[len('anatomy-'):-len('-A.csv')] for p in os.listdir(adir)
                if p.startswith('anatomy-') and p.endswith('-A.csv'))
    with open(os.path.join(outdir, 'round-clock.csv'), 'w') as f:
        w = csv.writer(f)
        w.writerow(['phase', 'class', 'kind', 'rb_rounds', 'rb_device_ms', 'rb_cpu_wait_ms',
                    'rb_computed_ms', 'ms_round_device', 'ms_round_wait', 'ms_round_computed',
                    'ms_round_wall', 'ms_round_host_gap', 'engine_line'])
        for phase in ('A', 'A2', 'B'):
            p = os.path.join(adir, f'anatomy-{date}-{phase}.csv')
            if not os.path.exists(p):
                continue
            for r in csv.DictReader(open(p)):
                if not r.get('rb_rounds'):
                    continue
                line = (f"replay bench: {r['rb_rounds']} rounds, {r['rb_device_ms']} ms device time, "
                        f"{r['rb_cpu_wait_ms']} ms CPU waits, {r['rb_computed_ms']} ms less waits "
                        f"({r['ms_round_computed']} ms a round); residency not frozen")
                w.writerow([phase, r['class'], r['kind'], r['rb_rounds'], r['rb_device_ms'],
                            r['rb_cpu_wait_ms'], r['rb_computed_ms'], r['ms_round_device'],
                            r['ms_round_wait'], r['ms_round_computed'], r['ms_round_wall'],
                            r['ms_round_host_gap'], f'"{line}"'])
    print('\nround-clock.csv written from the phase A/A\'/B rows')


if __name__ == '__main__':
    main(sys.argv[1:-1], sys.argv[-1])
    round_clock(sys.argv[-1])
