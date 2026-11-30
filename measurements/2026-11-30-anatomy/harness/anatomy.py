#!/usr/bin/env python3
"""anatomy.py - send the anatomy requests and write the per-round accounting.

One phase per call (the engine is restarted between phases by anatomy-run.sh):

    ./anatomy.py --phase A   --date 2026-12-01     # round clock (INFERNIX_TMP_REPLAY_BENCH on)
    ./anatomy.py --phase A2  --date 2026-12-01     # the same requests, switch off
    ./anatomy.py --phase B   --date 2026-12-01     # one nsys report per measured request

For every class in --classes (default agentic,short) it sends the fixed prompt from ../prompts
twice: once unmeasured (so its prefix is in the prefix cache and its experts are in the expert
cache), then the measured one. Temperature 0, 1024 output tokens, one request at a time.

What a row of anatomy-<date>-<phase>.csv holds, per request:

  wall and rate       the Chat Completions timings (decode tok/s, prefill tok/s, TTFT) and the
                      wall time of the HTTP call;
  round accounting    decode rounds, decode wall seconds, the host time exposed inside decode and
                      the GPU's waits inside decode, from the engine's --request-log-jsonl record;
  round clock         the deltas of the engine's `replay bench:` line: the rounds' device time, the
                      CPU-expert waits inside it, and the difference (what the GPU computed);
  per round           device ms, wait ms, computed ms, wall ms and the host gap (wall - device);
  experts             routed / hits / CPU-served, and host % from the `throughput` lines;
  drafts              rounds, drafted and accepted tokens and the rounds-by-draft-length histogram
                      (the replay-bench switch freezes the draft-length control, so this is where
                      that shows up);
  phase B             the .nsys-rep written around the measured request.

`--dry-run` prints the plan and exits without touching the engine. The engine's request log is read
for numbers only; it is never printed, and it is not published (it can hold prompt text).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import statistics
import subprocess
import sys
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
X3D = HERE.parent
PROMPTS = X3D / "prompts"
API = "http://127.0.0.1:8080"
CONTAINER = "infernix"
MODEL = "swift-1.5-flash-next-dense8"
SEED = 20261130

# /state in the container = the cache folder on the host (.env: INFERNIX_CACHE).
STATE_HOST = pathlib.Path("/work/l33thub/Models/Cache")
STATE_IN_CONTAINER = "/state"

CSV_FIELDS = [
    "phase", "class", "kind", "ts_utc", "status",
    "wall_s", "decode_tok_s", "prefill_tok_s", "ttft_ms", "decode_ms",
    "prompt_tokens", "output_tokens", "cached_tokens", "computed_prefill_tokens",
    "rounds", "decode_s", "host_exposed_s", "device_wait_exposed_s",
    "rb_rounds", "rb_device_ms", "rb_cpu_wait_ms", "rb_computed_ms",
    "ms_round_device", "ms_round_wait", "ms_round_computed", "ms_round_wall", "ms_round_host_gap",
    "spec_rounds", "drafted_tokens", "accepted_tokens", "rounds_by_draft_length",
    "expert_routed", "expert_hits", "expert_hit_pct", "cpu_served",
    "host_pct_mean", "host_pct_max", "nsys_report",
]


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"{now_utc()} {msg}", flush=True)


def sh(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def get(path: str, timeout: int = 10) -> str:
    with urllib.request.urlopen(API + path, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def post(path: str, body: dict, timeout: int) -> dict:
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def healthy() -> bool:
    try:
        return json.loads(get("/health", timeout=4)).get("status") == "ok"
    except Exception:
        return False


def metrics() -> dict:
    txt = get("/metrics", timeout=15)
    out = {}
    for name in ("infernix_decode_rounds_total", "infernix_spec_decode_rounds_total",
                 "infernix_expert_cache_routed_total", "infernix_expert_cache_hits_total",
                 "infernix_expert_cache_cpu_served_total", "infernix_requests_running"):
        m = re.search(rf"^{name} (\S+)$", txt, re.M)
        out[name] = float(m.group(1)) if m else 0.0
    return out


def wait_idle(max_wait: int) -> float:
    t0 = time.time()
    zeros = 0
    while time.time() - t0 < max_wait:
        if metrics()["infernix_requests_running"] == 0:
            zeros += 1
            if zeros >= 2:
                return time.time() - t0
        else:
            zeros = 0
        time.sleep(3)
    return time.time() - t0


def host_pct(since_unix: float) -> tuple[float | None, float | None]:
    out = sh(["sh", "-c", f"docker logs --since {int(since_unix)} {CONTAINER} 2>&1 | grep throughput | grep decode"],
             timeout=120).stdout
    vals = [float(v) for v in re.findall(r"host ([\d.]+)%", out)]
    return (statistics.fmean(vals) if vals else None, max(vals) if vals else None)


# ----------------------------------------------------------------- the engine's own records
REPLAY_RE = re.compile(
    r"replay bench: (\d+) rounds, ([\d.]+) ms device time, ([\d.]+) ms CPU waits, ([\d.]+) ms less waits"
    r" \(([\d.]+) ms a round\); residency (frozen|not frozen)")


def replay_bench(since_unix: float) -> dict | None:
    """The cumulative round clock the engine logs when a lane is released (program_impl.h release())."""
    out = sh(["sh", "-c", f"docker logs --since {int(since_unix)} {CONTAINER} 2>&1 | grep -F 'replay bench:'"],
             timeout=120).stdout
    line = next((l for l in reversed(out.splitlines()) if "replay bench:" in l), "")
    m = REPLAY_RE.search(line)
    if not m:
        return None
    return {"rounds": int(m.group(1)), "device_ms": float(m.group(2)), "cpu_wait_ms": float(m.group(3)),
            "computed_ms": float(m.group(4)), "ms_a_round": float(m.group(5)), "residency": m.group(6)}


def request_log_tail(path: pathlib.Path, offset: int) -> list[dict]:
    """The request_done records appended since `offset` (numbers only, never printed)."""
    if not path.exists():
        return []
    size = path.stat().st_size
    if size <= offset:
        return []
    out = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        fh.seek(offset)
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("event") == "request_done":
                out.append(rec)
    return out


def num(d: dict, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur if isinstance(cur, (int, float)) else default


def from_request_log(rec: dict) -> dict:
    spec = rec.get("speculative") if isinstance(rec.get("speculative"), dict) else {}
    by_len = spec.get("rounds_by_draft_length")
    return {
        "rounds": num(rec, "engine_timing", "decode", "rounds"),
        "decode_s": num(rec, "timings_seconds", "decode"),
        "host_exposed_s": num(rec, "engine_timing", "decode", "host_exposed_seconds"),
        "device_wait_exposed_s": num(rec, "engine_timing", "decode", "device_wait_exposed_seconds"),
        "computed_prefill_tokens": num(rec, "result", "computed_prefill_tokens"),
        "prompt_tokens": num(rec, "result", "prompt_tokens"),
        "output_tokens": num(rec, "result", "completion_tokens"),
        "spec_rounds": num(rec, "speculative", "rounds"),
        "drafted_tokens": num(rec, "speculative", "drafted_tokens"),
        "accepted_tokens": num(rec, "speculative", "accepted_tokens"),
        "rounds_by_draft_length": json.dumps(by_len if isinstance(by_len, list) else []),
    }


# ----------------------------------------------------------------- requests
def payload_for(cls: str) -> dict:
    manifest = json.loads((PROMPTS / "manifest.json").read_text(encoding="utf-8"))
    spec = manifest["classes"][cls]
    path = PROMPTS / spec["file"]
    if spec["kind"] == "messages":
        convo = json.loads(path.read_text(encoding="utf-8"))
        return {"messages": convo["messages"], "tools": convo["tools"]}
    return {"messages": [{"role": "user", "content": path.read_text(encoding="utf-8")}]}


def send(payload: dict, max_tokens: int, timeout: int) -> dict:
    body = dict(payload)
    body.update({"model": MODEL, "max_tokens": max_tokens, "temperature": 0, "seed": SEED, "stream": False})
    return post("/v1/chat/completions", body, timeout=timeout)


# ----------------------------------------------------------------- nsys (phase B)
def nsys(cmd: list[str], timeout: int = 900) -> str:
    p = sh(["docker", "exec", CONTAINER, "nsys"] + cmd, timeout=timeout)
    text = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        raise RuntimeError(f"nsys {' '.join(cmd[:2])} -> exit {p.returncode}: {text.strip()[-400:]}")
    return text


# ----------------------------------------------------------------- one request
def one_request(phase: str, cls: str, kind: str, payload: dict, args, log_path: pathlib.Path,
                prev_clock: dict | None) -> tuple[dict, dict | None]:
    """Send one request and return (its row, the round clock cumulative after it)."""
    row = {"phase": phase, "class": cls, "kind": kind, "ts_utc": now_utc(), "status": "ok",
           "nsys_report": "", "rounds_by_draft_length": ""}
    offset = log_path.stat().st_size if log_path.exists() else 0
    wait = wait_idle(args.max_wait_idle)
    before = metrics()
    clock_before = prev_clock

    if phase == "B" and kind == "measured":
        tag = f"{args.date}-anatomy-{phase}-{cls}"
        nsys(["start", "--session=anatomy", "-o", f"{STATE_IN_CONTAINER}/anatomy/{tag}",
              "--sample=none", "--cpuctxsw=none", "--force-overwrite=true"])
        log(f"  nsys start -> {STATE_HOST / 'anatomy' / (tag + '.nsys-rep')}")

    t0 = time.time()
    try:
        resp = send(payload, args.max_tokens, args.request_timeout)
    except Exception as exc:                                  # noqa: BLE001
        row["status"] = f"error: {type(exc).__name__}: {exc}"[:200]
        if phase == "B" and kind == "measured":
            nsys(["stop", "--session=anatomy"])
        return row, clock_before
    wall = time.time() - t0

    if phase == "B" and kind == "measured":
        out = nsys(["stop", "--session=anatomy"])
        row["nsys_report"] = str(STATE_HOST / "anatomy" / f"{tag}.nsys-rep")
        rep = pathlib.Path(row["nsys_report"])
        log("  nsys stop: " + (next((l for l in out.splitlines() if "".join(l.split()).lower()
                                    .endswith(".nsys-rep")), "written")[:160])
            + (f" ({rep.stat().st_size / 1e6:.1f} MB)" if rep.exists() else " (report not found)"))

    after = metrics()
    tim = resp.get("timings", {})
    usage = resp.get("usage", {})
    h_mean, h_max = host_pct(t0 - 6)
    clock_after = replay_bench(t0 - 6) if phase == "A" else None

    row.update({
        "wall_s": round(wall, 2),
        "decode_tok_s": tim.get("predicted_per_second"),
        "prefill_tok_s": tim.get("prompt_per_second"),
        "ttft_ms": tim.get("prompt_ms"),
        "decode_ms": tim.get("predicted_ms"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "cached_tokens": tim.get("cache_n"),
        "expert_routed": tim.get("expert_routed_n"),
        "expert_hits": tim.get("expert_hit_n"),
        "expert_hit_pct": (100.0 * tim["expert_hit_n"] / tim["expert_routed_n"])
                          if tim.get("expert_routed_n") else None,
        "cpu_served": max(0.0, after["infernix_expert_cache_cpu_served_total"]
                          - before["infernix_expert_cache_cpu_served_total"]),
        "host_pct_mean": h_mean, "host_pct_max": h_max,
    })
    recs = request_log_tail(log_path, offset)
    if recs:
        row.update(from_request_log(recs[-1]))

    # The round clock is cumulative since startup: the request's own rounds are the delta.
    if clock_after and clock_before:
        d_rounds = clock_after["rounds"] - clock_before["rounds"]
        d_dev = clock_after["device_ms"] - clock_before["device_ms"]
        d_wait = clock_after["cpu_wait_ms"] - clock_before["cpu_wait_ms"]
        row.update({"rb_rounds": d_rounds, "rb_device_ms": round(d_dev, 1),
                    "rb_cpu_wait_ms": round(d_wait, 1), "rb_computed_ms": round(d_dev - d_wait, 1),
                    "residency": clock_after["residency"]})
        if d_rounds:
            ms_device = d_dev / d_rounds
            ms_wall = (row.get("decode_s") or 0.0) * 1000.0 / (row.get("rounds") or d_rounds)
            row.update({"ms_round_device": round(ms_device, 3),
                        "ms_round_wait": round(d_wait / d_rounds, 3),
                        "ms_round_computed": round((d_dev - d_wait) / d_rounds, 3),
                        "ms_round_wall": round(ms_wall, 3),
                        "ms_round_host_gap": round(ms_wall - ms_device, 3)})
    log(f"  {cls}/{kind}: {row.get('decode_tok_s')} tok/s decode, {row.get('rounds')} rounds, "
        f"device {row.get('ms_round_device')} ms/round, waits {row.get('ms_round_wait')}, "
        f"host gap {row.get('ms_round_host_gap')} (wall {round(wall, 1)} s, "
        f"idle wait {round(wait, 1)} s)")
    return row, (clock_after or clock_before)


# ----------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phase", required=True, choices=["A", "A2", "B"])
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--classes", default="agentic,short")
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--request-timeout", type=int, default=1800)
    ap.add_argument("--max-wait-idle", type=int, default=600)
    ap.add_argument("--request-log", default="", help="the engine's --request-log-jsonl (host path)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    classes = [c for c in args.classes.split(",") if c]
    log_name = {"A": "requests-a", "A2": "requests-a2", "B": "requests-b"}[args.phase]
    log_path = pathlib.Path(args.request_log) if args.request_log \
        else STATE_HOST / "anatomy" / f"{log_name}-{args.date}.jsonl"

    if args.dry_run:
        print(f"DRY_RUN phase {args.phase}: classes {classes}, max_tokens {args.max_tokens}, "
              f"temperature 0, seed {SEED}, one request at a time")
        for cls in classes:
            print(f"  {cls}: warm request (unmeasured) -> measured request")
            if args.phase == "B":
                print(f"    nsys start --session=anatomy -o {STATE_IN_CONTAINER}/anatomy/"
                      f"{args.date}-anatomy-B-{cls}   (around the measured request)")
                print(f"    nsys stop --session=anatomy")
        print(f"  request log read: {log_path}")
        print(f"  rows written to:  {HERE / f'anatomy-{args.date}-{args.phase}.csv'}")
        return 0

    for cls in classes:
        if not (PROMPTS / json.loads((PROMPTS / 'manifest.json').read_text())["classes"][cls]["file"]).exists():
            log(f"FATAL: prompt for class '{cls}' missing in {PROMPTS}")
            return 2
    if not healthy():
        log("FATAL: /health is not ok")
        return 2

    csv_path = HERE / f"anatomy-{args.date}-{args.phase}.csv"
    rows = []
    # The round clock counts from the engine's startup, and the engine has just been restarted for
    # this phase: the baseline is zero. The first `replay bench:` line (after the first request)
    # is also the proof that INFERNIX_TMP_REPLAY_BENCH reached the engine.
    clock = {"rounds": 0, "device_ms": 0.0, "cpu_wait_ms": 0.0, "residency": "?"} if args.phase == "A" else None

    for cls in classes:
        payload = payload_for(cls)
        log(f"phase {args.phase}: class {cls}")
        row_warm, clock = one_request(args.phase, cls, "warm", payload, args, log_path, clock)
        rows.append(row_warm)
        row_meas, clock = one_request(args.phase, cls, "measured", payload, args, log_path, clock)
        rows.append(row_meas)
        with csv_path.open("w", newline="") as fh:      # append-safe: rewritten after every class
            w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    ok = [r for r in rows if r["status"] == "ok"]
    log(f"phase {args.phase}: {len(ok)}/{len(rows)} requests ok -> {csv_path}")
    return 0 if len(ok) == len(rows) else 3


if __name__ == "__main__":
    sys.exit(main())
