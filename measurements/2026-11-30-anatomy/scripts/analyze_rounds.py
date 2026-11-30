#!/usr/bin/env python3
"""Split one nsys SQLite export into decode rounds and classify the GPU's work inside each round.

Usage: analyze_rounds.py <export.sqlite> <class> <out_rounds.csv>

Round boundaries are the engine's own `decode` NVTX ranges (one per decode round, src/core/nvtx.h).
GPU activity is every kernel, memcpy and memset; a round owns an activity clipped to
[round start, next round start). Categories:

  1. graph membership first:  the DFlash2 draft graph, the commit-context graphs;
  2. then the kernel name, mapped to the design's layers (§8.3 K1..K7b);
  3. copies: host->device = landings in, device->host = evictions out.

Only aggregates are printed; the per-round table goes to CSV.
"""
import sqlite3
import sys
import json
import numpy as np

DRAFT_NODES = 64          # the DFlash2 proposal graph
COMMIT_NODES_MAX = 8      # the commit-context graphs (one per row count), 4 nodes with no draft

# Kernel name -> category. Applied to every kernel that is not inside the draft or a commit graph.
NAME_CAT = {
    # the kernel that waits for the CPU-served experts (ops/offloaded_sparse_moe/cuda/moe_layer.cu)
    'cpu_wait_kernel': 'cpu_wait',
    # expert weight staging (moe_layer.cu / lossless_expert.cuh) and the GPU expansion of landed
    # CSF records (csf_expand.cu) and the pinned uploads (core/device.cu)
    'stage_kernel': 'expert_staging',
    'expand_in_place_kernel': 'expert_staging',
    'expand_kernel': 'hyper_connection',
    'upload_pinned_kernel': 'expert_staging',
    'upload_pinned_when_kernel': 'expert_staging',
    # routed experts on VRAM hits (narrow_a4_mma.cuh) + the router/dispatch (moe_layer.cu)
    'gate_up_nmma4_kernel': 'expert_compute',
    'down_nmma4_kernel': 'expert_compute',
    'encode_nmma4_kernel': 'expert_compute',
    'a4_nmma_clear_kernel': 'expert_compute',
    'route_dispatch_plan_kernel': 'moe_router',
    'gather_kernel': 'moe_router',
    'split_vector_kernel': 'moe_router',
    # LM head (projection_fp32.cu, one 248K-row projection a round)
    'MEMCPY_HTOD': 'landing_htod',
    'MEMCPY_DTOH': 'evict_dtoh',
    'projection_q8_kernel': 'lm_head',
    # sampling + draft acceptance (kernel/speculative_round.cuh, kernel/argmax.cuh)
    'speculative_sampling_group_finalize_kernel': 'sampling_accept',
    'speculative_sampling_partial_topk_kernel': 'sampling_accept',
    'argmax_tiled_atomic_kernel': 'sampling_accept',
    'sampling_group_finalize_sample_kernel': 'sampling_accept',
    'sampling_partial_topk_kernel': 'sampling_accept',
    # PLE n-gram gate and embed (ops/ple/ple.cu)
    'gate_kernel': 'ple_ngram',
    'embed_kernel': 'ple_ngram',
    'state_kernel': 'ple_ngram',
    # GDN (linear attention)
    'recurrent_record_conv_kernel': 'gdn',
    'recurrent_fold_kernel': 'gdn',
    'recurrent_batch_update_kernel': 'gdn',
    'recurrent_bf16_direct_kernel': 'gdn',
    'causal_conv1d_smallt_kernel': 'gdn',
    'gdn_gating_kernel': 'gdn',
    'conv_kernel': 'gdn',
    # softmax / QSA attention
    'attention_kernel': 'attention',
    'qsa_score_kernel': 'attention',
    'qsa_select_global_kernel': 'attention',
    'qsa_prepare_kernel': 'attention',
    'merge_kernel': 'attention',
    'commit_tail_kernel': 'attention',
    'sliding_window_attention_split_partial_kernel': 'attention',
    'sliding_window_attention_reduce_kernel': 'attention',
    'rmsnorm_rope_d128_kernel': 'attention',
    'context_kv_grouped_kernel': 'attention',
    'context_kv_key_post_kernel': 'attention',
    # hyper-connection mixers (ops/hyper_connection)
    'hc_up_collapse_v4_kernel': 'hyper_connection',
    'hc_down_partials_v4_kernel': 'hyper_connection',
    'hc_up_collapse_kernel': 'hyper_connection',
    'hc_down_partials_kernel': 'hyper_connection',
    'inject_kernel': 'hyper_connection',
    'combine_inject_kernel': 'hyper_connection',
    'stream_mean_kernel': 'hyper_connection',
    # dense Q8/BF16 projections, shared expert, small elementwise
    'q8_a16_sliced_k_mma_kernel': 'dense_projection',
    'q8_a16_gemv_kernel': 'dense_projection',
    'q8_a16_stream_kernel': 'dense_projection',
    'q8_linear_swiglu_stream_pair_kernel': 'shared_expert_mlp',
    'projection_kernel': 'dense_projection',
    'bf16_p12_skinny_gemv_kernel': 'dense_projection',
    'bf16_a16_gemv_kernel': 'dense_projection',
    'bf16_a16_simt_kernel': 'dense_projection',
    'bf16_skinny_gemv_kernel': 'dense_projection',
    'sliced_k_pipelined_kernel': 'dense_projection',
    'dynamic_grouped_conv_prepare_fused_kernel': 'dense_projection',
    'finish_kernel': 'dense_projection',
    'sigmoid_gate_mul_bf16x8_kernel': 'dense_projection',
    'rmsnorm_warp_bf16x2_kernel': 'small_kernels',
    'rmsnorm_cta_bf16x2_kernel': 'small_kernels',
    'rmsnorm_pack_tail_kernel': 'small_kernels',
    'prepare_masked_block_kernel': 'small_kernels',
    'embed_gather_p12_kernel': 'small_kernels',
    'selector_lattice_kernel': 'small_kernels',
    'selector_lattice_walk_kernel': 'small_kernels',
    'linear_topk_select_kernel': 'small_kernels',
    'linear_topk_final_kernel': 'small_kernels',
    'commit_kernel': 'ple_ngram',
}

