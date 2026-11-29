"""Unit tests for services/wellbore_intel.py (page 3). Run: python tests/test_wellbore_intel.py"""
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import demo_source as demo  # noqa: E402
from services import hydraulics as hy  # noqa: E402
from services import predictive as pv  # noqa: E402
from services import programme_schema as prog  # noqa: E402
from services import wellbore as wbm  # noqa: E402
from services import wellbore_intel as wbi  # noqa: E402
from services.drilling_analytics import analyse, merged_config  # noqa: E402

EPOCH = 1_790_000_000.0


def demo_records(epoch, stop):
    recs = []
    for ann in demo.demo_annotations(epoch, 0, stop):
        recs.append({"kind": ann["kind"], "event_time": ann["t"], "md": ann.get("md"), "source": "demo",
                     "payload": {k: v for k, v in ann.items() if k not in ("kind", "t", "md")}})
    for wr in demo.demo_wellbore_records(epoch, stop):
        recs.append({"kind": wr["kind"], "event_time": wr["t"], "md": wr.get("md"), "source": "demo",
                     "payload": {k: v for k, v in wr.items() if k not in ("kind", "t", "md")}})
    for c in demo.demo_mud_checks(epoch, epoch, stop):
        recs.append({"kind": "mud_check", "event_time": c["t"], "md": c.get("md"), "source": "demo", "payload": {k: v for k, v in c.items() if k not in ("t", "md")}})
    return recs


def run_demo(hours=6.0, at_days=4.0, cfg_over=None, records=None, simulated=True, now=None):
    stop = EPOCH + at_days * 86400
    start = stop - hours * 3600
    rows, step = demo.demo_rows(EPOCH, start, stop, 5)
    cfg = merged_config({**demo.DEMO_CONFIG, **(cfg_over or {})})
    cfg["bit_sizes"] = sorted((a["t"], a["bit_size_in"]) for a in demo.demo_annotations(EPOCH, 0, stop) if a["kind"] == "equipment" and a.get("bit_size_in"))
    res = analyse(rows, start, stop, cfg, sample_s=step)
    ops, rows = res.pop("_ops"), res.pop("_rows")
    recs = demo_records(EPOCH, stop) if records is None else records
    programme = prog.sample_programme()
    wb = wbm.build(rows, ops, recs, programme, res["config"], res)
    an = pv.detect(rows, ops, {**res["config"], "_sample_s": step}, start, stop)
    out = wbi.build(rows, ops, res, wb, recs, programme, res["config"], an, now or stop, simulated, "RT (sample)")
    return out, rows, ops


def test_demo_end_to_end_consistent():
    out, rows, _ = run_demo()
    assert out["available"] and out["simulated"] and out["status_note"] == "SIMULATED EXAMPLE - NOT VALIDATED"
    b = out["balance"]
    assert b["margins"] and b["margins"]["overbalance_sg"] is not None and b["margins"]["frac_margin_sg"] is not None
    assert out["inputs"]["ppfg"]["kind"] == "approved"
    # MD and TVD distinct below the kick-off point (inclined sample trajectory)
    d = out["depth"]
    assert d["hole_md"] > 1000 and d["hole_tvd"] < d["hole_md"] - 1
    # pressure profile: bar = sg * 0.0980665 * TVD
    p = [x for x in b["profile"] if x.get("pp_sg") is not None and x.get("tvd")][-1]
    assert abs(p["pp_bar"] - p["pp_sg"] * 0.0980665 * p["tvd"]) < 0.2
    # ECD >= MW everywhere it is modelled
    assert all(x["ecd_sg"] >= x["mw_sg"] - 1e-6 for x in b["profile"] if x.get("ecd_sg") is not None)
    # risk scores are indicator scores in 0..100 or None, never probabilities
    for v in out["risk"]["scores"].values():
        assert v is None or 0 <= v <= 100
    assert "Not a probability" in out["risk"]["method"]
    assert out["risk"]["matrix"]["available"] and "SAMPLE" in out["risk"]["matrix"]["reference"]
    assert out["cleaning"]["psd"] and out["cleaning"]["psd"]["simulated"]


def test_status_below_pore_pressure_not_safe_even_if_below_fg():
    m = {"overbalance_sg": -0.02, "ob_md": 2000.0, "frac_margin_sg": 0.25, "fm_md": 1800.0, "fm_basis": "ECD (circulating)"}
    name, tone, _why = wbi.balance_status(m, 0.03, 0.05, False)
    assert name == "Below pore pressure" and tone == "bad"
    assert wbi.balance_status(None, 0.03, 0.05, False)[0] == "Unknown"
    assert wbi.balance_status(m, 0.03, 0.05, True)[0] == "Stale data"
    ok = {**m, "overbalance_sg": 0.1}
    assert wbi.balance_status(ok, None, None, False)[0] == "Inside estimated window"   # no approved limits -> not "Within window"
    assert wbi.balance_status(ok, 0.03, 0.05, False)[0] == "Within window"


