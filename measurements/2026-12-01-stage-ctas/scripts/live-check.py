#!/usr/bin/env python3
"""Live checks of the driver's non-restarting steps against the running engine. No restart, no writes."""
import argparse, importlib.util, json, pathlib, subprocess, time, urllib.request

HERE = pathlib.Path("/l33tcore/l33t-Engines/Infernix/tuning/x3d")
spec = importlib.util.spec_from_file_location("ab", HERE / "ab-driver.py")
ab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ab)

print("=" * 78, "\n1) engine_logs() - la chiamata sh() che e' fallita (stdout=PIPE, stderr=STDOUT)")
logs = ab.engine_logs()
print(f"   tipo={type(logs).__name__} caratteri={len(logs)} righe={len(logs.splitlines())}")
print(f"   prime 2 righe: {[l[:70] for l in logs.splitlines()[:2]]}")
plc = [l for l in logs.splitlines() if "CPU expert team" in l]
print(f"   righe 'CPU expert team...': {len(plc)} -> {[l[:90] for l in plc] or 'nessuna (produzione, switches off)'}")

print("=" * 78, "\n2) check_startup() sul log VERO del motore in produzione")
for spec, want in [("baseline", "None = il motore e' cosi' adesso"),
                   ("ccd8::INFERNIX_TMP_CPU_PLACEMENT=ccd,8", "un messaggio: nessun placement line"),
                   ("stage32::INFERNIX_TMP_STAGE_CTAS=32", "un messaggio: nessun switches line")]:
    arm = ab.parse_arm(spec)
    print(f"   {spec:<36} contro il log vero ({want}) ->",
          repr(ab.check_startup(ab.expect_from_switches(arm["switches"]), logs)))
for spec in ["baseline", "ccd8::INFERNIX_TMP_CPU_PLACEMENT=ccd,8", "stage32::INFERNIX_TMP_STAGE_CTAS=32"]:
    arm = ab.parse_arm(spec)
    fake = ab.fake_startup_log(arm)
    print(f"   {spec:<36} contro un log che lo conferma (fake) ->",
          repr(ab.check_startup(ab.expect_from_switches(arm["switches"]), fake)),
          "|", fake.replace("\n", " / ")[:110])

print("=" * 78, "\n3) sh() con check=True su un comando che fallisce (il messaggio nuovo)")
try:
    ab.sh(["sh", "-c", "echo stdout-di-prova; echo stderr-di-prova >&2; exit 3"], check=True)
except RuntimeError as e:
    print("   RuntimeError:", str(e)[:120])

print("=" * 78, "\n4) /health")
print("   healthy() =", ab.healthy(), "| crudo:", urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=5).read().decode())
print("   /v1/models:", json.loads(urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=5).read())["data"][0]["id"])
print("   metrics() =", ab.metrics())

print("=" * 78, "\n5) una richiesta con max_tokens 16 (temperatura 0, prompt corto)")
args = argparse.Namespace(max_wait_idle=90, request_timeout=120, dry_run=False)
req = {"class": "short", "temperature": 0.0, "seed": 20261130, "max_tokens": 16,
       "payload": {"messages": [{"role": "user", "content": ab.WARMUP_SHORT}]}}
t0 = time.time()
row = ab.send(req, "swift-1.5-flash-next-dense8", args)
print(f"   in {time.time() - t0:.1f} s")
for k in ("status", "decode_tok_s", "prefill_tok_s", "ttft_ms", "prompt_tokens", "output_tokens",
          "expert_routed", "expert_hits", "cpu_served", "host_pct_mean", "host_pct_max",
          "lane_wait_s", "wall_s"):
    print(f"   {k:16} = {row[k]}")

print("=" * 78, "\n6) host_pct() rilegge i log del contenitore via sh() (dopo la richiesta)")
print("   host_pct(since 60 s fa) =", ab.host_pct(time.time() - 60))
print("=" * 78, "\nfine: nessun restart, nessuna scrittura")
