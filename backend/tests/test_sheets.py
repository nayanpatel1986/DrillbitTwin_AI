"""Stand sheet, trip sheet and flowback on simulated data + small synthetic cases. Run: python tests/test_sheets.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import demo_source as demo  # noqa: E402
from services import programme_schema as prog  # noqa: E402
from services import sheets  # noqa: E402
from services.drilling_analytics import analyse, merged_config  # noqa: E402

EPOCH = 1_790_000_000.0
_cache = {}


def _demo():
    if "d" in _cache:
        return _cache["d"]
    stop = EPOCH + 3 * 86400
    rows, step = demo.demo_rows(EPOCH, EPOCH, stop, 5)
    cfg = merged_config(demo.DEMO_CONFIG)
    anns = demo.demo_annotations(EPOCH, 0, stop)
    cfg["bit_sizes"] = sorted((a["t"], a["bit_size_in"]) for a in anns if a["kind"] == "equipment" and a.get("bit_size_in"))
    res = analyse(rows, EPOCH, stop, cfg, sample_s=step)
    ops, rows = res.pop("_ops"), res.pop("_rows", rows)
    rec = lambda a: {"kind": a["kind"], "event_time": a["t"], "md": a.get("md"), "source": "demo", "payload": {k: v for k, v in a.items() if k not in ("kind", "t", "md")}}  # noqa: E731
    recs = [rec(a) for a in anns] + [rec(w) for w in demo.demo_wellbore_records(EPOCH, stop)]
    _cache["d"] = (rows, ops, res, recs, prog.sample_programme())
    return _cache["d"]


def test_stand_sheet_footage_and_adherence():
    rows, ops, res, _recs, p = _demo()
    ss = sheets.stand_sheet(rows, ops, res, res["config"], p)
    assert ss["available"] and len(ss["stands"]) > 10
    for s in ss["stands"]:
        assert s["footage_m"] > 0 and s["rop_mph"] == round(s["footage_m"] / (s["on_bottom_s"] / 3600), 1) or abs(s["rop_mph"] - s["footage_m"] / (s["on_bottom_s"] / 3600)) < 0.2
        for a in s["adherence"].values():
            assert 0 <= a["pct_in_range"] <= 100
    d = ss["distributions"]["connection_s"]
    assert d["p10"] <= d["p50"] <= d["p90"] and sum(h["n"] for h in d["hist"]) == d["n"]


def test_trip_sheet_open_end_matches_simulated_fill():
    rows, _ops, res, recs, _p = _demo()
    ts = sheets.trip_sheet(rows, res, res["config"], recs)
    assert ts["available"] and ts["pipe_fill"] == "open"
    t = ts["trips"][0]
    assert t["n_stands"] >= 5 and t["reason"] is None
    # the simulator fills exactly the open-end steel displacement -> cumulative deviation is small (tank noise only)
    assert abs(t["cum_deviation_m3"]) < 0.15 * t["total_expected_m3"] + 0.1
    s0 = t["stands"][0]
    od, idd = 5.0, 4.276
    assert abs(s0["expected_open_m3"] - math.pi / 4 * (od ** 2 - idd ** 2) * 0.0254 ** 2 * s0["length_m"]) < 1e-3
    assert s0["expected_closed_m3"] > s0["expected_open_m3"]


def test_trip_sheet_without_assumption_gives_no_deviation():
    rows, _ops, res, recs, _p = _demo()
    cfg = dict(res["config"], trip_pipe_fill=None)
    t = sheets.trip_sheet(rows, res, cfg, recs)["trips"][0]
    assert t["cum_deviation_m3"] is None and "not configured" in t["reason"] and all(s["deviation_m3"] is None for s in t["stands"])


def test_trip_tank_refill_step_excluded():
    rows = [{"t": float(i * 5), "bit_depth": 1000 - min(i, 60) * 0.5, "trip_tank": 4.0 - min(i, 60) * 0.0017 + (3.0 if i > 30 else 0)} for i in range(80)]
    an = {"trips": {"items": [{"direction": "TRIP_OUT", "start": 0, "end": 395, "bit_start": 1000, "bit_end": 970}]}}
    eq = [{"kind": "equipment", "event_time": -1, "payload": {"bit_size_in": 8.5, "dp_od_in": 5.0, "dp_id_in": 4.276, "bha_length_m": 100, "dc_od_in": 6.5, "dc_id_in": 2.8}}]
    cfg = {"trip_pipe_fill": "open", "stand_length_m": 28.0, "bit_move_mpm": 3.0, "gap_s": 30}
    t = sheets.trip_sheet(rows, an, cfg, eq)["trips"][0]
    st = t["stands"][0]
    assert st["flags"] and "excluded" in st["flags"][0]
    assert abs(st["measured_m3"] - 0.1) < 0.01               # 60 x 0.0017 m3 pumped in, the +3 m3 refill removed


def test_flowback_envelope_needs_min_events_and_flags_simulated_large_flowback():
    rows, ops, res, recs, p = _demo()
    fb = sheets.flowback(rows, ops, res["config"], p, recs)
    assert fb["available"]
    evs = fb["events"]
    assert all(e["envelope"] is None for e in evs[:5])
    flagged = [e for e in evs if e.get("indicator")]
    assert flagged, "simulated larger flowback should fall outside the reference envelope"
    assert not any(e["transfer_in_window"] and e.get("indicator") for e in evs)
    assert len(flagged) <= len(evs) // 4 + 1


if __name__ == "__main__":
    import inspect
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    print(f"{'FAILED' if failed else 'ALL'} {failed} failed")
    sys.exit(1 if failed else 0)
