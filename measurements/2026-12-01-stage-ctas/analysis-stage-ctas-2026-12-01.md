# Stage-CTA A/B — the paired tables (2026-12-01)

Source: `results-2026-12-01.csv` (120 rows: 96 measured + 24 warm-up, all `status=ok`), log
`window-2026-12-01.log`, 24 startup lines in `startup-lines-2026-12-01.txt`. Build `origin/x3d`
commit `623e4db7`. Pairing: each arm against `baseline` **inside the same cycle**, so the machine's
drift between cycles cancels; the bar for "beyond the noise" is |t| ≥ 3, all 6 pairs on one side and
a mean gain above the baseline's own spread, on every class. Machine drift on this box is ±5-11 %.

Note one row: cycle 1's `stage64` run had a cold prefix cache (`cached_tokens = 0` on all four
classes, every other row hits the cache), which is why its `prefill_tok_s` / `ttft_ms` / `host_pct_mean`
are wild. `decode_tok_s` is measured on the decode window only, so the primary table is clean; the
robustness re-run excluding cycle 1 is in the report.

## Primary: decode tok/s

```
files: results-2026-12-01.csv   rows: 96   cycles: 6   arms: baseline, stage32, stage48, stage64

=== decode_tok_s: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6      161.6      161.7       0.06     6.13   0.02    3/3     0.1%    -5.9%      4
             pair  cycle=1 arm=167.8 base=162.4 diff=+5.38 (+3.3%)
             pair  cycle=2 arm=158.4 base=151.3 diff=+7.05 (+4.7%)
             pair  cycle=3 arm=165.0 base=163.3 diff=+1.65 (+1.0%)
             pair  cycle=4 arm=159.5 base=169.4 diff=-9.97 (-5.9%)
             pair  cycle=5 arm=158.5 base=160.4 diff=-1.90 (-1.2%)
             pair  cycle=6 arm=160.8 base=162.7 diff=-1.83 (-1.1%)
stage32      code      0.0    6      154.8      155.8       0.97     4.26   0.56    4/2     0.6%    -2.5%      4
             pair  cycle=1 arm=155.0 base=154.8 diff=+0.26 (+0.2%)
             pair  cycle=2 arm=154.1 base=157.4 diff=-3.29 (-2.1%)
             pair  cycle=3 arm=152.7 base=151.6 diff=+1.11 (+0.7%)
             pair  cycle=4 arm=152.4 base=156.4 diff=-3.97 (-2.5%)
             pair  cycle=5 arm=163.5 base=158.1 diff=+5.40 (+3.4%)
             pair  cycle=6 arm=157.1 base=150.8 diff=+6.29 (+4.2%)
stage32      prose_it  0.0    6      157.6      158.5       0.91     6.08   0.37    3/3     0.6%    -3.0%      3
             pair  cycle=1 arm=150.2 base=154.6 diff=-4.42 (-2.9%)
             pair  cycle=2 arm=164.6 base=164.3 diff=+0.29 (+0.2%)
             pair  cycle=3 arm=156.1 base=160.9 diff=-4.78 (-3.0%)
             pair  cycle=4 arm=160.1 base=155.8 diff=+4.31 (+2.8%)
             pair  cycle=5 arm=164.5 base=153.3 diff=+11.28 (+7.4%)
             pair  cycle=6 arm=155.8 base=157.0 diff=-1.19 (-0.8%)
stage32      short     0.0    6      167.7      166.4      -1.23    13.69  -0.22    3/3    -0.4%   -13.2%      1
             pair  cycle=1 arm=158.0 base=182.1 diff=-24.10 (-13.2%)
             pair  cycle=2 arm=170.6 base=160.1 diff=+10.53 (+6.6%)
             pair  cycle=3 arm=169.3 base=160.9 diff=+8.39 (+5.2%)
             pair  cycle=4 arm=163.2 base=164.0 diff=-0.73 (-0.4%)
             pair  cycle=5 arm=166.9 base=177.2 diff=-10.28 (-5.8%)
             pair  cycle=6 arm=170.6 base=161.8 diff=+8.83 (+5.5%)
stage48      agentic   0.0    6      161.6      161.4      -0.21    10.11  -0.05    3/3    -0.0%    -8.0%      1
             pair  cycle=1 arm=149.4 base=162.4 diff=-12.98 (-8.0%)
             pair  cycle=2 arm=162.7 base=151.3 diff=+11.36 (+7.5%)
             pair  cycle=3 arm=157.3 base=163.3 diff=-5.96 (-3.7%)
             pair  cycle=4 arm=161.8 base=169.4 diff=-7.67 (-4.5%)
             pair  cycle=5 arm=164.2 base=160.4 diff=+3.76 (+2.3%)
             pair  cycle=6 arm=172.9 base=162.7 diff=+10.25 (+6.3%)
stage48      code      0.0    6      154.8      155.8       1.00     3.68   0.67    5/1     0.7%    -3.7%      2
             pair  cycle=1 arm=159.8 base=154.8 diff=+5.01 (+3.2%)
             pair  cycle=2 arm=151.5 base=157.4 diff=-5.89 (-3.7%)
             pair  cycle=3 arm=153.4 base=151.6 diff=+1.85 (+1.2%)
             pair  cycle=4 arm=158.8 base=156.4 diff=+2.36 (+1.5%)
             pair  cycle=5 arm=158.5 base=158.1 diff=+0.46 (+0.3%)
             pair  cycle=6 arm=153.0 base=150.8 diff=+2.21 (+1.5%)
stage48      prose_it  0.0    6      157.6      161.5       3.82     5.75   1.63    5/1     2.5%    -3.5%      2
             pair  cycle=1 arm=166.4 base=154.6 diff=+11.77 (+7.6%)
             pair  cycle=2 arm=158.5 base=164.3 diff=-5.75 (-3.5%)
             pair  cycle=3 arm=166.7 base=160.9 diff=+5.86 (+3.6%)
             pair  cycle=4 arm=159.1 base=155.8 diff=+3.30 (+2.1%)
             pair  cycle=5 arm=158.9 base=153.3 diff=+5.64 (+3.7%)
             pair  cycle=6 arm=159.1 base=157.0 diff=+2.09 (+1.3%)
stage48      short     0.0    6      167.7      164.6      -3.05    12.74  -0.59    2/4    -1.5%   -10.0%      5
             pair  cycle=1 arm=165.9 base=182.1 diff=-16.19 (-8.9%)
             pair  cycle=2 arm=173.4 base=160.1 diff=+13.38 (+8.4%)
             pair  cycle=3 arm=170.2 base=160.9 diff=+9.33 (+5.8%)
             pair  cycle=4 arm=160.4 base=164.0 diff=-3.56 (-2.2%)
             pair  cycle=5 arm=159.5 base=177.2 diff=-17.70 (-10.0%)
             pair  cycle=6 arm=158.2 base=161.8 diff=-3.58 (-2.2%)
stage64      agentic   0.0    6      161.6      162.7       1.07     8.94   0.29    3/3     0.8%    -5.5%      3
             pair  cycle=1 arm=170.8 base=162.4 diff=+8.35 (+5.1%)
             pair  cycle=2 arm=163.5 base=151.3 diff=+12.15 (+8.0%)
             pair  cycle=3 arm=154.3 base=163.3 diff=-9.02 (-5.5%)
             pair  cycle=4 arm=160.2 base=169.4 diff=-9.27 (-5.5%)
             pair  cycle=5 arm=165.0 base=160.4 diff=+4.64 (+2.9%)
             pair  cycle=6 arm=162.3 base=162.7 diff=-0.40 (-0.2%)
stage64      code      0.0    6      154.8      156.3       1.49     6.72   0.54    3/3     1.0%    -5.2%      4
             pair  cycle=1 arm=164.8 base=154.8 diff=+10.07 (+6.5%)
             pair  cycle=2 arm=155.1 base=157.4 diff=-2.26 (-1.4%)
             pair  cycle=3 arm=158.8 base=151.6 diff=+7.25 (+4.8%)
             pair  cycle=4 arm=148.3 base=156.4 diff=-8.09 (-5.2%)
             pair  cycle=5 arm=161.6 base=158.1 diff=+3.51 (+2.2%)
             pair  cycle=6 arm=149.2 base=150.8 diff=-1.54 (-1.0%)
stage64      prose_it  0.0    6      157.6      159.5       1.82     7.26   0.61    4/2     1.3%    -7.1%      2
             pair  cycle=1 arm=161.5 base=154.6 diff=+6.88 (+4.4%)
             pair  cycle=2 arm=152.7 base=164.3 diff=-11.59 (-7.1%)
             pair  cycle=3 arm=160.2 base=160.9 diff=-0.65 (-0.4%)
             pair  cycle=4 arm=160.5 base=155.8 diff=+4.76 (+3.1%)
             pair  cycle=5 arm=161.5 base=153.3 diff=+8.22 (+5.4%)
             pair  cycle=6 arm=160.3 base=157.0 diff=+3.31 (+2.1%)
stage64      short     0.0    6      167.7      169.1       1.44    11.26   0.31    3/3     1.1%    -6.5%      5
             pair  cycle=1 arm=171.6 base=182.1 diff=-10.47 (-5.7%)
             pair  cycle=2 arm=166.4 base=160.1 diff=+6.32 (+3.9%)
             pair  cycle=3 arm=175.7 base=160.9 diff=+14.85 (+9.2%)
             pair  cycle=4 arm=161.6 base=164.0 diff=-2.32 (-1.4%)
             pair  cycle=5 arm=165.6 base=177.2 diff=-11.51 (-6.5%)
             pair  cycle=6 arm=173.5 base=161.8 diff=+11.76 (+7.3%)

=== the baseline's own spread across cycles, decode_tok_s (the noise a difference must beat)
class     T    cycles       mean       sd        min        max  spread %
agentic   0.0       6      161.6     5.88      151.3      169.4     11.2%
code      0.0       6      154.8     3.06      150.8      158.1      4.7%
prose_it  0.0       6      157.6     4.16      153.3      164.3      7.0%
short     0.0       6      167.7     9.49      160.1      182.1     13.1%

wrote a1.csv
```

