"""Unit tests for services/drilling_perf.py (page 2). Run: python tests/test_drilling_perf.py"""
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import demo_source as demo  # noqa: E402
from services import drilling_perf as dpf  # noqa: E402
from services import predictive as pv  # noqa: E402
from services import programme_schema as prog  # noqa: E402
from services.drilling_analytics import analyse, merged_config  # noqa: E402

EPOCH = 1_790_000_000.0


def demo_records(stop):
    recs = []
    for ann in demo.demo_annotations(EPOCH, 0, stop):
        recs.append({"kind": ann["kind"], "event_time": ann["t"], "md": ann.get("md"), "source": "demo", "id": None,
                     "payload": {k: v for k, v in ann.items() if k not in ("kind", "t", "md")}})
    return recs


def _cfg(stop, over=None):
    cfg = merged_config({**demo.DEMO_CONFIG, **(over or {})})
    cfg["bit_sizes"] = sorted((a["t"], a["bit_size_in"]) for a in demo.demo_annotations(EPOCH, 0, stop) if a["kind"] == "equipment" and a.get("bit_size_in"))
    return cfg


def run_demo(hours=6.0, at_days=2.3, over=None, simulated=True, now=None, hr_override=None, wave=True):
    stop = EPOCH + at_days * 86400
    start = stop - hours * 3600
    cfg = _cfg(stop, over)
    rows, step = demo.demo_rows(EPOCH, start, stop, 5)
    res = analyse(rows, start, stop, cfg, sample_s=step)
    ops, rows = res.pop("_ops"), res.pop("_rows")
    rcfg = res["config"]
    recs = demo_records(stop)
    tqf = dpf.TQ.get(rcfg.get("torque_unit"))
    runs = dpf.bit_runs(recs, stop)
    trend = []
    for r in runs:
        ra, rb = max(r["start"], stop - 20 * 86400), min(r["end"], stop)
        if rb - ra < 300:
            continue
        rr, _ = demo.demo_rows(EPOCH, ra, rb, 30)
        rres = analyse(rr, ra, rb, rcfg, sample_s=30)
        rops, rr = rres.pop("_ops"), rres.pop("_rows")
        r["stats"] = dpf.run_stats(rr, rops, rcfg, tqf, ra, rb)
        if r["in_hole"]:
            trend = dpf.time_bins(rr, rops, rcfg, tqf, ra, rb, nb=60)
    an = pv.detect(rows, ops, {**rcfg, "_sample_s": step}, start, stop)
    hb = res.get("latest_t") or stop
    hr = hr_override if hr_override is not None else demo.demo_highrate(EPOCH, hb - 3600, hb)
    wv = demo.demo_waveform(EPOCH, hb - 3600, hb) if wave else None
    out = dpf.build(rows, ops, res, recs, prog.sample_programme(), rcfg, an, hr, wv, demo.demo_offsets(), now or stop, simulated,
                    {"runs": runs, "run_trend": trend, "bit_share_pct": 50.0})
    return out, rows, ops


def test_end_to_end_demo():
    out, rows, ops = run_demo()
    assert out["available"] and out["status_note"] == "SIMULATED EXAMPLE - NOT VALIDATED"
    c = out["current"]
    assert c["rop_on_bottom_period"] is not None and c["mse_mpa"] is not None and c["doc"] is not None
    # interval-average ROP <= on-bottom ROP (non-drilling time in the denominator)
    assert c["rop_interval"] <= c["rop_on_bottom_period"] + 1e-6
    assert out["bit"] and out["bit"]["current"] is not None
    run = next(r for r in out["bit"]["runs"] if r["key"] == out["bit"]["current"])
    assert run["iadc"]["valid"] is True and run["in_hole"]
    assert out["bit"]["health"]["status"] == "Not assessed"          # no fabricated in-hole wear
    d = out["dysfunction"]
    assert d["windows"]
    if ops[-1] == "DRILLING_ROTARY" and (rows[-1].get("wob") or 0) > 3:
        assert d["spectrum"] and d["spectrum"]["simulated"] and d["spectrum"]["fmax"] <= d["spectrum"]["fs"] / 2
    else:
        assert d["spectrum"] is None and d["spectrum_reason"]
    assert d["score"] is None or 0 <= d["score"] <= 100
    assert "Not a probability" in d["score_method"]


