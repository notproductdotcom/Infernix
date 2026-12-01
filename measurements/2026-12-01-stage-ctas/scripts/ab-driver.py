#!/usr/bin/env python3
"""x3d A/B driver: restarts the engine once per arm-run and measures a fixed request set.

Run it detached, it needs hours:

    cd /l33tcore/l33t-Engines/Infernix/tuning/x3d
    setsid nohup ./ab-driver.py --cycles 6 \
        --arm baseline \
        --arm 'ccd8::INFERNIX_TMP_CPU_PLACEMENT=ccd,8' \
        --arm 'ccd12::INFERNIX_TMP_CPU_PLACEMENT=ccd,12' \
        --arm 'vcache8::INFERNIX_TMP_CPU_PLACEMENT=vcache,8' \
        --arm 'default10::INFERNIX_TMP_CPU_PLACEMENT=default,10' \
        > x3d-ab.log 2>&1 &

    # warming, on the best placement (the driver restarts the engine on every arm):
    --arm 'warm4a3::INFERNIX_TMP_CPU_PLACEMENT=vcache,8;INFERNIX_TMP_CPU_WARM=4,3'

An arm is a name plus the switch values it sets: `name::KEY=VALUE[;KEY=VALUE]`. A bare name is the
baseline (both switches empty). One cycle = every arm once, in a random order; the campaign repeats
cycles and appends each finished run to results-<date>.csv.

Safety: the startup log is checked before any request of an arm (the placement line, the warming line
when warming is on, and the `temporary switches | ...` line, which must show the arm's
`INFERNIX_TMP_STAGE_CTAS=<n>` and must not show it on the baseline); a start that does not come back
healthy ends the campaign, restores the production configuration and writes x3d-ab.errors.log. Every
exit path ends with start-normal.sh.

Warm-up: the routing predictor that `INFERNIX_TMP_CPU_WARM` uses starts empty at every restart and
needs a few thousand decoded tokens before it predicts anything. `--warmup-tokens N` sends discarded
requests after each restart until N tokens have been decoded, the same N on every arm including the
baseline (default 0 = the single short warm-up request).

    --dry-run          synthetic numbers, no engine contact: tests the plumbing and the analysis path
    --print-estimate   print the plan and the estimated duration, then exit (no engine contact)

Smoke run (one short request per arm, to test the whole path in minutes):

    --requests 1 --max-tokens 64 --no-warmup --date smoke   -> 3 rows in results-smoke.csv

`--requests N` measures only the first N requests of the fixed set, `--max-tokens N` caps them,
`--no-warmup` sends nothing after a restart (so one row per arm-run), `--date smoke` names the CSV.

The engine is the one this machine chats with: a run restarts it, so only start this when the machine
is free.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import pathlib
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent            # the engine folder (compose.yaml)
PROMPTS = HERE / "prompts"
API = os.environ.get("INFERNIX_API", "http://127.0.0.1:8080")
CONTAINER = "infernix"
REQUEST_LOG_IN_CONTAINER = "/state/x3d-ab.jsonl"
CSV_FIELDS = [
    "cycle", "arm", "class", "temperature", "seed", "warmup", "status",
    "decode_tok_s", "prefill_tok_s", "ttft_ms", "decode_ms", "total_s",
    "prompt_tokens", "output_tokens", "cached_tokens",
    "drafts_offered", "drafts_accepted", "acceptance_pct",
    "expert_routed", "expert_hits", "expert_hit_pct",
    "cpu_served", "routed_delta", "hits_delta", "cpu_served_per_1k_routed",
    "host_pct_mean", "host_pct_max", "lane_wait_s", "wall_s", "ts_utc", "engine_commit",
]
SWITCH_KEYS = ("INFERNIX_TMP_CPU_PLACEMENT", "INFERNIX_TMP_CPU_WARM", "INFERNIX_TMP_STAGE_CTAS")

# Warm-up text. The short one is the original single request; the long one is used to reach a
# --warmup-tokens budget, and is the same on every arm.
WARMUP_SHORT = "Scrivi una riga sola: pronto."
WARMUP_LONG = (
    "Scrivi un testo tecnico continuo in italiano, senza titoli e senza elenchi puntati, il piu' lungo "
    "che riesci a scrivere in un fiato: spiega che cosa succede dentro un round di decode di un motore "
    "di inferenza che tiene gli esperti fuori dalla VRAM, dalla proposta del drafter all'impegno dei "
    "token accettati. Descrivi il lavoro della CPU, quello della GPU, il traffico verso la RAM di "
    "sistema e come le tre cose si sovrappongono. Poi spiega che cosa cambia quando i worker della CPU "
    "stanno su due CCD con cache L3 di dimensioni diverse, dove stanno i dati dei miss e chi li legge. "
    "Chiudi con il modo in cui misureresti tutto questo su una macchina con 62 GB di RAM e una RTX 5090."
)

# Duration model for --print-estimate. The restart is measured (22.6 s to `engine ready` on this
# machine, plus the container recreate and the health poll); the rates are the session-1 baseline
# (175 tok/s in decode, 7-12k tok/s in prefill), taken conservatively.
EST_RESTART_S = 150.0
EST_PREFILL_TOK_S = 9000.0
EST_DECODE_TOK_S = 150.0
EST_REQ_OVERHEAD_S = 3.0


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"{now_utc()} {msg}", flush=True)


def sh(cmd: list[str], timeout: int = 300, check: bool = False, **kw) -> subprocess.CompletedProcess:
    if "stdout" in kw or "stderr" in kw:
        kw.setdefault("stdout", subprocess.PIPE)
        kw.setdefault("stderr", subprocess.PIPE)
        p = subprocess.run(cmd, text=True, timeout=timeout, **kw)
    else:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and p.returncode != 0:
        tail = (p.stderr or p.stdout or "")[-400:]
        raise RuntimeError(f"{' '.join(cmd)} -> exit {p.returncode}: {tail}")
    return p


# --------------------------------------------------------------------------- arms
def parse_arm(spec: str) -> dict:
    """`name` -> baseline; `name::KEY=V[;KEY=V]` -> switched arm."""
    name, _, env = spec.partition("::")
    switches = {}
    for pair in [p for p in env.split(";") if p.strip()]:
        key, _, value = pair.partition("=")
        key = key.strip()
        if key not in SWITCH_KEYS:
            raise SystemExit(f"arm '{spec}': {key} is not one of {SWITCH_KEYS}")
        switches[key] = value.strip()
    for key in SWITCH_KEYS:
        switches.setdefault(key, "")
    return {"name": name.strip(), "switches": switches}


def expect_from_switches(switches: dict) -> dict:
    """What the startup log must say for this arm."""
    expect = {"placement": switches["INFERNIX_TMP_CPU_PLACEMENT"], "warm": switches["INFERNIX_TMP_CPU_WARM"],
              "stage_ctas": switches["INFERNIX_TMP_STAGE_CTAS"]}
    if expect["stage_ctas"]:
        if not expect["stage_ctas"].isdigit() or not 1 <= int(expect["stage_ctas"]) <= 170:
            raise SystemExit(f"INFERNIX_TMP_STAGE_CTAS={expect['stage_ctas']}: expected an integer 1-170 "
                             "(the engine refuses to start on anything else)")
    if expect["placement"]:
        head, _, count = expect["placement"].partition(",")
        expect["mode"] = {"ccd": "alternating over the L3 domains",
                          "vcache": "the largest L3's cores first",
                          "physical": "fastest cores first",
                          "default": "unpinned"}.get(head, head)
        expect["workers"] = int(count) if count.isdigit() else None
    if expect["warm"]:
        per_layer, _, ahead = expect["warm"].partition(",")
        expect["warm_per_layer"] = int(per_layer)
        expect["warm_ahead"] = int(ahead) if ahead.isdigit() else 3
    return expect


def check_startup(expect: dict, logs: str) -> str | None:
    """Return None when the startup log confirms the arm, else the reason it does not.

    `logs` is the fake startup log in --dry-run, so the check itself is exercised without the engine.
    """
    placement_line = next((l for l in logs.splitlines() if "CPU expert team placement:" in l
                           or "CPU expert team:" in l), "")
    warm_line = next((l for l in logs.splitlines() if "CPU warming:" in l), "")
    # INFO level prints only the SET switches (`product/logging/startup_log.cpp`): a switched arm has
    # its key in this line, the baseline has no `temporary switches` line at all.
    switches_line = next((l for l in logs.splitlines() if "temporary switches |" in l), "")
    want_ctas = expect["stage_ctas"]
    if want_ctas:
        got = re.search(r"INFERNIX_TMP_STAGE_CTAS=(\S+)", switches_line)
        if not switches_line:
            return (f"INFERNIX_TMP_STAGE_CTAS={want_ctas} set, but the startup log has no "
                    f"'temporary switches' line")
        if not got:
            return f"INFERNIX_TMP_STAGE_CTAS={want_ctas} set, not in the switches line: {switches_line.strip()[:200]}"
        if got.group(1) != str(int(want_ctas)):
            return (f"expected INFERNIX_TMP_STAGE_CTAS={int(want_ctas)}, the line says "
                    f"{got.group(1)}: {switches_line.strip()[:200]}")
    elif re.search(r"INFERNIX_TMP_STAGE_CTAS=\S+", switches_line):
        return ("this arm leaves the stage CTAs at the default 16, but the log says: "
                f"{switches_line.strip()[:160]}")
    want = expect["placement"]
    if want:
        if not placement_line:
            return f"switch {want} set, but the startup log has no 'CPU expert team placement' line"
        if expect["workers"] and f"{expect['workers']} workers" not in placement_line:
            return f"expected {expect['workers']} workers, line says: {placement_line.strip()[:200]}"
        if expect["mode"] not in placement_line:
            return f"expected '{expect['mode']}', line says: {placement_line.strip()[:200]}"
        if want.split(",")[0] in ("ccd", "vcache"):
            n = expect["workers"] or 0
            missing = [f"w{i}:" for i in range(n) if f" w{i}:" not in placement_line]
            if missing:
                return f"placement {want}: pinned cores {missing[:4]} missing from the line"
    elif placement_line or warm_line:
        return f"baseline arm, but the startup log is switched on: {placement_line.strip()[:160]}"
    if expect["warm"]:
        if not warm_line:
            return f"INFERNIX_TMP_CPU_WARM={expect['warm']} set, but no 'CPU warming' line in the log"
        if f"{expect['warm_per_layer']} predicted experts" not in warm_line:
            return f"expected per_layer={expect['warm_per_layer']}, line says: {warm_line.strip()[:200]}"
        if f"up to {expect['warm_ahead']} layers ahead" not in warm_line:
            return f"expected ahead={expect['warm_ahead']}, line says: {warm_line.strip()[:200]}"
    elif warm_line:
        return f"no warming asked, but the log says: {warm_line.strip()[:160]}"
    return None


# --------------------------------------------------------------------------- engine
def start_engine(arm: dict, extra_args: list[str], timeout: int) -> None:
    env_args = []
    for key in SWITCH_KEYS:
        env_args += ["--env", f"{key}={arm['switches'][key]}"]
    cmd = [str(HERE / "start-engine.sh")] + env_args + ["--"] + extra_args
    p = sh(cmd, timeout=timeout + 120)
    if p.returncode != 0:
        raise RuntimeError(f"start failed for arm '{arm['name']}' (see x3d-start.log)")


def engine_logs() -> str:
    """Everything the container logged since it was created (a restart makes a new container)."""
    return sh(["docker", "logs", CONTAINER], timeout=300, stdout=subprocess.PIPE,
              stderr=subprocess.STDOUT).stdout


def metrics() -> dict:
    txt = get("/metrics", timeout=10)
    out = {}
    for name, key in (("infernix_expert_cache_cpu_served_total", "cpu_served"),
                      ("infernix_expert_cache_routed_total", "routed"),
                      ("infernix_expert_cache_hits_total", "hits"),
                      ("infernix_requests_running", "running")):
        m = re.search(rf"^{name} (\S+)$", txt, re.M)
        out[key] = float(m.group(1)) if m else 0.0
    return out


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


def host_pct(since_unix: float) -> tuple[float | None, float | None]:
    """Mean and max of the `host NN%` the throughput lines report over the request's window."""
    out = sh(["sh", "-c", f"docker logs --since {int(since_unix)} {CONTAINER} 2>&1 | grep throughput | grep decode"],
             timeout=120).stdout
    vals = [float(v) for v in re.findall(r"host ([\d.]+)%", out)]
    return (statistics.fmean(vals) if vals else None, max(vals) if vals else None)