## Secondary: acceptance, CPU-served, hit rate, prefill, TTFT, host

```
files: results-2026-12-01.csv   rows: 96   cycles: 6   arms: baseline, stage32, stage48, stage64

=== acceptance_pct: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6       71.4       68.5      -2.96     4.37  -1.66    2/4    -4.0%   -12.7%      5
stage32      code      0.0    6       71.1       72.4       1.32     7.30   0.44    3/3     2.1%   -12.8%      6
stage32      prose_it  0.0    6       69.0       69.2       0.24     4.97   0.12    3/3     0.7%    -8.5%      3
stage32      short     0.0    6       65.9       67.8       1.92     6.97   0.68    4/2     3.5%   -10.4%      1
stage48      agentic   0.0    6       71.4       72.1       0.64     5.19   0.30    3/3     1.1%    -8.8%      5
stage48      code      0.0    6       71.1       75.3       4.23     6.42   1.61    5/1     6.3%    -1.8%      4
stage48      prose_it  0.0    6       69.0       70.4       1.42     4.54   0.77    4/2     2.3%    -6.4%      2
stage48      short     0.0    6       65.9       63.6      -2.31     7.17  -0.79    2/4    -2.9%   -15.4%      1
stage64      agentic   0.0    6       71.4       69.9      -1.47     2.21  -1.64    2/4    -2.0%    -6.9%      5
stage64      code      0.0    6       71.1       72.2       1.15     9.36   0.30    3/3     2.2%   -15.2%      3
stage64      prose_it  0.0    6       69.0       68.4      -0.58     4.65  -0.31    4/2    -0.5%    -9.8%      3
stage64      short     0.0    6       65.9       66.2       0.34     8.22   0.10    3/3     1.2%   -12.5%      5

=== cpu_served_per_1k_routed: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6      114.9      111.7      -3.24     6.85  -1.16    2/4    -2.5%   -12.1%      2
stage32      code      0.0    6      109.0      113.1       4.07    24.72   0.40    3/3     5.8%   -21.9%      6
stage32      prose_it  0.0    6      105.3      105.4       0.10     4.37   0.05    3/3     0.2%    -5.4%      3
stage32      short     0.0    6       83.7       92.8       9.16    14.90   1.51    3/3    12.0%    -4.3%      1
stage48      agentic   0.0    6      114.9      115.5       0.53    16.58   0.08    3/3     1.2%   -18.5%      2
stage48      code      0.0    6      109.0      118.8       9.74    18.92   1.26    4/2    10.5%   -11.1%      1
stage48      prose_it  0.0    6      105.3      104.3      -1.02     5.27  -0.47    3/3    -0.9%    -8.8%      3
stage48      short     0.0    6       83.7       85.5       1.80    10.29   0.43    4/2     2.7%   -12.7%      1
stage64      agentic   0.0    6      114.9      110.7      -4.24    13.77  -0.75    3/3    -3.3%   -18.2%      1
stage64      code      0.0    6      109.0      109.3       0.26    30.56   0.02    2/4     3.3%   -27.0%      3
stage64      prose_it  0.0    6      105.3      102.9      -2.37     5.48  -1.06    3/3    -2.2%    -8.2%      3
stage64      short     0.0    6       83.7       83.8       0.13    15.64   0.02    3/3     0.9%   -14.0%      1

=== expert_hit_pct: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6       84.1       85.1       1.01     1.04   2.36    6/0     1.2%     0.0%      3
stage32      code      0.0    6       84.8       84.2      -0.60     4.45  -0.33    3/3    -0.6%    -9.1%      4
stage32      prose_it  0.0    6       85.7       85.6      -0.05     0.78  -0.15    3/3    -0.0%    -1.1%      5
stage32      short     0.0    6       89.1       87.9      -1.27     2.04  -1.53    3/3    -1.4%    -4.6%      2
stage48      agentic   0.0    6       84.1       83.9      -0.16     2.46  -0.16    2/4    -0.2%    -3.4%      1
stage48      code      0.0    6       84.8       82.9      -1.89     3.12  -1.48    2/4    -2.2%    -7.5%      5
stage48      prose_it  0.0    6       85.7       85.7      -0.03     0.98  -0.08    3/3    -0.0%    -1.2%      5
stage48      short     0.0    6       89.1       88.9      -0.23     1.74  -0.32    2/4    -0.2%    -3.2%      2
stage64      agentic   0.0    6       84.1       83.5      -0.56     3.05  -0.45    3/3    -0.6%    -6.6%      1
stage64      code      0.0    6       84.8       84.7      -0.09     5.35  -0.04    4/2     0.0%    -7.7%      4
stage64      prose_it  0.0    6       85.7       86.0       0.34     0.82   1.03    4/2     0.4%    -0.7%      4
stage64      short     0.0    6       89.1       89.0      -0.14     2.16  -0.16    3/3    -0.1%    -4.4%      6

=== prefill_tok_s: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6       52.8       54.3       1.50    13.89   0.26    4/2     5.6%   -33.6%      6
stage32      code      0.0    6      161.5      176.4      14.98    30.44   1.21    4/2    14.8%    -8.5%      5
stage32      prose_it  0.0    6      174.9      194.8      19.87    33.63   1.45    4/2    17.4%    -6.5%      1
stage32      short     0.0    6      177.5      195.0      17.50    37.37   1.15    4/2    16.3%    -3.9%      3
stage48      agentic   0.0    6       52.8       64.3      11.50    17.68   1.59    4/2    26.1%   -25.8%      6
stage48      code      0.0    6      161.5      170.9       9.49    34.78   0.67    2/4    12.1%    -7.8%      6
stage48      prose_it  0.0    6      174.9      196.0      21.08    35.48   1.46    5/1    18.7%    -3.6%      3
stage48      short     0.0    6      177.5      191.2      13.71    40.93   0.82    2/4    14.6%    -6.7%      5
stage64      agentic   0.0    6       52.8     1689.6    1636.74  4016.18   1.00    4/2  3538.8%   -26.7%      6
stage64      code      0.0    6      161.5     1091.7     930.25  2364.07   0.96    2/4  1021.0%   -50.8%      5
stage64      prose_it  0.0    6      174.9      715.9     541.04  1257.83   1.05    5/1   283.9%    -3.6%      3
stage64      short     0.0    6      177.5      809.1     631.60  1591.09   0.97    3/3   632.1%   -50.8%      2

=== ttft_ms: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6      135.2      130.7      -4.50    30.63  -0.36    2/4    -0.4%   -25.1%      5
stage32      code      0.0    6       45.9       39.8      -6.13    13.46  -1.12    2/4    -8.7%   -43.5%      1
stage32      prose_it  0.0    6       42.6       36.0      -6.55    12.85  -1.25    2/4   -10.5%   -45.4%      2
stage32      short     0.0    6       41.8       35.9      -5.89    13.35  -1.08    2/4    -9.0%   -47.6%      1
stage48      agentic   0.0    6      135.2      111.2     -23.97    36.27  -1.62    2/4   -14.5%   -37.9%      2
stage48      code      0.0    6       45.9       41.0      -4.96    14.61  -0.83    4/2    -5.5%   -45.3%      1
stage48      prose_it  0.0    6       42.6       35.7      -6.84    13.43  -1.25    1/5   -11.0%   -47.9%      2
stage48      short     0.0    6       41.8       36.7      -5.13    14.05  -0.89    4/2    -6.8%   -48.6%      1
stage64      agentic   0.0    6      135.2     2100.2    1964.95  4801.38   1.00    3/3  1301.1%    -4.5%      2
stage64      code      0.0    6       45.9      259.0     213.02   485.34   1.08    5/1   297.1%    -6.0%      2
stage64      prose_it  0.0    6       42.6      203.9     161.33   416.64   0.95    2/4   463.2%   -52.1%      2
stage64      short     0.0    6       41.8      244.2     202.42   479.87   1.03    4/2   300.5%    -7.3%      5

=== host_pct_mean: paired difference vs 'baseline', inside each cycle
arm          class     T      n       base        arm  mean diff       sd      t   sign   mean %  worst %  cycle
stage32      agentic   0.0    6        8.1        8.5       0.44     0.82   1.33    5/1     6.0%   -10.6%      5
stage32      code      0.0    6        7.3        7.0      -0.35     0.89  -0.97    1/4    -4.8%   -16.9%      6
stage32      prose_it  0.0    6        7.5        7.4      -0.10     0.52  -0.45    2/4    -1.2%    -9.7%      5
stage32      short     0.0    6        7.6        7.8       0.15     0.84   0.44    3/3     2.0%    -8.9%      2
stage48      agentic   0.0    6        8.1        8.0      -0.06     0.70  -0.21    2/3    -0.6%   -11.0%      6
stage48      code      0.0    6        7.3        7.1      -0.22     0.40  -1.33    2/4    -2.9%   -10.1%      2
stage48      prose_it  0.0    6        7.5        7.3      -0.16     0.64  -0.62    3/3    -1.9%   -15.5%      5
stage48      short     0.0    6        7.6        7.5      -0.17     0.56  -0.74    2/3    -2.1%    -9.5%      3
stage64      agentic   0.0    6        8.1       12.0       3.93    10.54   0.91    4/2    52.8%   -22.5%      5
stage64      code      0.0    6        7.3        9.1       1.75     5.08   0.84    2/3    23.7%   -13.5%      2
stage64      prose_it  0.0    6        7.5        8.9       1.40     4.42   0.78    3/3    18.8%   -25.9%      2
stage64      short     0.0    6        7.6        9.1       1.45     4.02   0.88    2/3    18.5%    -7.1%      6

=== the baseline's own spread across cycles, acceptance_pct (the noise a difference must beat)
class     T    cycles       mean       sd        min        max  spread %
agentic   0.0       6       71.4     2.81       68.8       76.6     10.9%
code      0.0       6       71.1     5.58       64.8       79.8     21.1%
prose_it  0.0       6       69.0     3.99       64.9       74.4     13.7%
short     0.0       6       65.9     4.75       60.0       72.1     18.4%

wrote a2.csv
```

