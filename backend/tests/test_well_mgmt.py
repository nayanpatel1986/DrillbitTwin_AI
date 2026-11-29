"""Unit tests for services/well_mgmt.py and its integration into hydraulics / wellbore. Run: python tests/test_well_mgmt.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import hydraulics as hy  # noqa: E402
from services import well_mgmt as wm  # noqa: E402
from services import wellbore as wbm  # noqa: E402

S = lambda md, inc, azi, t=0, **p: {"kind": "survey", "md": md, "event_time": t, "payload": {"inc": inc, "azi": azi, **p}}  # noqa: E731


def test_survey_min_curvature_known_cases():
    # straight 30 deg tangent from surface at azimuth 90: TVD = MD cos30, E = MD sin30, N = 0, DLS ~ 0 after the first station
    st = wm.survey_table([S(0, 30, 90, north_ref="Grid"), S(1000, 30, 90, north_ref="Grid")], vs_azimuth_deg=90)
    r = st["stations"][-1]
    assert abs(r["tvd"] - 1000 * math.cos(math.radians(30))) < 0.01 and abs(r["ew"] - 500) < 0.01 and abs(r["ns"]) < 0.01
    assert abs(r["vs"] - 500) < 0.01 and r["dls"] == 0
    # build 0 -> 30 deg over 300 m: DLS 3 deg/30 m
    b = wm.survey_table([S(0, 0, 0, north_ref="True"), S(300, 30, 0, north_ref="True")])
    assert abs(b["stations"][-1]["dls"] - 3.0) < 1e-6
    # arc length check: TVD = R sin(I), R = 300 / rad(30)
    R = 300 / math.radians(30)
    assert abs(b["stations"][-1]["tvd"] - R * math.sin(math.radians(30))) < 0.01


def test_survey_validation_and_revision():
    st = wm.survey_table([S(500, 10, 45, 1), S(500, 12, 45, 2), S(600, 200, 45, 3), S(700, 12, None, 4)])
    assert len(st["stations"]) == 1 and st["stations"][0]["inc"] == 12          # re-entered station: latest wins; invalid excluded
    texts = " ".join(i["text"] for i in st["issues"])
    assert "re-entered" in texts and "out of range" in texts and "required" in texts and "North reference" in texts
    mixed = wm.survey_table([S(100, 1, 0, north_ref="True"), S(200, 2, 0, north_ref="Grid")])
    assert any("Mixed north" in i["text"] for i in mixed["issues"])


def test_casing_validation():
    c = lambda n, od, idd, top, shoe: {"name": n, "od_in": od, "id_in": idd, "top_md": top, "shoe_md": shoe}  # noqa: E731
    assert not wm.validate_casing([c("13 3/8", 13.375, 12.415, 0, 300), c("9 5/8", 9.625, 8.681, 0, 1800)])
    errs = " ".join(e["text"] for e in wm.validate_casing([c("13 3/8", 13.375, 12.415, 0, 300), c("big", 13.0, 12.0, 0, 1800)]))
    assert "does not fit" in errs
    assert any("ID must be smaller" in e["text"] for e in wm.validate_casing([c("bad", 9.0, 9.5, 0, 100)]))
    assert any("top MD must be above" in e["text"] for e in wm.validate_casing([c("bad", 9.0, 8.0, 200, 100)]))
    assert any("below the previous shoe" in e["text"] for e in wm.validate_casing([c("a", 13.375, 12.4, 0, 300), c("liner", 7.0, 6.2, 500, 900)]))


def test_installed_casing_overrides_programme_for_hydraulics():
    prog = {"sections": [{"casing_shoe_md": 1800, "casing_id_in": 8.681, "md_from": 0, "md_to": 1800, "hole_size_in": 12.25}]}
    recs = [{"kind": "casing", "event_time": 10.0, "md": 1795.0, "payload": {"name": "9 5/8 csg", "od_in": 9.625, "id_in": 8.835, "status": "installed"}}]
    assert wbm._casing_above(prog, 2000, recs, 20.0) == (8.835, 1795.0)
    assert wbm._casing_above(prog, 2000, recs, 5.0) == (8.681, 1800)          # before the casing was run: planned
    assert wbm._casing_above(prog, 2000, [], 20.0) == (8.681, 1800)


def test_active_bit_record_after_pull_out():
    recs = [{"kind": "equipment", "event_time": 0.0, "payload": {"bit_run": 1, "serial": "A", "bit_size_in": 12.25}},
            {"kind": "equipment", "event_time": 100.0, "payload": {"bit_run": 1, "serial": "A", "dull_grade": "1-2-WT-A-X-I-NO-TD"}},
            {"kind": "equipment", "event_time": 200.0, "payload": {"bit_run": 2, "serial": "B", "bit_size_in": 8.5}}]
    assert wbm.active_bit_record(recs, 50)["payload"]["serial"] == "A"
    assert wbm.active_bit_record(recs, 150) is None                        # bit pulled: no string assumed
    assert wbm.active_bit_record(recs, 250)["payload"]["serial"] == "B"


def test_rheology_fann_and_pvyp():
    r = wm.rheology({"pv_cp": 20, "yp_lb100ft2": 15})
    assert r["source"].startswith("PV/YP") and abs(r["theta600"] - 55) < 1e-9 and r["ann_source"].startswith("pipe")
    f = wm.rheology({"fann_600": 60, "fann_300": 38, "fann_100": 20, "fann_3": 4})
    assert f["source"] == "measured Fann 600/300" and abs(f["n_pipe"] - 3.32 * math.log10(60 / 38)) < 1e-9
    assert abs(f["n_ann"] - 0.657 * math.log10(20 / 4)) < 1e-9 and f["pv_calc"] == 22.0
    assert not wm.rheology({})["available"]


def _state(**kw):
    st = {"md": 2000, "q_gpm": 500, "hole_in": 8.5, "tvd_m": 1900, "spp_psi": 2500,
          "mud": {"mud_weight_sg": 1.3, "pv_cp": 18, "yp_lb100ft2": 14},
          "string": {"dp_od_in": 5.0, "dp_id_in": 4.276, "dc_od_in": 6.5, "dc_id_in": 2.8125, "bha_length_m": 180, "tfa_in2": 0.6},
          "cuttings": {"ds_in": 0.25, "sg": 2.6}}
    st.update(kw)
    return st


def test_surface_lines_add_modelled_loss():
    a = hy.compute(_state())
    b = hy.compute(_state(surface_lines=[{"name": "standpipe", "length_m": 30, "id_in": 3.826}, {"name": "hose", "length_m": 20, "id_in": 3.0}]))
    assert a["surface_loss_psi"] is None and b["surface_loss_psi"] > 0
    assert abs(b["model_spp_psi"] - a["model_spp_psi"] - b["surface_loss_psi"]) <= 1.0
    assert b["unaccounted_psi"] < a["unaccounted_psi"]


def test_fann_annulus_changes_ecd():
    a = hy.compute(_state())
    b = hy.compute(_state(mud={"mud_weight_sg": 1.3, "fann_600": 50, "fann_300": 32, "fann_100": 18, "fann_3": 6}))
    assert b["rheology_source"] == "measured Fann 600/300" and b["ann_rheology_source"].startswith("measured Fann 100/3")
    assert b["ecd_sg"] != a["ecd_sg"]


def test_benchmarks_only_approved_and_most_specific():
    B = lambda m, v, ap="approved", hole="any", size=None, t=0: {"kind": "benchmark", "event_time": t, "payload": {"metric": m, "value": v, "approval": ap, "hole": hole, "hole_size_in": size, "source": "x"}}  # noqa: E731
    recs = [B("connection_s", 300), B("connection_s", 240, size=8.5), B("connection_s", 100, ap="draft"), B("trip_in_mph", 400, hole="cased"), B("trip_in_mph", 250, hole="open")]
    bm = wm.benchmarks_at(recs, 10)
    assert wm.pick_benchmark(bm, "connection_s", hole_in=8.5)["value"] == 240
    assert wm.pick_benchmark(bm, "connection_s", hole_in=12.25)["value"] == 300
    assert wm.pick_benchmark(bm, "trip_in_mph", cased=True)["value"] == 400 and wm.pick_benchmark(bm, "trip_in_mph", cased=False)["value"] == 250
    assert wm.pick_benchmark(bm, "trip_in_mph") is None                       # scope unknown -> no guess
    cfg = wm.apply_benchmarks({"connection_target_min": 99}, bm)
    assert cfg["connection_target_min"] == 5.0 and "benchmark record" in cfg["_benchmark_sources"]["connection_target_min"]
    assert wm.benchmarks_at(recs, -1) == {}                                   # effective dates respected


def test_rig_equipment_validation_no_zero_defaults():
    assert wm.validate_rig_equipment({"liner_in": 6.0, "stroke_in": 12, "pump_eff_pct": 95, "surface_lines": [{"length_m": 30, "id_in": 3.8}]}) == []
    errs = wm.validate_rig_equipment({"liner_in": 0, "pump_eff_pct": 120, "surface_lines": [{"length_m": None, "id_in": 3}]})
    assert len(errs) == 3


def test_cased_open_trip_benchmarks():
    B = lambda m, v, hole: {"kind": "benchmark", "event_time": 0, "payload": {"metric": m, "value": v, "approval": "approved", "hole": hole, "source": "x"}}  # noqa: E731
    cfg = wm.apply_benchmarks({}, wm.benchmarks_at([B("trip_out_mph", 400, "cased"), B("trip_out_mph", 200, "open")], 1))
    assert cfg["_trip_bm"]["out"] == {"cased": 400, "open": 200}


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