CATS = ['dense_projection', 'gdn', 'attention', 'hyper_connection', 'shared_expert_mlp',
        'moe_router', 'expert_compute', 'expert_staging', 'landing_htod', 'evict_dtoh',
        'cpu_wait', 'dflash_proposal', 'commit_context', 'lm_head', 'sampling_accept',
        'ple_ngram', 'small_kernels', 'other']


def load(db):
    """Round ranges, GPU activities, host ranges."""
    rounds = np.array(db.execute("""
        select e.start, e.end from NVTX_EVENTS e join StringIds s on s.id=e.textId
        where s.value='decode' order by e.start""").fetchall(), dtype=np.int64)

    acts = db.execute("""
        select k.start, k.end, k.graphId, s.value from CUPTI_ACTIVITY_KIND_KERNEL k
        join StringIds s on s.id=k.shortName""").fetchall()
    acts += [(r[0], r[1], None, 'MEMCPY_HTOD' if r[2] == 1 else 'MEMCPY_DTOH')
             for r in db.execute("""select m.start, m.end, m.copyKind from
                 CUPTI_ACTIVITY_KIND_MEMCPY m""").fetchall()]
    acts += [(r[0], r[1], None, 'MEMSET') for r in
             db.execute("select start, end from CUPTI_ACTIVITY_KIND_MEMSET").fetchall()]

    # graph roles from the number of nodes the graph repeats
    nodes = db.execute("""select graphId, count(distinct graphNodeId)
        from CUPTI_ACTIVITY_KIND_KERNEL where graphId is not null group by graphId""").fetchall()
    draft = {g for g, n in nodes if n == DRAFT_NODES}
    commit = {g for g, n in nodes if n <= COMMIT_NODES_MAX}

    host = {}
    for name in ['cuda_graph.launch', 'ple.rows', 'residency.before_round', 'residency.after_round',
                 'engine.commit_output', 'engine.maintenance', 'tier.begin_round', 'tier.uses',
                 'moe.cpu.compute']:
        host[name] = np.array(db.execute("""
            select e.start, e.end from NVTX_EVENTS e join StringIds s on s.id=e.textId
            where s.value=? order by e.start""", (name,)).fetchall(), dtype=np.int64).reshape(-1, 2)

    # width of a main-forward graph: the graphs run one round each, the wider the more bytes;
    # rank them by the mean duration of a per-layer kernel that scales with rows
    per_graph = db.execute("""select graphId, avg(k.end-k.start) from CUPTI_ACTIVITY_KIND_KERNEL k
        join StringIds s on s.id=k.shortName where s.value='stage_kernel' and k.graphId is not null
        group by graphId""").fetchall()
    gms = {g: 0.0 for g, _ in nodes}
    for g, _ in nodes:
        gms[g] = db.execute("select sum(end-start) from CUPTI_ACTIVITY_KIND_KERNEL where graphId is ?",
                            (g,)).fetchone()[0] / 1e6
    main = {g: v for g, v in gms.items() if g not in draft and g not in commit}
    width = {g: i + 1 for i, (g, _) in enumerate(
        sorted(main.items(), key=lambda kv: dict(per_graph).get(kv[0], 0)))}
    return rounds, acts, draft, commit, host, width, gms


