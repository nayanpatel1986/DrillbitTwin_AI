"""Unit tests for services/rig_performance.py (run: python tests/test_rig_performance.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import rig_performance as rp  # noqa: E402

T0 = 1_700_000_000.0


def _setup(target_min=5.0, npt=None):
    # 0-1000 s drilling, 1000-1600 s connection (600 s), 1600-3000 s drilling, 3000-3600 no data
    rows, ops = [], []
    for t in range(0, 3000, 10):
        rows.append({"t": T0 + t, "depth": 1000 + t / 100, "bit_depth": 1000 + t / 100})
        ops.append("CONNECTION" if 1000 <= t < 1600 else "DRILLING_ROTARY")
    analysis = {"sample_s": 10, "latest_t": T0 + 2990, "connections": {"items": [{"start": T0 + 1000, "end": T0 + 1600, "duration_s": 600, "depth": 1010, "phases": None}]},
                "trips": {"items": []}}
    cfg = {"gap_s": 30, "connection_target_min": target_min, "max_rop_mph": 250}
    recs = [{"kind": "event", "event_time": T0 + a, "md": 1000, "payload": {"category": "NPT", "reason": r, "duration_s": d}} for a, d, r in (npt or [])]
    return rows, ops, analysis, cfg, recs


def _build(**kw):
    rows, ops, analysis, cfg, recs = _setup(**kw)
    w = (T0, T0 + 3600, "test")
    return rp.build(rows, ops, analysis, recs, cfg, w, w, T0 + 3600)


def test_reconciles_to_window():
    out = _build(npt=[(1400, 400, "Equipment repair - rig")])
    k = out["kpi"]
    assert abs(sum(d["s"] for d in k["distribution"]) - 3600) <= 2
    assert abs(k["no_data_s"] - 600) <= 2


def test_ilt_is_excess_above_target():
    k = _build()["kpi"]
    assert abs(k["ilt_s"] - 300) <= 1          # 600 s connection, 300 s target
    assert abs(k["connection_efficiency_pct"] - 50.0) < 0.1


def test_npt_not_double_counted_as_ilt():
    out = _build(npt=[(1400, 400, "Equipment repair - rig")])   # covers the last 200 s of the connection + 200 s drilling
    k = out["kpi"]
    assert abs(k["npt_s"] - 400) <= 1
    assert abs(k["ilt_s"] - 100) <= 1          # remaining connection time 400 s - 300 s target
    assert abs(k["equipment_availability_pct"] - 100 * (3000 - 400) / 3000) < 0.1
    assert out["connections"]["failed"] == 1


def test_no_ilt_without_benchmark():
    out = _build(target_min=None)
    assert out["kpi"]["ilt_s"] == 0 and out["kpi"]["connection_efficiency_pct"] is None
    assert out["ilt_reason"]


def test_shift_window():
    tz = rp.tz_of("Asia/Kolkata")
    sh = rp.shift_window(T0, tz, [{"name": "Day", "start": "06:00"}, {"name": "Night", "start": "18:00"}])
    assert sh["end"] - sh["start"] == 12 * 3600 and sh["start"] <= T0 < sh["end"]
    assert rp.shift_window(T0, tz, []) is None


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
            n += 1
    print(f"{n} tests passed")
