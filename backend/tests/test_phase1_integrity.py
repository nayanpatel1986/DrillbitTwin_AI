"""Phase 1 (audit 7 Dec 2026): footage, depth sanity and pump-evidence rules. Synthetic data - proves the code path,
not operational accuracy (run: python -m pytest tests/test_phase1_integrity.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import drilling_analytics as da  # noqa: E402
from services import rig_performance as rp  # noqa: E402

CFG = da.merged_config({})


def row(t, depth, bit, wob=0.0, rpm=0.0, spm=0.0, flow=0.0, spp=0.0, rop=None):
    return {"t": t, "depth": depth, "bit_depth": bit, "wob": wob, "rpm": rpm, "spm": spm, "flow_in": flow, "spp": spp, "rop": rop}


def drilling(t0, n, d0, rate_m_per_s=0.0005, dt=0.5):
    return [row(t0 + i * dt, d0 + i * dt * rate_m_per_s, d0 + i * dt * rate_m_per_s, 8, 80, 100, 500, 2000) for i in range(n)]


def test_depth_jitter_adds_no_footage():
    rows = [row(i * 0.5, 1000 + (0.01 if i % 2 else 0), 990) for i in range(7200)]
    r = da.analyse(rows, 0, 3600, CFG, sample_s=0.5)
    assert r["rop"]["footage_m"] <= 0.011            # only the first 0.01 m rise, never per oscillation


def test_monotonic_drilling_footage_equals_depth_increase():
    rows = drilling(0, 2400, 1000.0)
    r = da.analyse(rows, 0, 1200, CFG, sample_s=0.5)
    assert abs(r["rop"]["footage_m"] - (rows[-1]["depth"] - rows[0]["depth"])) < 0.01
    assert abs(r["rop"]["on_bottom_rop_mph"] - 1.8) < 0.1


def test_gap_footage_reported_separately_and_same_on_rig_performance():
    rows = drilling(0, 1200, 1000.0) + drilling(1200, 1200, 1000.6)     # 10 min gap while drilling
    r = da.analyse(rows, 0, 1800, CFG, sample_s=0.5)
    assert abs(r["rop"]["footage_gap_m"] - 0.3) < 0.01   # depth change across the gap: not attributed
    ops = r["_ops"]
    perf = rp.build(r["_rows"], ops, r, [], r["config"], (0, 1800, "w"), (0, 1800, "w"), 1800)
    assert abs(perf["kpi"]["meters"] - r["rop"]["footage_m"]) < 0.06      # same validated metres on both pages
    assert abs(perf["kpi"]["meters_gap_unattributed"] - 0.3) < 0.06


def test_depth_reset_then_recovery_not_double_counted():
    rows = drilling(0, 600, 1000.0)
    top = rows[-1]["depth"]
    rows += [row(300 + i * 0.5, top - 5, top - 5) for i in range(20)]           # depth reset down 5 m
    rows += [row(310 + i * 0.5, top - 5 + i * 0.00025, top - 5 + i * 0.00025, 8, 80, 100, 500, 2000) for i in range(600)]
    r = da.analyse(rows, 0, 700, CFG, sample_s=0.5)
    assert len(r["rop"]["depth_resets"]) == 1
    assert r["rop"]["footage_m"] < 0.5                      # 0.15 + 0.075 m, not the 5 m recovery


def test_frozen_hole_depth_gives_no_false_zero_rop():
    rows = [row(i * 0.5, 1000.0, 999.9, 8, 80, 100, 500, 2000, rop=15.0) for i in range(1200)]
    r = da.analyse(rows, 0, 600, CFG, sample_s=0.5)
    assert r["rop"]["on_bottom_rop_mph"] is None
    assert "Insufficient data" in (r["rop"]["on_bottom_rop_note"] or "")


def test_bit_below_hole_is_unknown_and_flagged():
    rows = [row(i * 0.5, 1000.0, 1000.0 + i * 0.01, 8, 80, 100, 500, 2000) for i in range(600)]
    r = da.analyse(rows, 0, 300, CFG, sample_s=0.5)
    assert r["current"]["op"] == "UNKNOWN"
    assert r["quality"]["checks"] and r["quality"]["checks"][0]["key"] == "bit_below_hole"


def test_wob_without_pump_evidence_is_not_drilling():
    rows = [row(i * 0.5, 1000 + i * 0.0005, 1000 + i * 0.0005, 8, 80, None, None, None) for i in range(1200)]
    r = da.analyse(rows, 0, 600, CFG, sample_s=0.5)
    assert r["current"]["op"] == "UNKNOWN"


def test_interval_rop_excludes_gaps():
    rows = drilling(0, 1200, 1000.0) + drilling(3000, 1200, 1000.3)     # 2400 s gap
    r = da.analyse(rows, 0, 3600, CFG, sample_s=0.5)
    # 0.6 m validated over ~1200 s covered = ~1.8 m/hr (gap excluded), not 0.6 m / 3600 s
    assert 1.5 < r["rop"]["interval_rop_mph"] < 2.0


def test_valid_zero_rop_kept_when_no_progress_evidence():
    rows = [row(i * 0.5, 1000.0, 1000.0, 8, 80, 100, 500, 2000, rop=0.0) for i in range(1200)]
    r = da.analyse(rows, 0, 600, CFG, sample_s=0.5)
    assert r["rop"]["on_bottom_rop_mph"] == 0.0