def wait_idle(max_wait: int) -> float:
    """Wait for the lanes to be empty (an idle machine is part of the measurement)."""
    t0 = time.time()
    zeros = 0
    while time.time() - t0 < max_wait:
        if metrics()["running"] == 0:
            zeros += 1
            if zeros >= 2:
                return time.time() - t0
        else:
            zeros = 0
        time.sleep(3)
    return time.time() - t0


# --------------------------------------------------------------------------- requests
def load_requests(manifest: dict, temps: list[float]) -> list[dict]:
    out = []
    for cls in manifest["order"]:
        spec = manifest["classes"][cls]
        path = PROMPTS / spec["file"]
        if spec["kind"] == "messages":
            convo = json.loads(path.read_text(encoding="utf-8"))
            payload = {"messages": convo["messages"], "tools": convo["tools"]}
        else:
            payload = {"messages": [{"role": "user", "content": path.read_text(encoding="utf-8")}]}
        for temp in temps:
            out.append({"class": cls, "temperature": temp, "seed": manifest["seed"],
                        "max_tokens": manifest["max_tokens"], "payload": payload})
    return out


def send(req: dict, model: str, args) -> dict:
    body = dict(req["payload"])
    body.update({"model": model, "max_tokens": req["max_tokens"], "temperature": req["temperature"],
                 "seed": req["seed"], "stream": False})
    wait = wait_idle(args.max_wait_idle)
    before = metrics()
    t0 = time.time()
    t0_iso = t0
    resp = post("/v1/chat/completions", body, timeout=args.request_timeout)
    wall = time.time() - t0
    after = metrics()
    h_mean, h_max = host_pct(t0_iso - 6)
    tim = resp.get("timings", {})
    usage = resp.get("usage", {})
    routed = tim.get("expert_routed_n")
    hits = tim.get("expert_hit_n")
    offered = tim.get("draft_n")
    accepted = tim.get("draft_n_accepted")
    d_routed = max(0.0, after["routed"] - before["routed"])
    d_hits = max(0.0, after["hits"] - before["hits"])
    d_cpu = max(0.0, after["cpu_served"] - before["cpu_served"])
    return {
        "status": "ok",
        "decode_tok_s": tim.get("predicted_per_second"),
        "prefill_tok_s": tim.get("prompt_per_second"),
        "ttft_ms": tim.get("prompt_ms"),
        "decode_ms": tim.get("predicted_ms"),
        "total_s": wall,
        "prompt_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "cached_tokens": tim.get("cache_n"),
        "drafts_offered": offered,
        "drafts_accepted": accepted,
        "acceptance_pct": (100.0 * accepted / offered) if offered else None,
        "expert_routed": routed,
        "expert_hits": hits,
        "expert_hit_pct": (100.0 * hits / routed) if routed else None,
        "cpu_served": d_cpu,
        "routed_delta": d_routed,
        "hits_delta": d_hits,
        "cpu_served_per_1k_routed": (1000.0 * d_cpu / d_routed) if d_routed else None,
        "host_pct_mean": h_mean,
        "host_pct_max": h_max,
        "lane_wait_s": round(wait, 1),
        "wall_s": round(wall, 1),
    }