## Pooled, the gate, and the dose-response (analyze-pool.py)

```

=== pooled pairs, metric decode_tok_s (4 classes x 6 cycles), vs 'baseline'
arm         CTAs   n     base      arm  mean diff      sd      t   sign   mean %
stage32       32  24    160.4    160.6       0.18    7.86   0.11  13/11    0.26%
stage48       48  24    160.4    160.8       0.39    8.60   0.22   15/9    0.41%
stage64       64  24    160.4    161.9       1.46    8.14   0.88  13/11    1.04%

=== the gate: |t| >= 3, 6/6 on one side, mean % > the baseline's spread (agentic 11.2%  code 4.7%  prose_it 7.0%  short 13.1%)
arm                       agentic                   code               prose_it                  short   verdict
stage32        +0.1% t+0.02 3/3 -     +0.6% t+0.56 4/2 -     +0.6% t+0.37 3/3 -     -0.4% t-0.22 3/3 -   no
stage48        -0.0% t-0.05 3/3 -     +0.7% t+0.67 5/1 -     +2.5% t+1.63 5/1 -     -1.5% t-0.59 2/4 -   no
stage64        +0.8% t+0.29 3/3 -     +1.0% t+0.54 3/3 -     +1.3% t+0.61 4/2 -     +1.1% t+0.31 3/3 -   no

=== dose-response: mean % vs the baseline, 16 CTAs -> 32, 48, 64
class           32       48       64   slope   peak
agentic       0.1%    -0.0%     0.8%   up       64  (non-monotone)
code          0.6%     0.7%     1.0%   up       64  (monotone)
prose_it      0.6%     2.5%     1.3%   up       48  (non-monotone)
short        -0.4%    -1.5%     1.1%   up       64  (non-monotone)
POOLED        0.3%     0.4%     1.0%   up       64  (monotone)

baseline's own spread across cycles, decode_tok_s: agentic 11.2%  code 4.7%  prose_it 7.0%  short 13.1%
```