def test_doc_and_mse_units():
    assert dpf.doc_mm(30.0, 100.0) == 30 * 1000 / 6000                      # 30 m/h at 100 rpm = 5 mm/rev
    assert dpf.doc_mm(30.0, 0.0) is None and dpf.doc_mm(30.0, 5.0) is None   # slide / zero RPM excluded
    cfg = merged_config({"torque_unit": "kNm", "bit_diameter_in": 8.5})
    e = {"t": None, "wob": 10.0, "rpm": 100.0, "torque": 10.0, "rop": 20.0}
    psi = 4 * 10 * 2204.62 / (math.pi * 8.5 ** 2) + 480 * 10 * 737.562 * 100 / (8.5 ** 2 * (20 / 0.3048))
    assert abs(dpf.mse_mpa(e, cfg) - round(psi) * 0.00689476) < 0.01
    assert dpf.mse_mpa(e, merged_config({"bit_diameter_in": 8.5})) is None   # torque unit not verified -> no MSE


def test_iadc_and_dull_grade():
    assert dpf.iadc_check("M323", "PDC")["valid"] is True
    assert dpf.iadc_check("437", "PDC")["valid"] is False                       # roller-cone code on a PDC bit
    assert dpf.iadc_check("437", "TCI roller cone")["valid"] is True
    assert dpf.iadc_check("437", None)["valid"] is None
    d = dpf.parse_dull("1-3-WT-A-X-I-NO-TD")
    assert d["valid"] and d["wear_pct"] == round(100 * 3 / 8)
    assert dpf.parse_dull("bad")["valid"] is False and dpf.parse_dull(None) is None


def test_run_boundaries():
    recs = [{"kind": "equipment", "event_time": 100.0, "md": 500, "payload": {"bit_run": 1, "bit_size_in": 12.25, "bit_type": "PDC"}},
            {"kind": "equipment", "event_time": 900.0, "md": 900, "payload": {"bit_run": 1, "dull_grade": "2-2-WT-A-X-I-NO-PR"}},
            {"kind": "equipment", "event_time": 1000.0, "md": 900, "payload": {"bit_run": 2, "bit_size_in": 12.25, "bit_type": "PDC"}},
            {"kind": "equipment", "event_time": 2000.0, "md": 1200, "payload": {"bit_run": 3, "bit_size_in": 8.5, "bit_type": "PDC"}}]
    runs = dpf.bit_runs(recs, 5000.0)
    assert [r["key"] for r in runs] == ["1", "2", "3"]
    assert runs[0]["end"] == 900.0 and runs[0]["end_basis"].startswith("dull") and runs[0]["dull"]["wear_pct"] == 25
    assert runs[1]["end"] == 2000.0 and runs[1]["dull"] is None and "next bit" in runs[1]["end_basis"]
    assert runs[2]["in_hole"] and runs[2]["end"] == 5000.0


def test_run_stats_denominators():
    t0 = EPOCH
    rows, ops = [], []
    for i in range(721):                       # 1 h at 5 s: 30 min drilling at 20 m/h, 30 min circulating
        drilling = i < 360
        rows.append({"t": t0 + 5 * i, "depth": 1000 + min(i, 360) * 5 * 20 / 3600, "wob": 10.0, "rpm": 100.0, "torque": 12.0, "rop": 20.0})
        ops.append("DRILLING_ROTARY" if drilling else "CIRCULATING")
    cfg = merged_config({"torque_unit": "kNm", "bit_diameter_in": 8.5})
    st = dpf.run_stats(rows, ops, cfg, 1.0, t0, t0 + 3600)
    assert abs(st["on_bottom_h"] - 0.5) < 0.01 and abs(st["rop_mph"] - 20) < 0.5 and abs(st["footage_m"] - 10) < 0.1
    tb = dpf.time_bins(rows, ops, cfg, 1.0, t0, t0 + 3600, nb=4)
    assert tb[0]["rop"] is not None and tb[3].get("rop") is None             # circulating bin -> no ROP (not zero)