ARM_EFFECT = {"baseline": 0.0, "ccd8": 0.02, "ccd12": 0.03, "vcache8": 0.05,
              "default10": 0.01, "warm4a3": 0.07, "warm4a2": 0.06, "warm4a4": 0.05,
              "vcache8warm": 0.07, "ccd8warm": 0.06,
              "stage32": 0.04, "stage48": 0.06, "stage64": 0.03}


def fake_startup_log(arm: dict) -> str:
    """The lines a real start prints for this arm, as check_startup reads them."""
    placement = arm["switches"]["INFERNIX_TMP_CPU_PLACEMENT"]
    warm = arm["switches"]["INFERNIX_TMP_CPU_WARM"]
    head, _, count = placement.partition(",")
    n = int(count) if count.isdigit() else 8
    lines = []
    if head in ("ccd", "vcache"):
        mode = ("one worker pinned per physical core, the largest L3's cores first" if head == "vcache"
                else "one worker pinned per physical core, alternating over the L3 domains, the largest first")
        pins = " ".join(f"w{i}:{i}" for i in range(n))
        lines.append(f"INFO  CPU expert team placement: {n} workers, {mode}; {pins}; engine thread on CPUs 15")
    elif head == "default":
        lines.append(f"INFO  CPU expert team: {n} workers (INFERNIX_TMP_CPU_PLACEMENT), unpinned")
    elif head == "physical":
        lines.append(f"INFO  CPU expert team placement: {n} workers, one worker pinned per physical core, "
                     f"fastest cores first; " + " ".join(f"w{i}:{i}" for i in range(n)))
    if warm:
        per_layer, _, ahead = warm.partition(",")
        lines.append(f"INFO  CPU warming: {per_layer} predicted experts per layer and lane, prefetched up to "
                     f"{ahead or 3} layers ahead of the round's misses (INFERNIX_TMP_CPU_WARM; same bits)")
    set_pairs = [f"{k}={v}" for k, v in arm["switches"].items() if v]
    if set_pairs:
        lines.append("INFO  temporary switches | " + " | ".join(set_pairs))
    return "\n".join(lines)


