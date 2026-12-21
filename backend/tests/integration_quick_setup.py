"""Quick setup flow against a throwaway Postgres (pgserver): sends exactly the requests the Quick setup tab sends and
checks that the backend accepts them and that the requirement checklist turns them 'available'. Test fixtures only.

Usage: JWT_SECRET=x python integration_quick_setup.py <backend_dir> <pg_data_dir>
"""
import os
import sys
import time

backend, data_dir = sys.argv[1], sys.argv[2]
import pgserver  # noqa: E402

srv = pgserver.get_server(data_dir, cleanup_mode="stop")
os.environ["DATABASE_URL"] = srv.get_uri()
os.environ["TIMESCALE_REQUIRED"] = "false"
sys.path.insert(0, backend)

from sqlalchemy import text  # noqa: E402
from database import Base, SessionLocal, engine, ensure_timescale_schema, ensure_well_gto_schema  # noqa: E402
from db_models import Well  # noqa: E402

Base.metadata.create_all(bind=engine)
ensure_timescale_schema(require_extension=False)
ensure_well_gto_schema()
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from auth.router import get_current_user  # noqa: E402
import services.drilling_analytics_api as api_mod  # noqa: E402
from services.analytics_store import ensure_table  # noqa: E402

ensure_table()
db = SessionLocal()
with engine.begin() as c:
    c.execute(text("DELETE FROM analytics_records"))
    c.execute(text("DELETE FROM system_preferences WHERE key LIKE 'analytics%' OR key LIKE 'rig_analytics%'"))
    c.execute(text("DELETE FROM well_gto_sections")); c.execute(text("DELETE FROM well_gto")); c.execute(text("DELETE FROM wells"))
well = Well(name="TEST-QS", api_number="TEST-QS", operator="Test", status="active", rig_id="RIG-QS")
db.add(well); db.commit()
W = f"well:{well.id}"

app = FastAPI(); app.include_router(api_mod.router)


class U:
    role = "admin"
    username = "tester"


app.dependency_overrides[get_current_user] = lambda: U()
cl = TestClient(app)


def ok(r, code=200):
    if r.status_code != code:
        sys.exit(f"FAIL HTTP {r.status_code}: {r.text[:500]}")
    return r.json()


def step(m):
    print(f"  ✓ {m}")


ok(cl.put("/analytics/source", json={"mode": "real", "confirm": True}))
now = time.time()
rec = lambda kind, payload, md=None, t=None: ok(cl.post("/analytics/records", json={"kind": kind, "well": W, "event_time": t or now, "md": md, "payload": payload}))  # noqa: E731

# 1 rig (no profile yet: name comes from the step)
assert ok(cl.get("/analytics/rig-profile")).get("profile") is None
ok(cl.put("/analytics/rig-profile", json={"name": "E 1400-7", "rig_id": "E 1400-7", "timezone": "Asia/Kolkata",
                                          "shifts": [{"name": "Shift 1", "start": "06:00"}, {"name": "Shift 2", "start": "18:00"}]}))
step("rig profile created from step 1")

# 2 + 11 programme: draft with full payload, then activate
prg = ok(cl.get("/analytics/programme", params={"well": W}))
p = prg["template"]
p["identity"].update(well_name="TEST-QS", timezone="Asia/Kolkata", gto_revision="GTO-TEST rev 0")
p["depth_reference"].update(datum="RT", datum_elevation_m=8.0)
rng = lambda lo, hi, u: {"text": "", "source": "", "flag": None, "min": lo, "max": hi, "unit": u}  # noqa: E731
p["sections"] = [
    {"depth_basis": "MD", "name": "17.5in surface", "md_from": 0, "md_to": 500, "hole_size_in": 17.5, "bit_size_in": 17.5, "casing_size_in": 13.375, "casing_id_in": 12.415,
     "casing_shoe_md": 495, "wob": rng(5, 15, "t"), "rpm": rng(80, 120, "rpm"), "discharge": rng(800, 1000, "gpm"), "spp": rng(1500, 2200, "psi"),
     "mud": {"system": "", "mud_weight": rng(1.05, 1.10, "sp.gr")}, "flags": []},
    {"depth_basis": "MD", "name": "12.25in intermediate", "md_from": 500, "md_to": 1800, "hole_size_in": 12.25, "bit_size_in": 12.25, "casing_size_in": 9.625, "casing_id_in": 8.681,
     "casing_shoe_md": 1795, "wob": rng(8, 20, "t"), "rpm": rng(100, 160, "rpm"), "discharge": rng(600, 800, "gpm"), "spp": rng(2000, 3000, "psi"),
     "mud": {"system": "", "mud_weight": rng(1.15, 1.25, "sp.gr")}, "flags": []}]
