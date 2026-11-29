"""Unit tests for services/overview.py (page 1). Run: python tests/test_overview.py"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import demo_source as demo  # noqa: E402
from services import overview as ovw  # noqa: E402
from services import predictive as pv  # noqa: E402
from services import programme_schema as prog  # noqa: E402
from services import rig_performance as rp  # noqa: E402
from services import wellbore as wbm  # noqa: E402
from services import wellbore_intel as wbi  # noqa: E402
from services.drilling_analytics import analyse, merged_config  # noqa: E402

EPOCH = 1_790_000_000.0


def records(stop):
    out = []
    for ann in demo.demo_annotations(EPOCH, 0, stop):
        out.append({"kind": ann["kind"], "event_time": ann["t"], "md": ann.get("md"), "source": "demo", "id": None, "payload": {k: v for k, v in ann.items() if k not in ("kind", "t", "md")}})
    for c in demo.demo_mud_checks(EPOCH, EPOCH, stop):
        out.append({"kind": "mud_check", "event_time": c["t"], "md": c.get("md"), "source": "demo", "payload": {k: v for k, v in c.items() if k not in ("t", "md")}})
    for w in demo.demo_wellbore_records(EPOCH, stop):
        out.append({"kind": w["kind"], "event_time": w["t"], "md": w.get("md"), "source": "demo", "payload": {k: v for k, v in w.items() if k not in ("kind", "t", "md")}})
    return out


def run(hours=2.0, at_days=2.32, over=None, simulated=True, now=None, rows_fn=None):
    stop = EPOCH + at_days * 86400
    start = stop - hours * 3600
    cfg = merged_config({**demo.DEMO_CONFIG, **(over or {})})
    cfg["bit_sizes"] = sorted((a["t"], a["bit_size_in"]) for a in demo.demo_annotations(EPOCH, 0, stop) if a["kind"] == "equipment" and a.get("bit_size_in"))
    rows, step = demo.demo_rows(EPOCH, start, stop, 5)
    if rows_fn:
        rows = rows_fn(rows)
    res = analyse(rows, start, stop, cfg, sample_s=step)
    ops, rows = res.pop("_ops"), res.pop("_rows")
    rcfg = res["config"]
    recs = records(stop)
    p = prog.sample_programme()
    wb = wbm.build(rows, ops, recs, p, rcfg, res)
    an = pv.detect(rows, ops, {**rcfg, "_sample_s": step}, start, stop)
    perf = rp.build(rows, ops, res, recs, rcfg, (start, stop, "Last 2 hours"), (start, stop, "Last 2 hours"), now or stop, p, rp.tz_of("Asia/Kolkata"), wb)
    wi = wbi.build(rows, ops, res, wb, recs, p, rcfg, an, now or stop, simulated)
    ex = pv.extrapolate(rows, ops, rcfg, 60)
    return ovw.build(rows, ops, res, perf, wi, an, ex, recs, rcfg, now or stop, simulated, "Last 2 hours"), rows, ops


def test_end_to_end_and_reconciliation():
    o, rows, ops = run()
    assert o["available"] and len(o["strip"]) == 10
    act = o["activity"]
    assert act["reconciles"], (act["sum_s"], act["span_s"])
    assert abs(sum(x["pct"] for x in act["items"]) - 100) < 1.0
    s = o["summary"]
    assert s["meters"] is not None and (s["avg_rop"] is None or s["on_bottom_rop"] is None or s["avg_rop"] <= s["on_bottom_rop"] + 1e-6)
    assert o["index"]["of"] >= 1 and 0 <= o["index"]["ok"] <= o["index"]["of"]
    assert all(a["advisory"] and "WOB" not in a["advisory"] for a in o["advisory"])


def test_valid_zero_and_stale():
    o, rows, ops = run(simulated=False, now=EPOCH + 2.32 * 86400 + 3600)
    assert o["stale"] and o["state"]["stale"]
    assert all(x["status"] in ("Stale", "No data") for x in o["strip"])
    assert all(r["tone"] == "muted" for r in o["indicators"])
    assert o["advisory"][0]["title"] == "Telemetry stale"


def test_zero_flow_is_a_value_not_missing():
    def zero(rows):
        for r in rows[-20:]:
            r.update(flow_in=0.0, spp=0.0, spm1=0.0, spm2=0.0, spm=0.0)
        return rows
    o, _r, _o = run(rows_fn=zero)
    f = {x["key"]: x for x in o["strip"]}
    assert f["flow_in"]["value"] == 0.0 and f["flow_in"]["status"] == "Live"


def test_torque_unit_unverified_not_converted():
    o, _r, _o = run(over={"torque_unit": None})
    t = next(x for x in o["strip"] if x["key"] == "torque")
    assert t["unit"] == "raw" and t["note"]
    ds = next(r for r in o["indicators"] if r["key"] == "string")
    assert ds["value"] is None and ds["reason"] == "Torque unit not verified"


def test_depth_reset_excluded_and_reported():
    def reset(rows):
        k = len(rows) // 2
        for r in rows[k:k + 3]:
            r["depth"] = 0.0
            r["bit_depth"] = 0.0
        return rows
    o, _r, _o = run(rows_fn=reset)
    assert o["summary"]["resets"] >= 1 and any(e["title"].startswith("Depth reset") for e in o["events"])
    assert o["summary"]["meters"] < 200


def test_unsupported_efficiencies_explain():
    o, _r, _o = run(over={"connection_target_min": None, "trip_rate_target_mph": None})
    s = o["summary"]
    assert s["conn_eff"] is None and "target" in s["conn_reason"] and s["trip_eff"] is None


if __name__ == "__main__":
    import inspect
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                t = time.time()
                fn()
                print(f"PASS {name} ({time.time() - t:.1f}s)")
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    print(f"{'FAILED' if failed else 'ALL'} {failed} failed")
    sys.exit(1 if failed else 0)
