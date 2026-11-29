"""Unit tests for services/analytics_health.py (run: python tests/test_analytics_health.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import analytics_health as ah  # noqa: E402

A, B, BK = 1_700_000_000.0, 1_700_000_000.0 + 3600, 60
CFG = {"health_expected_interval_s": 1.0, "health_stale_s": 60.0, "health_stuck_s": 600.0, "health_spike_z": 8.0, "flow_on": 50, "rpm_on": 10}


def series(fn, n_per=60, skip=lambda t: False):
    d = {"t": [], "avg": [], "n": [], "min": [], "max": []}
    t = A
    k = 0
    while t < B:
        if not skip(t):
            v = fn(t, k)
            if v is not None:
                lo, hi = (v, v) if isinstance(v, float) and k % 1 == 0 and fn.__name__ == "const" else (v - 0.5, v + 0.5)
                d["t"].append(t); d["avg"].append(v); d["n"].append(n_per); d["min"].append(lo); d["max"].append(hi)
        t += BK
        k += 1
    return d


def inv(tag, kind=None, lo=0, hi=1000, device="D1", derived=False):
    return {"id": tag, "tag": tag, "name": tag, "device": device, "protocol": "Modbus TCP", "category": "x", "unit": "u", "kind": kind, "min": lo, "max": hi,
            "derived": derived}


def rows(pumps=True):
    return [{"t": A + i * BK, "flow_in": 600 if pumps else 0, "rpm": 0, "block": 10} for i in range(60)]


def run(inventory, fs, r=None):
    return ah.sensor_health(inventory, fs, A, B, BK, CFG, r if r is not None else rows(), B, {})


def test_healthy_and_counts_reconcile():
    def wave(t, k): return 100 + (k % 7)
    def const(t, k): return 5.0
    sens = run([inv("a", "spp"), inv("b", "gas_lel"), inv("c", "spp", device="D2")], {"a": series(wave), "b": series(const), "c": {"t": [], "avg": [], "n": [], "min": [], "max": []}})
    st = {s["tag"]: s for s in sens}
    assert st["a"]["status"] == "Healthy" and st["a"]["completeness_pct"] == 100.0
    assert st["b"]["status"] == "Healthy" and "not flagged" in (st["b"]["note"] or "")   # constant, no driver -> valid
    assert st["c"]["status"] == "Offline" and "communication" in st["c"]["reasons"][0]  # whole device silent: not called a sensor fault
    assert sum(1 for s in sens) == 3


def test_stuck_only_with_active_driver():
    def const(t, k): return 72.0
    fs = {"p": series(const)}
    assert run([inv("p", "spp")], fs, rows(pumps=True))[0]["status"] == "Faulty"
    s = run([inv("p", "spp")], fs, rows(pumps=False))[0]
    assert s["status"] == "Healthy" and s["stuck"] is None


def test_valid_zero_and_invalid_range():
    def zero(t, k): return 0.0
    def bad(t, k): return -50.0 if k % 5 == 0 else 100.0 + k % 3
    s = run([inv("z", "trip_tank", lo=0, hi=10), inv("x", "air", lo=0, hi=200)], {"z": {**series(zero), "min": [0.0] * 60, "max": [0.0] * 60}, "x": series(bad)})
    assert s[0]["status"] == "Healthy" and s[0]["zeros"] == 60 and s[0]["invalid_buckets"] == 0
    assert s[1]["status"] == "Faulty" and s[1]["validity_pct"] < 95


def test_gaps_and_stale():
    def wave(t, k): return 100 + (k % 7)
    gappy = series(wave, skip=lambda t: (t - A) % 600 < 120)              # 20 % missing
    stale = series(wave, skip=lambda t: t > B - 600)                         # stopped 10 min before window end
    s = run([inv("g", "spp"), inv("s", "spp")], {"g": gappy, "s": stale})
    assert s[0]["status"] == "Warning" and 75 < s[0]["completeness_pct"] < 85
    assert s[1]["status"] == "Offline" and s[1]["communication"] == "Stale"


def test_spike_vs_step():
    def spike(t, k): return 500.0 if k == 30 else 100 + (k % 3)
    def step(t, k): return 100 + (k % 3) if k < 30 else 300 + (k % 3)
    s = run([inv("sp", "spp"), inv("st", "spp")], {"sp": series(spike), "st": series(step)})
    assert s[0]["spikes"] == 1 and s[1]["spikes"] == 0


def test_near_zero_denominator_and_no_reference():
    summ = ah._pairs_summary([(A + i, 0.2, 0.0) for i in range(10)], 5.0, "pct", 50.0)
    assert summ["pct_err"] is None and summ["mape"] is None and summ["within_pct"] == 100.0
    acc = ah.accuracy([], [], {}, [], None, None, A, B, False)
    assert acc["overall"]["within_pct"] is None and all(c["status"] == "No reference" for c in acc["checks"])
    assert all(c["kind"] == "agreement" for c in acc["checks"] if not c["independent"])


def test_derived_tags_not_counted_and_models_registry():
    def wave(t, k): return 100 + (k % 7)
    out = ah.build([inv("a", "spp"), inv("t", "spm", derived=True)], {"a": series(wave), "t": series(wave)}, BK, A, B, B, CFG, rows(), ["DRILLING_ROTARY"] * 60,
                   [], None, None, {"events": []}, None, {}, {"ok": True, "latency_ms": 3}, {"records": 60, "future_records": 0, "gaps": []}, False,
                   lambda *a, **k: {}, lambda xs, ys: None)
    assert out["total_physical"] == 1 and out["derived_tags"] == 1 and sum(out["counts"].values()) == 1
    ids = {m["id"] for m in out["models"]}
    assert ids == {"opclass", "hydraulics", "td", "anomaly", "extrap", "stuck"}
    assert all(m["metrics"] is None for m in out["models"] if m["id"] in ("opclass", "anomaly", "stuck"))   # no labels in real data
    assert out["confidence"]["components"]["timestamp_alignment_pct"] == 100.0


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
            n += 1
    print(f"{n} tests passed")