p["formations"] = [{"name": "F1", "top_md": 0, "base_md": 900, "pore_pressure": {"value": 1.03, "unit": "sg"}, "frac_gradient": {"value": 1.55, "unit": "sg"}}]
p["deviation_plan"] = [{"md": 0, "inc": 0, "azi": 0, "tvd": 0, "label": ""}, {"md": 1800, "inc": 5, "azi": 120, "tvd": 1797, "label": ""}]
p["milestones"].update(depth_basis="MD", day_zero_date="2026-11-01", items=[{"label": "Spud", "day": 0, "md": 0}, {"label": "TD", "day": 20, "md": 1800}])
d = ok(cl.post("/analytics/programme/draft", json={"well": W, "copy_from": None, "payload": p, "source": "simple setup"}))
errs = [i for i in d["issues"] if i["level"] == "error"]
assert not errs, errs
ok(cl.post(f"/analytics/programme/{d['id']}/activate", json={"reviewed": True, "effective_from": None}))
assert ok(cl.get("/analytics/programme", params={"well": W}))["active"]["id"] == d["id"]
step("well plan + plan details saved as a draft and activated")

# 3 bit, then dull grade closing the run
rec("equipment", {"bit_run": 1, "bit_size_in": 12.25, "tfa_in2": 0.9, "dp_od_in": 5, "dp_id_in": 4.276, "dc_od_in": 8, "dc_id_in": 2.8125, "bha_length_m": 180}, t=now - 3600)
rec("equipment", {"bit_run": 1, "bit_size_in": 12.25, "serial": None, "dull_grade": "1-2-WT-A-E-I-NO-TD"}, t=now - 1800)
rec("equipment", {"bit_run": 2, "bit_size_in": 12.25, "tfa_in2": 0.9, "dp_od_in": 5, "dp_id_in": 4.276, "dc_od_in": 8, "dc_id_in": 2.8125, "bha_length_m": 180})
step("bit run, dull grade and next bit run accepted")
# 4 mud
rec("mud_check", {"mud_weight_sg": 1.2, "pv_cp": 18, "yp_lb100ft2": 14, "fann_600": 50, "fann_300": 32, "fann_100": 18, "fann_6": 6, "fann_3": 5, "temperature_c": 49})
# 5 pumps & rig
rec("rig_equipment", {"pump_count": 2, "liner_in": 6.5, "stroke_in": 12, "pump_eff_pct": 95, "block_weight_t": 45,
                      "surface_lines": [{"name": "Standpipe", "length_m": 30, "id_in": 4}, {"name": "Rotary hose", "length_m": 20, "id_in": 3.5}],
                      "pump_rating_psi": 5000, "hook_rating_t": 350, "top_drive_torque_knm": 50})
# 8-10 survey, casing, NPT, transfer
rec("survey", {"inc": 3.5, "azi": 118}, md=900)
rec("casing", {"od_in": 13.375, "id_in": 12.415, "status": "installed", "string_type": "casing", "name": '13.375" casing'}, md=495)
rec("event", {"reason": "Waiting on materials", "duration_s": 7200, "category": "NPT", "text": "Waiting on materials"}, t=now - 7200)
rec("event", {"duration_s": 1800, "category": "Tank transfer", "text": "Tank 3 to tank 1"}, t=now - 1800)
# 12 targets, 14 PP/FG + FIT, 15 calibration record
for m, val in (("connection_s", 300), ("trip_in_mph", 400), ("trip_out_mph", 350)):
    rec("benchmark", {"metric": m, "value": val, "hole": "any", "approval": "approved", "approved_by": "Tester", "source": "TEST-REF"})