def test_ppfg_no_extrapolation_and_planned_fallback():
    src = {"kind": "approved", "points": [{"md": 0.0, "pp": 1.0, "fg": 1.5}, {"md": 1000.0, "pp": 1.2, "fg": 1.7}]}
    assert wbi.ppfg_at(src, 500) == (1.1, 1.6)
    assert wbi.ppfg_at(src, 1500) == (None, None)
    s2 = wbi.ppfg_source([], prog.sample_programme(), EPOCH)
    assert s2["kind"] == "planned" and "planning reference" in s2["label"]
    assert wbi.ppfg_source([], None, EPOCH) is None


def test_open_hole_margin_uses_same_depth_and_fit_at_shoe():
    src = {"kind": "approved", "points": [{"md": 0.0, "pp": 1.0, "fg": 1.5}, {"md": 3000.0, "pp": 1.3, "fg": 1.8}]}
    sv = [{"md": 0, "inc": 0, "azi": 0}]
    m = wbi.open_hole_margins(1.25, src, [], sv, 1000.0, 2500.0, 2500.0, {"emw_sg": 1.55, "type": "LOT"}, False)
    # PP at 2500 = 1.25 -> overbalance 0 at the deepest point
    assert abs(m["overbalance_sg"]) < 1e-3 and abs(m["ob_md"] - 2500) < 1
    # static fracture margin: LOT 1.55 at the shoe vs MW 1.25 -> 0.30 (profile FG at 1000 would be 1.6)
    assert abs(m["frac_margin_sg"] - 0.30) < 1e-3 and m["fm_basis"] == "MW (static)"


def test_ecd_along_hole_uses_interval_losses():
    segs = [{"top_md": 0, "base_md": 1000, "loss_psi": 100.0}, {"top_md": 1000, "base_md": 2000, "loss_psi": 300.0}]
    assert wbi.apl_to(500, segs) == 50.0 and wbi.apl_to(1500, segs) == 250.0 and wbi.apl_to(2500, segs) == 400.0
    e = wbi.ecd_at(2000, 2000, 1.2, segs)
    assert abs(e - (1.2 + 400 * 0.0689476 / (0.0980665 * 2000))) < 1e-9


def test_annular_velocity_follows_geometry_changes():
    st = {"md": 2500, "q_gpm": 500, "hole_in": 8.5, "casing_id_in": 8.681, "casing_shoe_md": 1800, "tvd_m": 2400,
          "mud": {"mud_weight_sg": 1.3, "pv_cp": 15, "yp_lb100ft2": 20}, "string": demo.SAMPLE_STRING[8.5], "cuttings": {"ds_in": 0.25, "sg": 2.6}, "rop_mph": 20}
    res = hy.compute(st)
    segs = wbi.ann_segments(res)
    assert len(segs) >= 3 and abs(segs[-1]["base_md"] - 2500) < 0.5
    # velocity is higher around the collars (larger OD) than around the drill pipe in the same hole
    dp = [s for s in segs if s["d_pipe_in"] == 5.0 and s["d_hole_in"] == 8.5][0]
    dc = [s for s in segs if s["d_pipe_in"] == 6.5 and s["d_hole_in"] == 8.5][0]
    assert dc["va_mps"] > dp["va_mps"]
    q_m3s = 500 * 3.78541e-3 / 60
    area = math.pi / 4 * ((8.5 * 0.0254) ** 2 - (5.0 * 0.0254) ** 2)
    assert abs(dp["va_mps"] - q_m3s / area) / (q_m3s / area) < 0.01     # unit check: m/s from gpm and inches
    ci = wbi.cuttings_by_interval(res, st["cuttings"], 20, 500, 8.5)
    assert ci and all(0 <= c["ca_pct"] <= 100 for c in ci)


def test_flow_calibration_no_extrapolation_and_validation():
    cal = [[10.0, 100.0], [60.0, 1000.0]]
    assert wbi.calibrated_out(35.0, cal) == 550.0
    assert wbi.calibrated_out(5.0, cal) is None and wbi.calibrated_out(70.0, cal) is None
    assert wbi.calibrated_out(40.0, None) is None
    assert merged_config({"flow_out_cal": [[50, 10], [20, 20]]})["flow_out_cal"] is None      # flow must rise with paddle %
    assert merged_config({"flow_out_cal": [[0, 0], [100, 1600]]})["flow_out_cal"] == [[0, 0], [100, 1600]]
    assert merged_config({"flow_out_cal": [[0, 0]]})["flow_out_cal"] is None


def test_uncalibrated_paddle_is_not_compared():
    out, _r, _o = run_demo(cfg_over={"flow_out_cal": None})
    assert out["current"]["flow_out_cal"] is None and not out["cleaning"]["flow_balance"]
    assert all(s.get("flow_out_cal") is None for s in out["series"] if not s.get("gap"))
    assert any("not calibrated" in r["text"] for r in out["recommendations"])


