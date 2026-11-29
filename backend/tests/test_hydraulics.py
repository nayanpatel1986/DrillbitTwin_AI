"""Unit tests for services/hydraulics.py and services/wellbore.py (test-only)."""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import hydraulics as hy  # noqa: E402
from services import wellbore as wb  # noqa: E402

BASE = dict(md=2500, q_gpm=570, spp_psi=2300, rop_mph=15, hole_in=8.5, casing_id_in=8.681, casing_shoe_md=1800, tvd_m=2440,
            mud=dict(mud_weight_sg=1.20, pv_cp=15, yp_lb100ft2=20),
            string=dict(dp_od_in=5, dp_id_in=4.276, dc_od_in=6.5, dc_id_in=2.8125, bha_length_m=180, tfa_in2=0.6),
            cuttings=dict(ds_in=0.25, sg=2.6))


def run(**over):
    st = {**BASE, **over}
    return hy.compute(st)


def test_power_law_newtonian_limit():
    n, k = hy.power_law(20, 0)  # theta600 = 2 * theta300 -> n = 1
    assert abs(n - 1) < 0.01


def test_losses_increase_with_flow_and_ecd_above_mw():
    a, b = run(q_gpm=400), run(q_gpm=700)
    assert b["string_loss_psi"] > a["string_loss_psi"] and b["annulus_loss_psi"] > a["annulus_loss_psi"] and b["bit_loss_psi"] > a["bit_loss_psi"]
    assert a["ecd_sg"] > a["mw_sg"] and b["ecd_sg"] > a["ecd_sg"]


def test_bit_loss_formula():
    r = run()
    expected = 570 ** 2 * (1.2 * 8.33) / (10858 * 0.6 ** 2)
    assert abs(r["bit_loss_psi"] - expected) < 1.0


def test_annular_velocity_formula():
    r = run()
    open_hole_dp = 0.408 * 570 / (8.5 ** 2 - 5 ** 2) * 0.3048  # around drill pipe in open hole (slowest)
    assert abs(r["va_openhole_mps"] - open_hole_dp) < 0.01


def test_missing_inputs_named_and_no_numbers():
    r = run(mud={"mud_weight_sg": 1.2}, string={})
    assert "rheology: PV/YP or Fann 600/300 (mud check)" in r["missing"] and "drill pipe OD/ID (bit/BHA record)" in r["missing"]
    assert "ecd_sg" not in r


def test_pumps_off_gives_no_circulating_result():
    r = run(q_gpm=0)
    assert "ecd_sg" not in r


def test_cuttings_concentration_rises_with_rop():
    assert run(rop_mph=40)["cuttings_conc_pct"] > run(rop_mph=10)["cuttings_conc_pct"]


def test_tvd_minimum_curvature():
    assert hy.tvd_at(1000, [])[0] == 1000
    tvd, _ = hy.tvd_at(1000, [{"md": 0, "inc": 0, "azi": 0}, {"md": 500, "inc": 0, "azi": 0}, {"md": 600, "inc": 90, "azi": 0}])
    # 500 m vertical + quarter circle (radius 100/(pi/2)) + horizontal
    assert abs(tvd - (500 + 100 / (math.pi / 2))) < 0.5


def test_window_uses_planned_pp_fg_and_levels():
    prog = {"formations": [{"name": "F", "top_md": 0, "base_md": 3000, "pore_pressure": {"value": 1.1, "unit": "sg"}, "frac_gradient": {"value": 12.0, "unit": "ppg"}}],
            "sections": [{"md_from": 0, "md_to": 3000, "depth_basis": "MD", "hole_size_in": 8.5, "casing_id_in": 8.681, "casing_shoe_md": 1800}]}
    assert abs(wb.to_sg({"value": 12.0, "unit": "ppg"}) - 12 / 8.33) < 1e-6
    assert wb.to_sg({"value": 1.1, "unit": None}) is None  # no unit -> not converted
    assert wb._level(0.02, 0.05) == "Alert" and wb._level(0.06, 0.05) == "Watch" and wb._level(0.2, 0.05) == "Normal"
    assert wb._level(0.2, None) == "No limit set" and wb._level(None, 0.05) == "Unknown"
    cid, shoe = wb._casing_above(prog, 2500)
    assert cid == 8.681 and shoe == 1800


if __name__ == "__main__":
    import inspect
    import traceback
    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                bad += 1
                print("FAIL", name)
                traceback.print_exc()
    sys.exit(1 if bad else 0)