def clip(x0, x1, lo, hi):
    return max(0, min(x1, hi) - max(x0, lo))


def analyse(path, cls, out_csv):
    db = sqlite3.connect(path)
    rounds, acts, draft, commit, host, width, gms = load(db)
    starts = rounds[:, 0]
    ends = rounds[:, 1]
    n = len(rounds)
    # round window: start -> next start (the last round keeps its own end)
    lo = starts
    hi = np.append(starts[1:], ends[-1])
    span = hi - lo

    cat = {c: np.zeros(n) for c in CATS}
    per_kernel = {}                            # kernel name -> per-round ms
    kcat = {}                                  # kernel name -> {category: ms}, for the label
    stage_parts = {}                           # staging split, per round
    busy = [[] for _ in range(n)]            # clipped GPU intervals (all engines), for the union
    busy_k = [[] for _ in range(n)]          # kernels + memsets (compute engines)
    busy_c = [[] for _ in range(n)]          # memcpys (copy engines)
    graph_ms = {}                            # per-round ms by graphId, to find the main graph
    cat_iv = [dict() for _ in range(n)]      # per round, clipped intervals by category
    for s, e, g, name in acts:
        i = int(np.searchsorted(starts, s, 'right') - 1)
        idxs = [i] if (i >= 0 and s < hi[i]) else []
        if not idxs:
            continue
        for j in idxs:                       # activity may spill into the next round
            d = clip(s, e, lo[j], hi[j]) / 1e6
            if d <= 0:
                continue
            if name == 'MEMCPY_HTOD':
                c = 'landing_htod'
            elif name == 'MEMCPY_DTOH':
                c = 'evict_dtoh'
            elif g in draft:
                c = 'dflash_proposal'
            elif g in commit:
                c = 'commit_context'
            else:
                c = NAME_CAT.get(name, 'other')
            cat[c][j] += d
            per_kernel.setdefault(name, np.zeros(n))[j] += d
            kcat.setdefault(name, {})
            kcat[name][c] = kcat[name].get(c, 0.0) + d
            if name in ('stage_kernel', 'expand_in_place_kernel', 'upload_pinned_kernel',
                        'upload_pinned_when_kernel'):
                stage_parts.setdefault(name, np.zeros(n))[j] += d
            if name == 'MEMCPY_HTOD':
                stage_parts.setdefault('memcpy_htod', np.zeros(n))[j] += d
            t = (max(s, lo[j]), min(e, hi[j]))
            cat_iv[j].setdefault(c, []).append(t)
            busy[j].append(t)
            (busy_c if name.startswith('MEMCPY') else busy_k)[j].append(t)
            graph_ms.setdefault(j, {})
            graph_ms[j][g] = graph_ms[j].get(g, 0.0) + d

    def host_sum(name):
        out = np.zeros(n)
        a = host.get(name)
        if a is None or len(a) == 0:
            return out
        idx = np.searchsorted(starts, a[:, 0], 'right') - 1
        for k in range(len(a)):
            j = idx[k]
            if j < 0:
                continue
            out[j] += clip(a[k, 0], a[k, 1], lo[j], hi[j]) / 1e6
        return out

    cpu = host_sum('moe.cpu.compute')
    cpu_calls = np.zeros(n, dtype=int)
    a = host['moe.cpu.compute']
    cpu_calls[:] = np.bincount(np.clip(np.searchsorted(starts, a[:, 0], 'right') - 1, 0, n - 1), minlength=n)
    launch = host_sum('cuda_graph.launch')
    ple = host_sum('ple.rows')
    resid = host_sum('residency.before_round') + host_sum('residency.after_round')
    commit_out = host_sum('engine.commit_output')

    w = np.zeros(n, dtype=int)
    for j, gm in graph_ms.items():
        main = [(v, g) for g, v in gm.items() if g in width]
        w[j] = width[max(main)[1]] if main else 0

    gpu = sum(cat[c] for c in CATS)

    def union(b):
        # merged length in ms of a list of overlapping [start, end) intervals
        total, cur_s, cur_e = 0, None, None
        for s0, e0 in sorted(b):
            if cur_e is None:
                cur_s, cur_e = s0, e0
            elif s0 > cur_e:
                total += cur_e - cur_s
                cur_s, cur_e = s0, e0
            else:
                cur_e = max(cur_e, e0)
        if cur_e is not None:
            total += cur_e - cur_s
        return total / 1e6

    # Removing a category from the round's timeline: how much of the round's busy time disappears.
    # Everything else is left where it is, so this is the critical-path saving of making that
    # category free (0 = the category hides entirely behind the others, its summed time = no gain).
    gain = {c: np.zeros(n) for c in CATS}
    for j in range(n):
        flat = [iv for ivs in cat_iv[j].values() for iv in ivs]
        full = union(flat)
        for c in CATS:
            if not cat[c][j]:
                continue
            rest = [iv for cc, ivs in cat_iv[j].items() if cc != c for iv in ivs]
            gain[c][j] = full - union(rest)

    # Sweep line per round: of the GPU's busy time, how much has only one category running (the
    # lower bound of what removing it saves) and how much is shared. PDL chaining makes the next
    # kernel start before the previous one drains, and the copy engines run beside the kernels, so
    # the per-category sums add up to more than the round.
    excl = {c: np.zeros(n) for c in CATS}
    active = {c: np.zeros(n) for c in CATS}
    shared = np.zeros(n)
    for j in range(n):
        ev = []
        for c, iv in cat_iv[j].items():
            for s0, e0 in iv:
                ev.append((s0, 1, c))
                ev.append((e0, -1, c))
        ev.sort(key=lambda t: (t[0], t[1]))
        cur, prev = {}, None
        for t, d, c in ev:
            if prev is not None and t > prev and cur:
                live = [k for k, v in cur.items() if v > 0]
                if live:
                    dur = (t - prev) / 1e6
                    for k in live:
                        active[k][j] += dur / len(live)
                    if len(live) == 1:
                        excl[live[0]][j] += dur
                    else:
                        shared[j] += dur
            cur[c] = cur.get(c, 0) + d
            prev = t

    busy_ms = np.array([union(b) for b in busy])
    busy_k_ms = np.array([union(b) for b in busy_k])
    busy_c_ms = np.array([union(b) for b in busy_c])
    wall = span / 1e6
    idle = wall - busy_ms
    gap = np.append((starts[1:] - ends[:-1]) / 1e6, 0.0)   # host time between two rounds

    header = (['round', 'wall_ms', 'width', 'host_gap_ms', 'gpu_busy_ms', 'gpu_busy_kernels_ms',
               'gpu_busy_copy_ms', 'gpu_busy_sum_ms', 'gpu_idle_ms'] + CATS +
              ['cpu_compute_ms', 'cpu_calls', 'host_graph_launch_ms', 'host_ple_rows_ms',
               'host_residency_ms', 'host_commit_output_ms'])
    with open(out_csv, 'w') as f:
        f.write(','.join(header) + '\n')
        for j in range(n):
            row = [j, round(wall[j], 4), w[j], round(gap[j], 4), round(busy_ms[j], 4),
                   round(busy_k_ms[j], 4),
                   round(busy_c_ms[j], 4), round(gpu[j], 4), round(idle[j], 4)]
            row += [round(cat[c][j], 4) for c in CATS]
            row += [round(cpu[j], 4), int(cpu_calls[j]), round(launch[j], 4), round(ple[j], 4),
                    round(resid[j], 4), round(commit_out[j], 4)]
            f.write(','.join(str(x) for x in row) + '\n')

    def stat(v):
        return {'median': float(np.median(v)), 'p90': float(np.percentile(v, 90)),
                'mean': float(v.mean()), 'p10': float(np.percentile(v, 10))}

    # per-verify-width medians
    widths_sorted = sorted(set(int(x) for x in w if x))
    by_width = {}
    for ww in widths_sorted:
        m = w == ww
        by_width[ww] = {
            'rounds': int(m.sum()),
            'wall_ms': float(np.median(wall[m])),
            'gpu_busy_ms': float(np.median(busy_ms[m])),
            'gpu_idle_ms': float(np.median(idle[m])),
            'cpu_wait_ms': float(np.median(cat['cpu_wait'][m])),
            'expert_compute_ms': float(np.median(cat['expert_compute'][m])),
            'expert_staging_ms': float(np.median(cat['expert_staging'][m])),
            'landing_htod_ms': float(np.median(cat['landing_htod'][m])),
            'dense_ms': float(np.median(cat['dense_projection'][m] + cat['hyper_connection'][m]
                                         + cat['attention'][m] + cat['gdn'][m]
                                         + cat['shared_expert_mlp'][m])),
            'cpu_compute_ms': float(np.median(cpu[m])),
        }

    # the staging split and the per-kernel table, as CSVs beside the round table
    import os
    base = os.path.splitext(out_csv)[0]
    with open(base.replace('rounds-', 'staging-') + '.csv', 'w') as f:
        f.write('round,wall_ms,' + ','.join(stage_parts) + '\n')
        for j in range(n):
            f.write(','.join([str(j), str(round(wall[j], 4))] +
                             [str(round(stage_parts[k][j], 4)) for k in stage_parts]) + '\n')
    with open(base.replace('rounds-', 'kernels-') + '.csv', 'w') as f:
        f.write('kernel,category,launches_per_round,ms_per_round_median,ms_per_round_p90,' +
                'corr_with_wall\n')
        cnt = {}
        for s, e, g, name in acts:
            i = int(np.searchsorted(starts, s, 'right') - 1)
            if 0 <= i < n:
                cnt[name] = cnt.get(name, 0) + 1
        for name, v in sorted(per_kernel.items(), key=lambda kv: -kv[1].sum()):
            corr = float(np.corrcoef(v, wall)[0, 1]) if v.sum() > 0 and v.std() > 0 else 0.0
            cats_ms = sorted(kcat[name].items(), key=lambda kv: -kv[1])
            catname = cats_ms[0][0] if len(cats_ms) == 1 else cats_ms[0][0] + '+' + cats_ms[1][0]
            f.write(f"{name},{catname},{cnt[name] / n:.2f},{np.median(v):.4f},"
                    f"{np.percentile(v, 90):.4f},{corr:.3f}\n")

    tot_wall = float(wall.sum())
    summary = {
        'class': cls, 'rounds': n,
        'total_wall_ms': round(tot_wall, 1),
        'round_ms': stat(wall), 'gpu_busy_ms': stat(busy_ms), 'gpu_idle_ms': stat(idle),
        'host_gap_between_rounds_ms': {'median': float(np.median(gap)), 'p90': float(np.percentile(gap, 90)),
                                       'sum_ms': round(float(gap.sum()), 1)},
        'gpu_busy_kernels_ms': stat(busy_k_ms), 'gpu_busy_copy_ms': stat(busy_c_ms),
        'gpu_busy_sum_ms': stat(gpu),
        'cpu_compute_ms': stat(cpu), 'cpu_calls_per_round': float(cpu_calls.mean()),
        'widths': {int(k): int(v) for k, v in zip(*np.unique(w, return_counts=True))},
        'by_width': by_width,
        'staging_parts_ms_per_round': {k: {'median': float(np.median(v)),
                                          'p90': float(np.percentile(v, 90)),
                                          'share_of_wall_pct': round(100 * float(v.sum()) / float(wall.sum()), 2)}
                                       for k, v in stage_parts.items()},
        'corr_wall_vs_staging_copies': float(np.corrcoef(
            cat['expert_staging'] + cat['landing_htod'], wall)[0, 1]),
        'corr_wall_vs_cpu_wait': float(np.corrcoef(cat['cpu_wait'], wall)[0, 1]),
        'cpu_compute_exposed_pct': round(100 * float(cat['cpu_wait'].sum()) /
                                         max(1e-9, float(cpu.sum())), 1),
        'categories_ms_per_round': {c: {
            'median': float(np.median(cat[c])), 'p90': float(np.percentile(cat[c], 90)),
            'active_median': float(np.median(active[c])),
            'exclusive_median': float(np.median(excl[c])),
            'sum_share_pct': round(100 * float(cat[c].sum()) / tot_wall, 2),
            'removal_gain_median': float(np.median(gain[c])),
            'removal_gain_p90': float(np.percentile(gain[c], 90)),
            'removal_gain_pct_of_wall': round(100 * float(gain[c].sum()) / tot_wall, 2),
            'exclusive_share_pct': round(100 * float(excl[c].sum()) / tot_wall, 2)} for c in CATS},
        'shared_overlap_ms_per_round': float(np.median(shared)),
        'host_ms_per_round': {k: float(np.median(v)) for k, v in
                              {'graph_launch': launch, 'ple_rows': ple, 'residency': resid,
                               'commit_output': commit_out}.items()},
        'graph_ms_total': {str(k): round(v, 1) for k, v in sorted(gms.items(), key=lambda kv: -kv[1])},
    }
    print(json.dumps(summary, indent=1))
    return summary


if __name__ == '__main__':
    analyse(sys.argv[1], sys.argv[2], sys.argv[3])
