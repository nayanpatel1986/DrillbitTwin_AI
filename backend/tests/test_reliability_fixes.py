"""Regression tests for the Rig Analytics reliability fixes (screenshots 2026-12-07)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import predictive as pv  # noqa: E402

T0 = 1_700_000_000.0
CFG = {"gap_s": 30, "torque_unit": "kNm", "flow_on": 50}
R = lambda lo, hi, u: {"min": lo, "max": hi, "unit": u, "text": "", "source": "GTO", "flag": None}  # noqa: E731
PROG = {"sections": [{"name": '8-1/2"', "md_from": 0, "md_to": 5000, "depth_basis": "MD", "hole_size_in": 8.5,
                      "wob": R(4, 8, "t"), "rpm": R(80, 100, "rpm"), "discharge": R(450, 600, "gpm"), "spp": R(160, 220, "kg/cm2"), "mud": {}}]}


def _build(rows, ops, cfg=CFG):
    an = {"start": rows[0]["t"], "stop": rows[-1]["t"], "latest_t": rows[-1]["t"], "latest": rows[-1], "sample_s": 5,
          "rop": {"on_bottom_rop_mph": 20.0, "by_depth": []}, "connections": {"items": []}}
    return pv.build(rows, ops, an, cfg, PROG, [], [], [], None, None, rows[-1]["t"], False)["optimisation"]


def _row(i, rpm, wob=6, flow=500, spp=2700):
    return {"t": T0 + 5 * i, "spp": spp, "flow_in": flow, "rpm": rpm, "torque": 10, "wob": wob, "depth": 1000 + i * 0.01,
            "bit_depth": 1000 + i * 0.01, "hookload": 80, "flow_out_pct": 40, "rop": 20}


def test_no_absurd_percent_when_rpm_is_about_zero():
    rows = [_row(i, 1e-16) for i in range(400)]
    ops = ["DRILLING_ROTARY"] * 400
    t = {x["key"]: x for x in _build(rows, ops)["targets"]}
    assert t["rpm"]["change_pct"] is None                      # was +106,956,399,919,342,920 %


def test_rpm_average_uses_rotary_samples_only():
    rows = [_row(i, 90 if i < 200 else 0) for i in range(400)]
    ops = ["DRILLING_ROTARY"] * 200 + ["DRILLING_SLIDE"] * 200
    t = {x["key"]: x for x in _build(rows, ops)["targets"]}
    assert t["rpm"]["current"] == 90.0 and t["rpm"]["status"] == "In range"


def test_not_judged_when_not_drilling():
    rows = [_row(i, 90) for i in range(400)] + [_row(400 + i, 0, wob=0, flow=0, spp=40) for i in range(400)]
    ops = ["DRILLING_ROTARY"] * 400 + ["REAMING"] * 400          # last drilling 33 min ago
    out = _build(rows, ops)
    assert all(x.get("status") in ("Not drilling - not evaluated", None) for x in out["targets"] if x["key"] != "torque")


def test_planned_spp_max_is_not_a_limit():
    rows = [_row(i, 90, spp=4000) for i in range(400)]
    ops = ["DRILLING_ROTARY"] * 400
    c = {x["label"]: x for x in _build(rows, ops)["constraints"]}["SPP"]
    assert c["limit"] is None and c["status"] == "No limit set" and c["planned_max"] is not None and "not an approved limit" in c["note"]
    c2 = {x["label"]: x for x in _build(rows, ops, {**CFG, "spp_limit_psi": 3500})["constraints"]}["SPP"]
    assert c2["limit"] == 3500 and c2["status"] == "Exceeded"