def test_low_rate_data_not_used_for_dysfunction():
    rows = [{"t": EPOCH + 5 * i, "rpm": 100 + (30 if i % 2 else -30), "torque": 12.0, "flow_in": 600.0, "spp": 2000.0} for i in range(720)]
    out, _r, _o = run_demo(hr_override={"rows": rows, "sample_s": 5.0, "span_s": 3600, "source": "historian"}, wave=False)
    d = out["dysfunction"]
    assert not d["windows"] and "Not computed from averaged data" in d["rate_reason"]
    t = {x["key"]: x for x in d["table"]}
    assert t["ssi"]["current"] is None and t["ssi"]["level"] is None and t["ssi"]["status"] == "Unknown"
    assert t["vib"]["reason"].startswith("No vibration sensor") and d["spectrum"] is None
    assert d["score"] is None                                   # nothing evaluable -> no score, never "Low"


def test_stale_never_normal():
    out, _r, _o = run_demo(simulated=False, now=EPOCH + 2.3 * 86400 + 7200)
    assert out["stale"]
    assert all(x["level"] is None for x in out["dysfunction"]["table"]) and out["dysfunction"]["score"] is None
    assert not out["dysfunction"]["events"]


def test_thresholds_missing_means_no_level():
    out, _r, _o = run_demo(over={k: None for k in ("ssi_watch", "ssi_alert", "tqosc_watch", "tqosc_alert", "vib_watch", "vib_alert",
                                                    "surge_watch", "surge_alert", "flowinst_watch", "flowinst_alert")})
    d = out["dysfunction"]
    assert all(x["status"] in ("No limit set", "Unknown", "Not evaluated") for x in d["table"])
    assert d["score"] is None and not d["events"]


def test_events_persistence_hysteresis_and_gap():
    cfg = {"ssi_watch": 0.3, "ssi_alert": 0.6, "dysf_persist_windows": 2}
    w = lambda t, v: {"t": t, "ssi": v, "bit_md": 1000}  # noqa: E731
    seq = [w(0, 0.1), w(30, 0.35), w(60, 0.1), w(90, 0.35), w(120, 0.7), w(150, 0.28), w(180, 0.2), w(210, 0.2), w(240, 0.1)]
    ev = dpf.events_from(seq, cfg, 30)
    assert len(ev) == 1 and ev[0]["severity"] == "High" and ev[0]["closed_by"] == "below clear level"   # single 0.35 window ignored; 0.28 > 0.24 holds open
    ev2 = dpf.events_from([w(0, 0.4), w(30, 0.4), w(60, 0.4), w(400, 0.4)], cfg, 30)
    assert ev2[0]["closed_by"] == "data gap"


def test_spectrum_frequency_and_amplitude():
    fs, n = 1024.0, 4096
    g = [0.5 * math.sin(2 * math.pi * 100 * k / fs) for k in range(n)]
    sp = dpf.spectrum({"fs": fs, "g": g, "fmax": 250})
    top = sp["peaks"][0]
    assert abs(top["f"] - 100) <= sp["df"] and abs(top["a"] - 0.5) < 0.05 and sp["window"] == "Hann" and sp["fmax"] == 250
    assert dpf.spectrum({"fs": fs, "g": g[:100]}) is None


def test_sensitivity_needs_data_and_flags_association():
    assert not dpf.sensitivity([{"wob": 1, "rpm": 2, "flow": 3, "rop": 4}] * 5)["available"]
    import random
    rnd = random.Random(1)
    cb = []
    for _ in range(80):
        wob, rpm, fl = rnd.uniform(8, 14), rnd.uniform(80, 130), rnd.uniform(500, 600)
        cb.append({"wob": wob, "rpm": rpm, "flow": fl, "rop": 2 * wob + 0.05 * rpm + rnd.gauss(0, 0.5)})
    s = dpf.sensitivity(cb)
    assert s["available"] and s["items"][0]["key"] == "wob" and "not causal" in s["method"].lower()
    sc = dpf.scenario_setpoints(cb, {"wob": {"min": 9, "max": 12}}, {})
    w = next(i for i in sc["items"] if i["key"] == "wob")
    assert w["scenario"] <= 12 and sc["scenario_rop"] is not None


def test_cost_requires_configuration():
    out, _r, _o = run_demo(over={"cost_per_day": None, "fuel_l_per_day": None})
    assert out["cost"]["cost_per_day"] is None and any("not set" in a for a in out["cost"]["assumptions"])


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
