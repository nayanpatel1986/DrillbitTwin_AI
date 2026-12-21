"""Phase 3 (audit 7 Dec 2026): lighter calculations give the same results. Synthetic data."""
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import drilling_analytics as da  # noqa: E402

CFG = da.merged_config({"slips_in_codes": [0]})


def stream(n=14400, dt=0.5, seed=1):
    rnd = random.Random(seed)
    rows, d = [], 1000.0
    for i in range(n):
        t = i * dt
        drilling = (i // 1200) % 2 == 0
        if drilling:
            d += 0.0005 * dt
        rows.append({"t": t, "depth": d, "bit_depth": d if drilling else d - 3, "wob": 8 if drilling else 0, "rpm": 80 if drilling else 0,
                     "spm": 100 if drilling else 0, "flow_in": 500 if drilling else 0, "spp": 2000 if drilling else 0, "slips": 1.0 if drilling else 0.0,
                     "tank1": 40 + rnd.uniform(-0.02, 0.02) + (3 if i > 9000 else 0), "tank2": 30.0, "tank3": 20.0})
    return rows


def old_mud_events(rows, ops, cfg):
    """Reference: the gap test as it was before Phase 3 (scan of every interval)."""
    tanks = cfg["active_tanks"]
    times = [r["t"] for r in rows]
    active = [sum(r[k] for k in tanks) for r in rows]
    out, win, thr, i, j, n = [], cfg["volume_window_min"] * 60.0, cfg["volume_change_m3"], 0, 0, len(rows)
    while i < n:
        while j < i and times[i] - times[j] > win:
            j += 1
        if j == i or any(times[k + 1] - times[k] > cfg["gap_s"] for k in range(j, i)):
            i += 1
            continue
        if abs(active[i] - active[j]) >= thr:
            out.append((times[j], times[i]))
            k = i
            while k + 1 < n and times[k + 1] - times[i] < win:
                k += 1
            i = k + 1
            j = i
            continue
        i += 1
    return out


def test_mud_events_same_as_before_and_fast():
    rows = stream()
    del rows[5000:5200]                                   # a 100 s data gap
    ops = da.classify_operations(rows, CFG)["ops"]
    t0 = time.time()
    ev = da.mud_analysis(rows, ops, CFG)["events"]
    took = time.time() - t0
    assert [(e["start"], e["end"]) for e in ev] == old_mud_events(rows, ops, CFG)
    assert took < 2.0


def test_current_operation_matches_full_analysis():
    rows = stream(6000)
    c = dict(CFG, classify_lookback_s=2700)
    for stop in (1500.0, 2400.0, 2999.5):
        full = da.analyse(rows, stop - 900, stop, c, sample_s=0.5)["current"]
        light = da.current_operation(rows, stop - 900, stop, c, sample_s=0.5)
        assert {k: full[k] for k in ("op", "label", "since", "t", "confidence_pct")} == {k: light[k] for k in ("op", "label", "since", "t", "confidence_pct")}


def test_current_operation_none_without_samples():
    assert da.current_operation(stream(100), 1000, 2000, CFG) is None


def test_duplicate_timestamps_reported():
    rows = stream(600)
    counts = [{"_n": 1} for _ in rows]
    counts[10] = {"_n": 3, "_dup": 2}
    a = da.analyse(rows, 0, 300, CFG, counts=counts, sample_s=0.5)
    assert any(c["key"] == "duplicate_samples" and c["samples"] == 2 for c in a["quality"]["checks"])
