"""How much of a decode session's expert misses predicted-miss warming (INFERNIX_TMP_CPU_WARM) would have named.
Python 3.11 + numpy.

The warming publishes, before each decode or verification round, the experts the engine's routing-sequence predictor
(route_predictor.TransitionPredictor, RoutePredictor operation for operation) names for each layer among the experts
VRAM does not hold; the CPU team prefetches their host records. Warming pays only on the misses it names, and costs DRAM
bandwidth on the ones it names in vain. Over engine route traces (`infernix-serve --route-trace FILE`), this replays
the engine's residency as replay.py's engine arm does (host_tier.TierSim, full mode: every miss from host memory) and
scores each scored round's misses against the list the warming would have published before it:

- recall: misses the list named / misses (the share the warming can turn into cache hits);
- precision: named records the round computed / named records (the rest is bandwidth spent in vain);
- records per layer: the list's mean length a layer, and the window's bytes at --ahead layers (what the CPU's L3
  must hold: a 9950X3D's V-cache CCD has 96 MiB).

Misses here are every routed expert outside VRAM, whether the CPU computes it or the link stages it; the engine log's
`expert cache` counters give the CPU's share. Experts the SSD tier holds only on disk are named too (the engine
leaves them out), so recall is an upper bound when the tier serves part of the session.

    python3.11 -m tools.expert_cache_replay.warm_recall routes.bin --per-layer 2,4,8 --ahead 3
"""
import argparse

import numpy as np

from . import host_tier as ht
from . import replay as rp
from . import route_predictor as rpred


class WarmScore:
    def __init__(self, per_layer, layers):
        self.per_layer = per_layer
        self.misses = np.zeros(layers, np.int64)
        self.named_misses = np.zeros(layers, np.int64)
        self.named = np.zeros(layers, np.int64)
        self.named_used = np.zeros(layers, np.int64)
        self.groups = 0

    def add(self, layer, missed, named, used):
        """One (round, layer): the round's missed keys, the keys the list named (outside VRAM), the round's keys."""
        self.misses[layer] += missed.size
        self.named[layer] += named.size
        if named.size:
            self.named_misses[layer] += np.intersect1d(missed, named, assume_unique=True).size
            self.named_used[layer] += np.intersect1d(used, named, assume_unique=True).size
        self.groups += 1

    def report(self, layers, ahead, record_mib):
        misses, named = int(self.misses.sum()), int(self.named.sum())
        recall = self.named_misses.sum() / misses if misses else float('nan')
        precision = self.named_used.sum() / named if named else float('nan')
        rounds = self.groups / layers if layers else 0
        per_layer = named / self.groups if self.groups else 0.0
        with np.errstate(invalid='ignore', divide='ignore'):
            layer_recall = np.where(self.misses > 0, self.named_misses / np.maximum(self.misses, 1), np.nan)
        worst = np.nanargmin(layer_recall) if np.isfinite(layer_recall).any() else -1
        lines = [f'per layer {self.per_layer}: recall {recall:.1%} of {misses} misses, precision {precision:.1%} of '
                 f'{named} named records, {per_layer:.2f} named records a layer ({per_layer * ahead * record_mib:.0f} MiB '
                 f'in a {ahead}-layer window), {rounds:.0f} scored rounds']
        if worst >= 0:
            lines.append(f'  worst layer {worst}: recall {layer_recall[worst]:.1%} of {int(self.misses[worst])} misses')
        return '\n'.join(lines)


def score(traces, geo, per_layers, warmup_tokens, frames):
    """Replays the traces through the engine's residency and one predictor per `per_layers` value."""
    header = {'layers': geo.layers, 'experts': geo.experts, 'top_k': geo.top_k, 'frames': frames}
    sim = ht.TierSim(header, vram=frames, ram_slots=None, prior='none', vram_budget='rule',
                     prompt_seed=(ht.PROMPT_SEED_CREDIT, 0, 0), follow_frames=True)
    predictors = [rpred.TransitionPredictor(geo.layers, geo.experts, p) for p in per_layers]
    scores = [WarmScore(p, geo.layers) for p in per_layers]
    seen = 0
    observed = False
    for t in traces:
        for r in t.rounds:
            scored = r.kind in (ht.DECODE, ht.VERIFY) and seen >= warmup_tokens and observed
            if scored:
                for layer in range(geo.layers):
                    used = rp.round_keys(r, geo, layer)
                    missed = used[~sim.vram_visible(used)]
                    layer_keys = np.arange(geo.experts, dtype=np.int64) + layer * geo.experts
                    outside = ~sim.vram_visible(layer_keys)
                    for predictor, s in zip(predictors, scores):
                        s.add(layer, missed, predictor.predict(layer, outside=outside), used)
            if r.kind in (ht.DECODE, ht.VERIFY):
                seen += r.tokens
            sim.step(r)
            # The engine's predictor observes every round's routes once it settles (ExpertResidency::route_round).
            for predictor in predictors:
                predictor.observe(r)
            observed = True
    return scores


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('traces', nargs='+', help='engine route-trace files (infernix-serve --route-trace)')
    ap.add_argument('--per-layer', default='2,4,8', help='the predictor\'s experts per layer and lane, comma-separated')
    ap.add_argument('--ahead', type=int, default=3, help='the warming window in layers (INFERNIX_TMP_CPU_WARM\'s second value)')
    ap.add_argument('--warmup-tokens', type=int, default=2048, help='decode tokens replayed before scoring')
    ap.add_argument('--frames', type=int, default=0, help='VRAM expert frames (default: the trace\'s)')
    ap.add_argument('--record-mib', type=float, default=2.64, help='one expert record in MiB (Dense8: 2.64)')
    args = ap.parse_args(argv)
    geo, traces = rp.read_route_traces(args.traces)
    frames = args.frames or rp.trace_frames(traces)
    if not frames:
        ap.error('the traces record no frame count: pass --frames')
    per_layers = [int(x) for x in args.per_layer.split(',') if x]
    print(f'{len(traces)} trace(s): {geo.layers} layers, {geo.experts} experts, top-{geo.top_k}; {frames} frames; '
          f'warm-up {args.warmup_tokens} decode tokens')
    for s in score(traces, geo, per_layers, args.warmup_tokens, frames):
        print(s.report(geo.layers, args.ahead, args.record_mib))


if __name__ == '__main__':
    main()