def send_fake(req: dict, model: str, args, arm: dict, rng: random.Random) -> dict:
    """Synthetic numbers with a known arm effect + noise + cycle drift, to test the analysis path."""
    base = {"short": 205.0, "code": 190.0, "prose_it": 198.0, "agentic": 168.0}.get(req["class"], 210.0)
    effect = ARM_EFFECT.get(arm["name"], 0.015)
    drift = 0.02 * math.sin(rng.randrange(0, 628) / 100.0)
    noise = rng.gauss(0.0, 0.03)
    decode = base * (1 + effect + drift + noise)
    routed = {"short": 0.9e6, "code": 1.1e6, "prose_it": 1.0e6, "agentic": 6.0e6}.get(req["class"], 0.2e6)
    routed *= (1.06 if req["temperature"] > 0 else 1.0)
    cpu = routed * 0.19 * (1 - effect * 2)
    return {
        "status": "ok",
        "decode_tok_s": decode,
        "prefill_tok_s": 12000.0 / (1 + effect),
        "ttft_ms": 90.0 if req["class"] != "agentic" else 31000.0 / (1 + effect),
        "decode_ms": 1000.0 * 1024 / decode,
        "total_s": 1024 / decode + 2,
        "prompt_tokens": {"short": 3800, "code": 7200, "prose_it": 3300, "agentic": 121000}.get(req["class"], 40),
        "output_tokens": 1024,
        "cached_tokens": 0 if req["class"] != "agentic" else 118000,
        "drafts_offered": 2600, "drafts_accepted": int(1900 * (1 + effect)),
        "acceptance_pct": 73.0 * (1 + effect),
        "expert_routed": routed, "expert_hits": routed * 0.805,
        "expert_hit_pct": 80.5 + 100 * effect,
        "cpu_served": cpu, "routed_delta": routed, "hits_delta": routed * 0.8,
        "cpu_served_per_1k_routed": 1000 * cpu / routed,
        "host_pct_mean": 24.0 * (1 - effect), "host_pct_max": 41.0 * (1 - effect),
        "lane_wait_s": 0.0, "wall_s": 1024 / decode + 2,
    }