def test_valid_zero_flow_and_stale_data():
    out, rows, _ = run_demo(simulated=False, now=EPOCH + 4 * 86400 + 3600)
    assert out["stale"] and out["balance"]["status"] == "Stale data"
    assert all(c["level"] is None for k in out["risk"]["contributors"] for c in out["risk"]["contributors"][k])
    assert all(v is None for v in out["risk"]["scores"].values())
    # pumps off -> annular velocity is a valid 0, not missing
    off = [s for s in out["series"] if not s.get("gap") and s.get("flow_in") == 0.0]
    assert off and all(s["va_mps"] == 0.0 for s in off)


def test_missing_ppfg_is_unknown_not_normal():
    out, _r, _o = run_demo(records=[r for r in demo_records(EPOCH, EPOCH + 4 * 86400) if r["kind"] not in ("ppfg",)], cfg_over={})
    # sample programme still provides planned formations -> planned label
    assert out["inputs"]["ppfg"]["kind"] == "planned"
    import copy
    stop = EPOCH + 4 * 86400
    rows, step = demo.demo_rows(EPOCH, stop - 3600, stop, 5)
    cfg = merged_config(demo.DEMO_CONFIG)
    res = analyse(rows, stop - 3600, stop, cfg, sample_s=step)
    ops, rows = res.pop("_ops"), res.pop("_rows")
    p = copy.deepcopy(prog.sample_programme())
    p["formations"] = []
    recs = [r for r in demo_records(EPOCH, stop) if r["kind"] != "ppfg"]
    wb = wbm.build(rows, ops, recs, p, res["config"], res)
    o2 = wbi.build(rows, ops, res, wb, recs, p, res["config"], {"events": []}, stop, True)
    assert o2["balance"]["status"] == "Unknown" and o2["balance"]["tone"] == "muted"
    assert o2["risk"]["contributors"]["influx"][0]["level"] is None


def test_tank_transfer_not_counted_as_unexplained():
    t0 = EPOCH
    rows, ops = [], []
    for i in range(400):
        tr = min(1.0, max(0.0, (i - 200) / 20))   # 5 m3 transfer from tank3 (reserve) into tank1 (active)
        rows.append({"t": t0 + 5 * i, "depth": 2000.0, "bit_depth": 2000.0, "flow_in": 0.0, "spp": 0.0, "tank1": 40 + 5 * tr, "tank2": 30.0, "tank3": 50 - 5 * tr,
                     "trip_tank": 2.0, "rpm": 0, "wob": 0, "hookload": 80, "block": 10})
    cfg = merged_config({**demo.DEMO_CONFIG, "active_tanks": ["tank1", "tank2"]})
    res = analyse(rows, t0, t0 + 2000, cfg, sample_s=5)
    ev = res["mud"]["events"]
    assert ev and all(e["status"] == "Possible transfer" for e in ev)
    ops, rows = res.pop("_ops"), res.pop("_rows")
    o = wbi.build(rows, ops, res, None, [], None, res["config"], {"events": []}, t0 + 2000, True)
    assert o["cleaning"]["unexplained_m3"] == 0.0


def test_section_targets_override_and_risk_matrix_needs_config():
    cfg = merged_config({"av_min_mps": 0.5, "section_targets": {"8.5": {"av_min_mps": 0.8}}})
    assert wbi.targets_for(cfg, 8.5)["av_min_mps"] == 0.8 and wbi.targets_for(cfg, 12.25)["av_min_mps"] == 0.5
    assert not wbi._matrix(None, {"loss": 10})["available"]
    assert merged_config({"risk_matrix": {"likelihood_bands": [50, 25, 75], "consequence": {"loss": "High"}}})["risk_matrix"] is None
    m = wbi._matrix({"likelihood_bands": [25, 50, 75], "consequence": {"loss": "High"}}, {"loss": 60, "influx": None, "packoff": 0, "stuck": 10})
    li = {i["key"]: i for i in m["items"]}
    assert li["loss"]["likelihood"] == "High" and li["influx"]["likelihood"] is None and li["packoff"]["reason"] == "consequence not configured"


def test_score_rule():
    assert wbi.score_of([{"level": "Normal"}]) is None
    assert wbi.score_of([{"level": "Normal"}, {"level": None}, {"level": "Normal"}]) == 0
    assert wbi.score_of([{"level": "Watch"}, {"level": "Alert"}, {"level": "Normal"}]) == 100
    assert wbi.score_of([{"level": "Watch"}, {"level": "Watch"}]) == 60


def test_gaps_insert_breaks():
    sch = demo.schedule(EPOCH)
    sch.extend_to(EPOCH + 6 * 86400)
    g = next(g for g in sch.gaps if g[1] - g[0] > 120 and g[0] > EPOCH + 86400)
    out, _r, _o = run_demo(hours=3, at_days=(g[1] + 3600 - EPOCH) / 86400)
    marks = [s for s in out["series"] if s.get("gap")]
    assert marks and any(g[0] - 60 <= m["t"] <= g[1] for m in marks)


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