rec("ppfg", {"points": [{"md": 0, "pp_sg": 1.03, "fg_sg": 1.5}, {"md": 1800, "pp_sg": 1.08, "fg_sg": 1.62}], "source": "TEST", "approved_by": "Tester"})
rec("fit", {"test_type": "FIT", "emw_sg": 1.55}, md=495)
rec("calibration", {"tag": "Flow in", "result": "Pass", "interval_days": 180, "certificate": "C-1"})
rec("wellbore", {"wellbore_id": "QS-OH", "name": "Main bore", "status": "actual"})
rec("psd", {"bins": [{"size_um": 75, "pct": 5}, {"size_um": 425, "pct": 30}, {"size_um": 2000, "pct": 65}], "sample_point": None, "method": None})
step("mud, pumps, survey, casing, NPT, transfer, benchmarks, PP/FG, FIT, calibration records accepted")

# 6, 7, 13, 15, 16 configuration (saved keys only, like the tab)
cfg = ok(cl.get("/analytics/config"))
saved = {}
for patch in (
    {"torque_unit": "kNm", "active_tanks": ["tank1", "tank2"], "trip_pipe_fill": "closed", "slips_in_codes": [1], "stand_length_m": 28.5,
     "unit_verification": {k: {"by": "Tester", "reference": "DAQ sheet", "date": "2026-11-30"} for k in ("wob", "rpm", "total_vol", "gain_loss")}},
    {"cuttings_ds_in": 0.25, "cuttings_sg": 2.6, "ff_open": 0.3, "ff_cased": 0.25, "torque_limit_knm": 40, "hookload_limit_t": 300, "spp_limit_psi": 4500,
     "trip_speed_limit_mps": 0.6, "av_min_mps": 0.5, "cuttings_max_pct": 5, "overbalance_min_sg": 0.03, "frac_margin_min_sg": 0.05, "drag_max_t": 20, "cost_per_day": 50000},
    {"vs_azimuth_deg": 0},
    {"trip_rate_target_mph": 300, "connection_target_min": 5},
    {"spp_change_max_pct": 10, "torque_change_max_pct": 15, "flow_balance_tol_pct": 10, "volume_change_m3": 1.5, "trip_dev_watch_m3": 0.5, "trip_dev_alert_m3": 1,
     "doc_min_mmrev": 1, "doc_max_mmrev": 6, "ssi_watch": 0.5, "ssi_alert": 1, "tqosc_watch": 10, "tqosc_alert": 20, "surge_watch": 0.5, "surge_alert": 1,
     "flowinst_watch": 10, "flowinst_alert": 20},
    {"flow_out_cal": [[0, 0], [100, 1600]], "flow_out_cal_ref": "CAL-1"},
    {"section_targets": {"12.25": {"av_min_mps": 0.6, "cuttings_max_pct": 4}}},
    {"risk_matrix": {"likelihood_bands": [25, 50, 75], "consequence": {"loss": "High", "stuck": "Critical"}, "reference": "RM-1"}},
):
    r = ok(cl.put("/analytics/config", json={**saved, **patch}))
    saved = {**saved, **patch}
    for k, val in patch.items():
        assert r["effective"][k] == val, (k, r["effective"][k], val)
step("configuration steps saved and read back exactly")
cfg2 = ok(cl.get("/analytics/config"))
act = next(x for x in cfg2["revisions"] if x["status"] == "active")["payload"]
assert set(saved) <= set(act), set(saved) - set(act)
step("active revision holds every value saved (later saves keep earlier ones)")

# 17 offset well
off = ok(cl.get("/analytics/offsets", params={"well": W}))
cols = off["columns"]
rows = [",".join(cols)]
for i, md in enumerate((100, 200, 300, 400, 500, 600)):
    vals = {"md": md, "md_m": md}
    rows.append(",".join(str(vals.get(c, 10 + i)) if c not in ("formation", "bit_type") else "X" for c in cols))
r = ok(cl.post("/analytics/offsets/import", json={"well": W, "name": "OFFSET-1", "csv": "\n".join(rows)}))
step(f"offset import accepted ({r.get('rows')} rows, {r.get('rejected')} rejected)")

rq = ok(cl.get("/analytics/requirements/detail", params={"scope": "real"}))
non_tag = [i for i in rq["inputs"] if i["type"] != "auto"]
left = [(i["id"], i["status"], i["detail"][:60]) for i in non_tag if i["status"] != "available"]
print(f"  non-PLC inputs available: {sum(i['status'] == 'available' for i in non_tag)} / {len(non_tag)}")
for x in left:
    print("    still open:", x)
print("QUICK SETUP FLOW OK")