# --------------------------------------------------------------------------- run
class Campaign:
    def __init__(self, args):
        self.args = args
        self.rng = random.Random(args.seed)
        self.model = "swift-1.5-flash-next-dense8"
        self.manifest = json.loads((PROMPTS / "manifest.json").read_text(encoding="utf-8"))
        self.requests = load_requests(self.manifest, self.args.temp or [0.0, 0.8])
        if self.args.max_tokens:                 # smoke run: shorter requests
            for r in self.requests:
                r["max_tokens"] = min(r["max_tokens"], self.args.max_tokens)
        if self.args.requests:                   # smoke run: only the first N
            self.requests = self.requests[: self.args.requests]
        self.csv_path = HERE / f"results-{args.date}.csv"
        self.errors = HERE / "x3d-ab.errors.log"
        self.engine_commit = self.read_commit()
        self.last_row: dict = {}

    def read_commit(self) -> str:
        for path in ("/work/l33thub/Models/Cache/build-info.txt",):
            p = pathlib.Path(path)
            if p.exists():
                return p.read_text(encoding="utf-8", errors="replace").strip().replace("\n", " ")[:160]
        return ""

    def append(self, row: dict) -> None:
        new = not self.csv_path.exists()
        with self.csv_path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)

    def fail(self, why: str) -> None:
        with self.errors.open("a", encoding="utf-8") as fh:
            fh.write(f"{now_utc()} {why}\n")
        log(f"FATAL {why}")

    def run_request(self, cycle: int, arm: dict, req: dict, warmup: bool) -> bool:
        """One request; False means the engine is gone."""
        base = {"cycle": cycle, "arm": arm["name"], "class": req["class"],
                "temperature": req["temperature"], "seed": req["seed"],
                "warmup": int(warmup), "ts_utc": now_utc(), "engine_commit": self.engine_commit}
        try:
            if self.args.dry_run:
                row = send_fake(req, self.model, self.args, arm, self.rng)
            else:
                row = send(req, self.model, self.args)
        except urllib.error.HTTPError as e:
            self.fail(f"cycle {cycle} arm {arm['name']} {req['class']} T{req['temperature']}: HTTP {e.code}")
            self.append({**base, "status": f"http-{e.code}"})
            return True
        except Exception as e:                                     # timeout, engine down, ...
            self.fail(f"cycle {cycle} arm {arm['name']} {req['class']} T{req['temperature']}: {e}")
            self.append({**base, "status": "error"})
            return healthy() if not self.args.dry_run else True
        self.last_row = row
        self.append({**base, **row})
        fmt = lambda v: "-" if v is None else f"{v:.1f}"          # noqa: E731
        log(f"  c{cycle} {arm['name']:<10} {req['class']:<8} T{req['temperature']:<3} "
            f"decode {fmt(row['decode_tok_s'])} tok/s  prefill {fmt(row['prefill_tok_s'])}  "
            f"acc {fmt(row['acceptance_pct'])}%  cpu_served {fmt(row['cpu_served'])}  "
            f"host {fmt(row['host_pct_mean'])}")
        return True

    def run_warmup(self, cycle: int, arm: dict) -> bool:
        """Discarded requests after a restart, before the measured ones.

        Default: the single short request. With --warmup-tokens N, requests of up to 1024 tokens each
        until N tokens have been decoded, so the routing predictor is learned the same way on every
        arm (the baseline included) before anything is measured.
        """
        if self.args.no_warmup:
            return True
        budget = self.args.warmup_tokens
        if budget <= 0:
            req = {"class": "warmup", "temperature": 0.0, "seed": self.args.seed, "max_tokens": 64,
                   "payload": {"messages": [{"role": "user", "content": WARMUP_SHORT}]}}
            return self.run_request(cycle, arm, req, warmup=True)
        done = 0
        for i in range(self.args.max_warmup_requests):
            req = {"class": "warmup", "temperature": 0.8, "seed": self.args.seed + i,
                   "max_tokens": max(64, min(1024, budget - done)),
                   "payload": {"messages": [{"role": "user", "content": WARMUP_LONG}]}}
            if not self.run_request(cycle, arm, req, warmup=True):
                return False
            done += int(self.last_row.get("output_tokens") or 0)
            if done >= budget:
                log(f"  warm-up: {done} tokens decoded in {i + 1} requests")
                return True
        self.fail(f"cycle {cycle} arm {arm['name']}: warm-up reached only {done}/{budget} tokens "
                  f"in {self.args.max_warmup_requests} requests")
        return False

    def run_arm(self, cycle: int, arm: dict) -> bool:
        log(f"cycle {cycle}: arm '{arm['name']}' "
            f"{ {k: v for k, v in arm['switches'].items() if v} or 'switches off' }")
        extra = ["--request-log-jsonl", REQUEST_LOG_IN_CONTAINER]
        if self.args.dry_run:
            time.sleep(0.05)
            logs = fake_startup_log(arm)
            bad = check_startup(expect_from_switches(arm["switches"]), logs)
            if bad:
                self.fail(f"dry run: the fake startup log does not confirm '{arm['name']}': {bad}")
                return False
        else:
            start_engine(arm, extra, self.args.health_timeout)
            logs = engine_logs()
            bad = check_startup(expect_from_switches(arm["switches"]), logs)
            if bad:
                self.fail(f"arm '{arm['name']}' did not start as asked: {bad}")
                return False
            # the confirmed startup lines go in the campaign log: the record of what the arm ran with
            proof = [l.strip() for l in logs.splitlines()
                     if "CPU expert team" in l or "CPU warming:" in l or "temporary switches |" in l]
            for line in proof:
                log(f"  startup: {line[:220]}")
            if not proof:
                log("  startup: no switch line (all switches off)")
        if not self.run_warmup(cycle, arm):
            return False
        for req in self.requests:
            if not self.run_request(cycle, arm, req, warmup=False):
                return False
        return True

    def restore(self) -> None:
        log("restoring the production configuration (start-normal.sh)")
        if self.args.dry_run:
            return
        p = sh([str(HERE / "start-normal.sh")], timeout=self.args.health_timeout + 300)
        if p.returncode != 0:
            self.fail("start-normal.sh failed: the engine is NOT on the production configuration - "
                      f"see x3d-start.log (exit {p.returncode})")

    def estimate(self) -> tuple[float, dict]:
        """Rough duration from the driver's own settings, from the rates above."""
        runs = self.args.cycles * len(self.args.arm)
        decode = sum(req["max_tokens"] for req in self.requests) / EST_DECODE_TOK_S
        classes = {req["class"] for req in self.requests}
        prefill = sum(c["est_tokens"] for k, c in self.manifest["classes"].items()
                      if k in classes) / EST_PREFILL_TOK_S
        overhead = EST_REQ_OVERHEAD_S * len(self.requests)
        if self.args.no_warmup:
            warm = 0.0
        elif self.args.warmup_tokens <= 0:
            warm = 64 / EST_DECODE_TOK_S + EST_REQ_OVERHEAD_S
        else:
            n = min(self.args.max_warmup_requests,
                    -(-self.args.warmup_tokens // 1024) or 1)
            warm = self.args.warmup_tokens / EST_DECODE_TOK_S + n * EST_REQ_OVERHEAD_S
        per_run = EST_RESTART_S + decode + prefill + overhead + warm
        return runs * per_run, {"runs": runs, "restart": EST_RESTART_S, "requests": decode + prefill + overhead,
                               "warmup": warm, "per_run": per_run}

    @staticmethod
    def fmt_hms(seconds: float) -> str:
        h, rem = divmod(int(seconds), 3600)
        m, s = divmod(rem, 60)
        return f"{h} h {m:02d} m" if h else f"{m} m {s:02d} s"

    def run(self) -> int:
        arms = [parse_arm(a) for a in self.args.arm]
        names = [a["name"] for a in arms]
        if len(set(names)) != len(names):
            self.fail(f"duplicate arm names: {names}")
            return 2
        if self.args.baseline not in names:
            self.fail(f"--baseline {self.args.baseline} is not among the arms {names}")
            return 2
        if len(arms) < 2:
            self.fail("an A/B needs at least two arms (the baseline plus one switched arm)")
            return 2
        est, parts = self.estimate()
        log(f"campaign: {self.args.cycles} cycles x {len(arms)} arms x "
            f"{len(self.requests)} requests -> {self.csv_path.name}")
        end = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=est)
        log(f"estimated duration {self.fmt_hms(est)} "
            f"(per run: restart ~{int(EST_RESTART_S)} s + requests ~{int(parts['requests'])} s"
            f" + warm-up ~{int(parts['warmup'])} s); expected end ~"
            f"{end.strftime('%Y-%m-%dT%H:%MZ')}")
        ok = True
        try:
            for cycle in range(self.args.start_cycle, self.args.cycles + 1):
                if (HERE / "STOP").exists():
                    log("STOP file present: stopping the campaign between runs")
                    break
                order = arms[:]
                self.rng.shuffle(order)
                log(f"cycle {cycle} order: {', '.join(a['name'] for a in order)}")
                for arm in order:
                    if (HERE / "STOP").exists():
                        break
                    if not self.run_arm(cycle, arm):
                        ok = False
                        raise RuntimeError(f"arm '{arm['name']}' failed in cycle {cycle}")
        except Exception as e:                                        # noqa: BLE001 - always restore
            self.fail(f"campaign stopped: {e}")
            ok = False
        finally:
            self.restore()
        log("campaign finished" + ("" if ok else " with failures"))
        return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", action="append", required=True,
                    help="arm: name or name::KEY=VALUE[;KEY=VALUE] (repeat; the baseline is a bare name)")
    ap.add_argument("--baseline", default="baseline", help="arm name to compare against (default: baseline)")
    ap.add_argument("--cycles", type=int, default=6, help="cycles, each arm once per cycle (default 6)")
    ap.add_argument("--start-cycle", type=int, default=1, help="resume the campaign from this cycle")
    ap.add_argument("--seed", type=int, default=20261130, help="order seed (recorded in the log)")
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="results-<date>.csv tag")
    ap.add_argument("--health-timeout", type=int, default=900,
                    help="seconds to wait for /health after a restart")
    ap.add_argument("--request-timeout", type=int, default=1200, help="seconds per request")
    ap.add_argument("--max-wait-idle", type=int, default=900, help="seconds to wait for the lanes to empty")
    ap.add_argument("--temp", action="append", type=float, default=None,
                    help="measured temperature(s), repeatable (default: 0 and 0.8)")
    ap.add_argument("--warmup-tokens", type=int, default=0,
                    help="decoded tokens of discarded warm-up after each restart (0 = one short request)")
    ap.add_argument("--max-warmup-requests", type=int, default=16,
                    help="cap on the warm-up requests a --warmup-tokens budget may use")
    ap.add_argument("--requests", type=int, default=0, metavar="N",
                    help="measure only the first N requests of the fixed set (0 = all)")
    ap.add_argument("--max-tokens", type=int, default=0, metavar="N",
                    help="cap max_tokens of every measured request (0 = the manifest value)")
    ap.add_argument("--no-warmup", action="store_true",
                    help="send no warm-up request after a restart (one row per arm-run)")
    ap.add_argument("--dry-run", action="store_true", help="synthetic numbers, no engine contact")
    ap.add_argument("--print-estimate", action="store_true",
                    help="print the plan and the estimated duration, then exit")
    args = ap.parse_args()
    if args.print_estimate:
        camp = Campaign(args)
        est, parts = camp.estimate()
        print(f"{args.cycles} cycles x {len(args.arm)} arms = {parts['runs']} runs; "
              f"{len(camp.requests)} measured requests + warm-up per run")
        print(f"per run: restart ~{int(EST_RESTART_S)} s, measured requests ~{int(parts['requests'])} s, "
              f"warm-up ~{int(parts['warmup'])} s")
        print(f"estimated total: {camp.fmt_hms(est)}")
        print(f"minutes: {int(est / 60) + 1}")
        return 0
    if args.dry_run:
        args.date = "dryrun"
    if args.dry_run and args.start_cycle == 1 and (HERE / "results-dryrun.csv").exists():
        (HERE / "results-dryrun.csv").unlink()
    return Campaign(args).run()


if __name__ == "__main__":
    sys.exit(main())