## Per round (analyze-rounds.py; rounds from the engine request log, PCIe-served = routed − hits − cpu)

```

=== pooled over the 4 classes (24 pairs), per round
arm                  rounds   jobs_per_round   hits_per_round    cpu_per_round   pcie_per_round   toks_per_round     ms_per_round
stage32        +5.3% t+0.66     -0.6% t-0.46     -1.0% t-0.71     +4.2% t+0.30     +6.0% t-0.16     +0.4% t-0.14     +0.1% t-0.20
stage48        +1.5% t-0.21     +2.4% t+0.81     +1.5% t+0.58     +7.0% t+1.09    +16.0% t+1.49     +3.1% t+0.84     +2.8% t+0.79
stage64        +2.8% t+0.10     +1.4% t+0.29     +0.9% t+0.29     +2.7% t-0.10    +16.7% t+0.65     +1.4% t+0.15     +0.5% t-0.11

=== rounds: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6    285.50    331.00     45.500  75.989   1.47    4/2    22.7%
stage32    code        6    361.00    345.83    -15.167  52.526  -0.71    3/3    -3.7%
stage32    prose_it    6    359.83    365.83      6.000  33.431   0.44    3/3     2.1%
stage32    short       6    387.00    382.33     -4.667  60.464  -0.19    4/2    -0.2%
stage48    agentic     6    285.50    290.33      4.833  94.508   0.13    2/4     8.6%
stage48    code        6    361.00    332.33    -28.667  52.321  -1.34    3/3    -7.5%
stage48    prose_it    6    359.83    354.83     -5.000  35.799  -0.34    2/4    -1.0%
stage48    short       6    387.00    405.17     18.167  58.707   0.76    4/2     5.8%
stage64    agentic     6    285.50    304.17     18.667  76.338   0.60    4/2    12.0%
stage64    code        6    361.00    347.50    -13.500  74.202  -0.45    3/3    -2.2%
stage64    prose_it    6    359.83    366.33      6.500  20.027   0.79    2/3     2.1%
stage64    short       6    387.00    380.17     -6.833  67.298  -0.25    3/3    -0.7%

=== jobs_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6   1062.19   1003.10    -59.087  96.492  -1.50    2/4    -5.1%
stage32    code        6   1088.10   1134.37     46.274 144.102   0.79    3/3     4.6%
stage32    prose_it    6   1072.05   1046.58    -25.466  84.120  -0.74    2/4    -2.1%
stage32    short       6    994.67    991.91     -2.760 107.880  -0.06    2/4     0.3%
stage48    agentic     6   1062.19   1092.72     30.529 152.234   0.49    3/3     3.7%
stage48    code        6   1088.10   1170.86     82.758 152.528   1.33    3/3     8.1%
stage48    prose_it    6   1072.05   1078.72      6.672  91.786   0.18    4/2     0.9%
stage48    short       6    994.67    958.72    -35.950  99.390  -0.89    2/4    -3.1%
stage64    agentic     6   1062.19   1047.85    -14.341 116.921  -0.30    3/3    -0.8%
stage64    code        6   1088.10   1132.67     44.572 219.442   0.50    3/3     5.3%
stage64    prose_it    6   1072.05   1045.67    -26.377  45.335  -1.43    2/4    -2.3%
stage64    short       6    994.67   1023.83     29.154 141.671   0.50    2/4     3.5%

=== hits_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6    892.30    853.31    -38.995  73.893  -1.29    2/4    -4.0%
stage32    code        6    919.67    950.91     31.238  84.758   0.90    4/2     3.5%
stage32    prose_it    6    918.42    896.33    -22.087  64.328  -0.84    2/4    -2.2%
stage32    short       6    886.47    871.30    -15.176  89.984  -0.41    2/4    -1.2%
stage48    agentic     6    892.30    915.92     23.618 105.669   0.55    3/3     3.2%
stage48    code        6    919.67    966.92     47.246  98.635   1.17    4/2     5.4%
stage48    prose_it    6    918.42    924.01      5.597  75.202   0.18    4/2     0.8%
stage48    short       6    886.47    852.07    -34.404  76.430  -1.10    2/4    -3.5%
stage64    agentic     6    892.30    873.71    -18.595  69.099  -0.66    2/4    -1.7%
stage64    code        6    919.67    954.61     34.939 122.266   0.70    3/3     4.3%
stage64    prose_it    6    918.42    899.62    -18.796  35.372  -1.30    2/4    -1.9%
stage64    short       6    886.47    909.72     23.253 107.989   0.53    3/3     3.1%

=== cpu_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6    122.39    112.05    -10.345  17.081  -1.48    2/4    -7.2%
stage32    code        6    120.29    130.39     10.101  41.157   0.60    4/2    12.8%
stage32    prose_it    6    112.93    110.26     -2.679  12.070  -0.54    3/3    -1.8%
stage32    short       6     83.23     92.24      9.010  19.953   1.11    4/2    12.9%
stage48    agentic     6    122.39    126.63      4.235  33.166   0.31    4/2     6.2%
stage48    code        6    120.29    141.08     20.790  36.292   1.40    3/3    21.6%
stage48    prose_it    6    112.93    112.44     -0.494  10.752  -0.11    2/4    -0.0%
stage48    short       6     83.23     82.08     -1.152  16.976  -0.17    3/3     0.2%
stage64    agentic     6    122.39    115.48     -6.911  18.627  -0.91    3/3    -4.3%
stage64    code        6    120.29    126.36      6.075  60.298   0.25    2/4    13.5%
stage64    prose_it    6    112.93    107.61     -5.320   7.981  -1.63    2/4    -4.4%
stage64    short       6     83.23     86.81      3.582  27.569   0.32    2/4     6.2%

=== pcie_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6     47.49     37.75     -9.746   8.651  -2.76    1/5   -18.7%
stage32    code        6     48.14     53.07      4.936  28.175   0.43    3/3    22.2%
stage32    prose_it    6     40.69     39.99     -0.700   8.541  -0.20    3/3     0.9%
stage32    short       6     24.97     28.38      3.406   7.627   1.09    4/2    19.4%
stage48    agentic     6     47.49     50.17      2.676  17.139   0.38    3/3    10.3%
stage48    code        6     48.14     62.86     14.722  20.987   1.72    4/2    42.2%
stage48    prose_it    6     40.69     42.26      1.569   9.161   0.42    2/4     6.8%
stage48    short       6     24.97     24.58     -0.393   9.259  -0.10    2/4     4.7%
stage64    agentic     6     47.49     58.66     11.166  43.334   0.63    3/3    28.7%
stage64    code        6     48.14     51.70      3.558  37.289   0.23    2/4    27.4%
stage64    prose_it    6     40.69     38.43     -2.262   5.913  -0.94    4/2    -3.9%
stage64    short       6     24.97     27.29      2.319  10.379   0.55    2/4    14.8%

=== toks_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6      2.93      2.76     -0.169   0.296  -1.40    2/4    -5.2%
stage32    code        6      2.87      3.02      0.148   0.445   0.82    3/3     5.8%
stage32    prose_it    6      2.86      2.80     -0.052   0.271  -0.47    3/3    -1.4%
stage32    short       6      2.66      2.69      0.030   0.417   0.18    2/4     2.2%
stage48    agentic     6      2.93      3.03      0.097   0.478   0.50    3/3     4.3%
stage48    code        6      2.87      3.14      0.272   0.462   1.44    3/3    10.2%
stage48    prose_it    6      2.86      2.90      0.040   0.291   0.34    4/2     1.8%
stage48    short       6      2.66      2.54     -0.127   0.386  -0.80    2/4    -3.7%
stage64    agentic     6      2.93      2.84     -0.092   0.236  -0.95    3/3    -2.7%
stage64    code        6      2.87      3.01      0.138   0.677   0.50    3/3     6.5%
stage64    prose_it    6      2.86      2.80     -0.060   0.166  -0.89    3/2    -1.8%
stage64    short       6      2.66      2.73      0.065   0.503   0.32    3/3     3.5%

=== ms_per_round: paired difference vs 'baseline' (per round)
arm        class       n      base       arm  mean diff      sd      t   sign   mean %
stage32    agentic     6     18.14     17.05     -1.086   1.935  -1.38    2/4    -5.2%
stage32    code        6     18.54     19.40      0.853   3.246   0.64    4/2     5.4%
stage32    prose_it    6     18.09     17.68     -0.413   1.411  -0.72    3/3    -2.0%
stage32    short       6     15.85     16.16      0.303   1.473   0.50    2/4     2.2%
stage48    agentic     6     18.14     18.74      0.603   3.413   0.43    4/2     4.8%
stage48    code        6     18.54     20.16      1.618   3.115   1.27    3/3     9.6%
stage48    prose_it    6     18.09     17.91     -0.179   1.216  -0.36    2/4    -0.8%
stage48    short       6     15.85     15.39     -0.462   1.371  -0.83    2/4    -2.6%
stage64    agentic     6     18.14     17.43     -0.713   1.952  -0.90    4/2    -3.1%
stage64    code        6     18.54     19.31      0.767   5.044   0.37    2/4     6.3%
stage64    prose_it    6     18.09     17.53     -0.562   0.553  -2.49    1/5    -3.0%
stage64    short       6     15.85     16.10      0.248   2.263   0.27    2/4     1.9%

wrote analysis-rounds-2026-12-01.csv  (rows matched: 96/96)
```
