"""End-to-end test of /analytics/* against a throwaway Postgres (pgserver). Test fixtures only.

Usage: JWT_SECRET=x python integration_rig_analytics.py <backend_dir> <pg_data_dir>
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

backend, data_dir = sys.argv[1], sys.argv[2]
import pgserver  # noqa: E402

srv = pgserver.get_server(data_dir, cleanup_mode="stop")
os.environ["DATABASE_URL"] = srv.get_uri()
os.environ["TIMESCALE_REQUIRED"] = "false"
sys.path.insert(0, backend)
sys.path.insert(0, os.path.join(backend, "tests"))

from sqlalchemy import text  # noqa: E402
from database import Base, SessionLocal, engine, ensure_timescale_schema, ensure_well_gto_schema  # noqa: E402
from db_models import ModbusDevice, ModbusRegister, SystemPreference, Well, WellGTO  # noqa: E402

Base.metadata.create_all(bind=engine)
ensure_timescale_schema(require_extension=False)
ensure_well_gto_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from auth.router import get_current_user  # noqa: E402
import services.drilling_analytics_api as api_mod  # noqa: E402
from services.analytics_store import AnalyticsRecord, ensure_table  # noqa: E402
from services.modbus_config import runtime_field_name  # noqa: E402
from test_drilling_analytics import Rig  # noqa: E402

ensure_table()
db = SessionLocal()
with engine.begin() as c:
    c.execute(text("DELETE FROM telemetry.modbus"))
    c.execute(text("DELETE FROM analytics_records"))
    c.execute(text("DELETE FROM system_preferences WHERE key LIKE 'analytics%' OR key LIKE 'rig_analytics%'"))
    c.execute(text("DELETE FROM well_gto_sections")); c.execute(text("DELETE FROM well_gto")); c.execute(text("DELETE FROM wells"))
db.query(ModbusRegister).delete(); db.query(ModbusDevice).delete(); db.commit()

REGS = ["WOH", "WOB", "PUMP1", "PUMP2", "STROKES1", "STROKES2", "STP_PRS", "TOT_STRK", "TOT_SPM", "RPM", "TORQUE", "RAP",
        "TONG_TRQ", "LEL_SS", "LEL_BN", "H2S_SS", "H2S_BN", "TANK_1", "TANK_2", "TANK_3", "TRIP_TNK", "FLOW_IN", "FLOW_OUT",
        "GAIN_LSS", "DEPTH", "BITDEPTH", "ROP", "ACTIVITY", "SLIPS_STAT", "TOTAL_VOL", "BH"]
dev = ModbusDevice(name="DAQ-10", device_type="daq10", ip_address="192.0.2.1")
db.add(dev); db.commit()
for i, name in enumerate(REGS):
    db.add(ModbusRegister(device_id=dev.id, field_name=name, address=i * 2, data_type="FLOAT32"))
db.commit()
src = {r.field_name: runtime_field_name(dev, r) for r in db.query(ModbusRegister).filter(ModbusRegister.device_id == dev.id).all()}

# REAL fixture history (test-only): 10 h ending now
now = time.time()
rig = Rig(depth=1200.0, dt=5.0)
for _ in range(6):
    rig.drill(28, rop_mph=25)
    rig.connection(420)
shift = now - rig.rows[-1]["t"]
key_map = {"depth": "DEPTH", "bit_depth": "BITDEPTH", "wob": "WOB", "rpm": "RPM", "spm": "TOT_SPM", "spp": "STP_PRS", "flow_in": "FLOW_IN",
           "hookload": "WOH", "tank1": "TANK_1", "tank2": "TANK_2", "tank3": "TANK_3", "trip_tank": "TRIP_TNK"}
batch = [{"time": datetime.fromtimestamp(r["t"] + shift, timezone.utc),
          "fields": json.dumps({src[reg]: r[k] for k, reg in key_map.items() if r.get(k) is not None})} for r in rig.rows]
with engine.begin() as c:
    c.execute(text("INSERT INTO telemetry.modbus (time, tags, fields) VALUES (:time, '{}'::jsonb, CAST(:fields AS jsonb))"), batch)
REAL_ROWS = len(batch)

well = Well(name="TEST-WELL-A", api_number="TEST-A", operator="Test", status="active", rig_id="RIG-T1")
db.add(well); db.commit()
WREF = f"well:{well.id}"

app = FastAPI()
app.include_router(api_mod.router)
USER = {"role": "admin"}


class U:
    @property
    def role(self):
        return USER["role"]
    username = "tester"


app.dependency_overrides[get_current_user] = lambda: U()
cl = TestClient(app)
ok = lambda r, code=200: (r.status_code == code) or sys.exit(f"HTTP {r.status_code} != {code}: {r.text[:400]}")  # noqa: E731
step = lambda msg: print(f"  ✓ {msg}")  # noqa: E731

print("1. Demo mode is the persisted default and fully isolated")
r = cl.get("/analytics/source"); ok(r); s = r.json()
assert s["source"]["mode"] == "demo" and s["source"]["simulated"] and s["wells"][0]["simulated"]
pref = json.loads(db.query(SystemPreference).filter(SystemPreference.key == "analytics_data_mode").first().value)
assert pref["mode"] == "demo" and pref["persisted"]
step("default demo mode stored in system_preferences")
r = cl.get("/analytics/drilling", params={"range": "-6h"}); ok(r); d = r.json()
assert d["source"]["label"] == "DEMO MODE - SIMULATED DATA" and d["tag_sources"]["depth"] == ["SIMULATED"]
assert d["well"].startswith("demo:") and d["programme_revision"]["source"] == "demo"
assert d["rop"]["footage_m"] is not None and len(d["series"]["t"]) > 100
step(f"demo analytics computed through the real engine ({d['compute_ms']} ms, footage {d['rop']['footage_m']} m)")
assert d["drillstring"]["available"] and d["wellbore"]["available"], (d["drillstring"].get("reason"), d["wellbore"].get("reason"))
for view in ("today", "shift"):
    pr = cl.get("/analytics/performance", params={"view": view}); ok(pr); p = pr.json()
    assert p["available"], p.get("reason")
    assert abs(sum(x["s"] for x in p["kpi"]["distribution"]) - p["kpi"]["span_s"]) <= 2, "time categories must reconcile"
    assert p["source"]["simulated"] and p["timezone"] == "Asia/Kolkata"
step(f"rig performance (today/shift) computed; rig efficiency {p['kpi']['rig_efficiency_pct']}%, categories reconcile")
pr = cl.get("/analytics/predictive", params={"range": "-6h"}); ok(pr); p = pr.json()
assert p["available"], p.get("reason")
assert p["simulated"] and p["offsets"]["count"] == 3 and all(w["simulated"] for w in p["offsets"]["wells"])
assert p["optimisation"]["confidence"] is None and p["stuck"]["status"].startswith("INDICATOR")
ok(cl.post("/analytics/offsets/import", json={"name": "x", "csv": "md,rop\n1,2"}), 409)
step(f"predictive (demo): {len(p['anomaly']['events'])} anomaly event(s), simulated offsets only, real offset import refused in demo")
hr = cl.get("/analytics/health", params={"range": "-24h"}); ok(hr); hh = hr.json()
assert hh["available"], hh.get("reason")
cnt = hh["counts"]
assert sum(cnt.values()) == hh["total_physical"] and cnt["Offline"] >= 1
if cnt["Offline"] == hh["total_physical"]:   # the simulator is inside one of its data-gap (disconnection) scenarios right now
    assert all(x["communication"] in ("Stale", "No data") for x in hh["sensors"])
else:
    assert cnt["Faulty"] >= 1 and cnt["Warning"] >= 1 and cnt["Healthy"] >= 1
assert any(m["synthetic"] for m in hh["models"]) and hh["truth_label"].startswith("SYNTHETIC")
ex = cl.get("/analytics/health/export.csv", params={"range": "-24h", "part": "sensors"}); ok(ex)
assert ex.text.startswith("# DEMO MODE - SIMULATED DATA") and "SIMULATED_" in ex.headers.get("content-disposition", "")
ok(cl.post("/analytics/records", json={"kind": "calibration", "event_time": time.time(), "payload": {"tag": "HookLoad", "result": "Pass", "interval_days": 90}}))
ok(cl.post("/analytics/records", json={"kind": "calibration", "event_time": time.time(), "payload": {"result": "Pass"}}), 400)
step(f"analytics health (demo): {cnt} reconcile with {hh['total_physical']} sensors; synthetic labels flagged; export labelled; calibration is a record")
wr = cl.get("/analytics/wellbore", params={"range": "-6h"}); ok(wr); w = wr.json()
assert w["available"], w.get("reason")
assert w["simulated"] and w["status_note"].startswith("SIMULATED EXAMPLE") and w["inputs"]["ppfg"]["kind"] == "approved" and w["inputs"]["ppfg"]["simulated"]
assert all(v is None or 0 <= v <= 100 for v in w["risk"]["scores"].values()) and "Not a probability" in w["risk"]["method"]
assert w["risk"]["matrix"]["available"] and "SAMPLE" in w["risk"]["matrix"]["reference"] and w["inputs"]["flow_cal"]
for part in ("series", "profile", "risk"):
    ex = cl.get("/analytics/wellbore/export.csv", params={"range": "-6h", "part": part}); ok(ex)
    assert ex.text.startswith("# DEMO MODE - SIMULATED DATA") and "SIMULATED_" in ex.headers["content-disposition"]
ok(cl.post("/analytics/records", json={"kind": "ppfg", "event_time": time.time(), "payload": {"points": [{"md": 0, "pp_sg": 1.0, "fg_sg": 1.5}, {"md": 900, "pp_sg": 1.1, "fg_sg": 1.6}], "source": "x"}}), 400)
ok(cl.post("/analytics/records", json={"kind": "fit", "event_time": time.time(), "payload": {"test_type": "LOT", "emw_sg": 1.6}}), 400)
ok(cl.post("/analytics/records", json={"kind": "psd", "event_time": time.time(), "md": 900, "payload": {"bins": [{"size_um": 75, "pct": 10}, {"size_um": 150, "pct": 40}, {"size_um": 425, "pct": 50}]}}))
step(f"wellbore intelligence (demo): status {w['balance']['status']}, scores {w['risk']['scores']} (indicator, not probability); exports labelled; PP/FG and LOT records validated")
dp = cl.get("/analytics/drilling-performance", params={"range": "-6h"}); ok(dp); dp = dp.json()
assert dp["available"], dp.get("reason")
assert dp["simulated"] and dp["status_note"].startswith("SIMULATED EXAMPLE") and dp["bit"]["runs"] and dp["dysfunction"]["simulated"]
assert dp["dysfunction"]["score"] is None or 0 <= dp["dysfunction"]["score"] <= 100
for part in ("series", "dysfunction", "bit"):
    ex = cl.get("/analytics/drilling-performance/export.csv", params={"range": "-6h", "part": part}); ok(ex)
    assert ex.text.startswith("# DEMO MODE - SIMULATED DATA") and "SIMULATED_" in ex.headers["content-disposition"]
step(f"drilling performance (demo): on-bottom ROP {dp['current']['rop_on_bottom_period']} m/hr, {len(dp['bit']['runs'])} bit run(s), simulated high-rate stream; exports labelled")
ov = cl.get("/analytics/overview", params={"range": "-2h"}); ok(ov); ov = ov.json()
assert ov["available"], ov.get("reason")
assert ov["simulated"] and len(ov["strip"]) == 10 and ov["activity"]["reconciles"] and ov["summary"]["label"] == "Last 2 hours"
assert all("WOB" not in a["advisory"] for a in ov["advisory"])
step(f"overview (demo): state {ov['state']['label']}, {ov['summary']['meters']} m, activity reconciles, {ov['index']['ok']}/{ov['index']['of']} checks within limits")
wm_ = cl.get("/analytics/well-management"); ok(wm_); wm_ = wm_.json()
assert wm_["surveys"]["stations"] and all(x["simulated"] for x in wm_["surveys"]["stations"] if "simulated" in x)
assert wm_["casing"]["installed"] and wm_["casing"]["installed"][0]["simulated"] and wm_["rig_equipment"]["surface_lines"]
assert any(b["approval"] == "draft" for b in wm_["benchmarks"]) and wm_["readiness"] and wm_["schedule"]
assert any(m["rheology_source"] == "measured Fann 600/300" for m in wm_["mud"])
sh = cl.get("/analytics/sheets", params={"range": "-24h"}); ok(sh); sh = sh.json()
assert sh["available"], sh.get("reason")
assert sh["stand_sheet"]["stands"] and sh["source"]["simulated"]
for part in ("stands", "trips", "flowback"):
    ex = cl.get("/analytics/sheets/export.csv", params={"range": "-24h", "part": part}); ok(ex)
    assert ex.text.startswith("# DEMO MODE - SIMULATED DATA")
rd = cl.get("/analytics/requirements/detail", params={"scope": "real"}); ok(rd); rd = rd.json()
assert rd["simulated"] is False and rd["active_mode"] == "demo" and rd["features"] and rd["enter_first"]
rdc = cl.get("/analytics/requirements/detail", params={"scope": "current"}).json()
assert rdc["simulated"] is True and any(f["status"].startswith("Enabled") for f in rdc["features"])
assert cl.get("/analytics/source").json()["source"]["mode"] == "demo"            # evaluating real scope never changes the mode
ok(cl.get("/analytics/templates/survey.csv"))
pc = cl.post("/analytics/records/parse-csv", json={"kind": "survey", "text": "md_m,inc_deg,azi_deg,north_ref,source,revision,tool\n1200,12.5,200,Grid,MWD,1,\n1230,200,5,Grid,MWD,1,"}); ok(pc)
assert pc.json()["ok"] == 1 and pc.json()["total"] == 2
step(f"well management (demo): {len(wm_['surveys']['stations'])} surveys, {len(wm_['casing']['installed'])} installed casing, readiness {len(wm_['readiness'])} items; "
     f"sheets: {len(sh['stand_sheet']['stands'])} stands, {len(sh['trip_sheet']['trips'])} trips, {len(sh['flowback']['events'])} pump stops")
ok(cl.get("/analytics/drilling", params={"range": "-6h", "well": WREF}), 409)
step("real well rejected while in demo mode (409, no mixing)")
with engine.connect() as c:
    assert c.execute(text("SELECT count(*) FROM telemetry.modbus")).scalar() == REAL_ROWS
step("no simulated rows written to telemetry")

print("2. Demo configuration and records stay in demo scope")
ok(cl.put("/analytics/config", json={"connection_target_min": 4.5}))
r = cl.post("/analytics/records", json={"kind": "event", "event_time": now - 600, "md": 1500, "payload": {"category": "NPT", "reason": "Test NPT", "text": "demo entry"}}); ok(r)
demo_rec = r.json()["id"]
assert db.query(AnalyticsRecord).filter(AnalyticsRecord.id == demo_rec).first().scope == "demo"
csv_demo = cl.get("/analytics/drilling/export.csv", params={"range": "-1h"}); ok(csv_demo)
assert csv_demo.text.startswith("# SIMULATED DATA") and "SIMULATED_DEMO_" in csv_demo.headers["content-disposition"]
rep = cl.get("/analytics/report.csv", params={"range": "-6h"}); ok(rep)
assert rep.text.startswith("# SIMULATED DATA")
step("demo CSV and report labelled SIMULATED in content and file name")

print("3. Mode change needs admin + explicit confirmation; persists; never automatic")
USER["role"] = "viewer"; ok(cl.put("/analytics/source", json={"mode": "real", "confirm": True}), 403)
USER["role"] = "admin"; ok(cl.put("/analytics/source", json={"mode": "real"}), 400)
# simulate 'PLC reconnect': fresh live telemetry arrives - mode must stay demo
with engine.begin() as c:
    c.execute(text("INSERT INTO telemetry.modbus (time, tags, fields) VALUES (now(), '{}'::jsonb, CAST(:f AS jsonb))"), {"f": json.dumps({src["DEPTH"]: 1400.0})})
assert cl.get("/analytics/source").json()["source"]["mode"] == "demo"
step("new live samples do not switch the mode")
ok(cl.put("/analytics/source", json={"mode": "real", "confirm": True}))
db2 = SessionLocal(); assert json.loads(db2.query(SystemPreference).filter(SystemPreference.key == "analytics_data_mode").first().value)["mode"] == "real"; db2.close()
step("exit to real data persisted (survives restart)")

print("4. Real mode reads only the historian; demo entries invisible")
r = cl.get("/analytics/drilling", params={"range": "-12h"}); ok(r); d = r.json()
assert not d["source"]["simulated"] and d["well"] == WREF and d["connections"]["count"] >= 5
assert all(x["scope"] == "real" for x in d["records"]) and not d["npt_events"]
assert d["config_revision"] is None  # demo config did not leak
assert d["programme_revision"] is None and d["section_comparison"] == []
p = cl.get("/analytics/performance", params={"view": "today"}).json()
assert not p["source"]["simulated"] and p["npt"]["count"] == 0 and p["ilt_reason"]  # no demo NPT, no demo targets
step("real rig performance: no demo NPT records or demo benchmarks")
p = cl.get("/analytics/predictive", params={"range": "-6h"}).json()
assert p["available"] and not p["simulated"] and p["offsets"]["count"] == 0 and p["offsets"]["best"] is None
csv_off = "md,rop,wob,rpm,hole_in\n" + "\n".join(f"{1000 + 25 * k},{20 + k % 3},11,100,8.5" for k in range(20))
r = cl.post("/analytics/offsets/import", json={"name": "REAL-OFF-1", "csv": csv_off}); ok(r)
p = cl.get("/analytics/predictive", params={"range": "-6h"}).json()
assert p["offsets"]["count"] == 1 and p["offsets"]["wells"][0]["simulated"] is False
step("real predictive: no invented offsets; imported offset used and stored in real scope")
hh = cl.get("/analytics/health", params={"range": "-6h"}).json()
assert hh["available"] and not hh["source"]["simulated"] and hh["truth_label"] is None
assert all(m["metrics"] is None for m in hh["models"] if m["id"] in ("opclass", "anomaly", "stuck"))
assert sum(hh["counts"].values()) == hh["total_physical"]
step(f"real analytics health: {hh['total_physical']} configured sensors, no synthetic labels, no invented metrics")
w = cl.get("/analytics/wellbore", params={"range": "-6h"}).json()
assert w["available"], w.get("reason")
assert not w["simulated"] and w["status_note"] is None and not w["source"]["simulated"]
assert w["inputs"]["flow_cal"] is None and w["current"]["flow_out_cal"] is None          # demo calibration not used
assert not w["risk"]["matrix"]["available"] and w["cleaning"]["psd"] is None                 # demo method / demo PSD record not visible
assert w["inputs"]["ppfg"] is None or not w["inputs"]["ppfg"].get("simulated")
assert w["balance"]["tone"] != "ok"                                                          # no approved margins in real config -> never "Within window"
ex = cl.get("/analytics/wellbore/export.csv", params={"range": "-6h"}); ok(ex)
assert ex.text.startswith("# REAL DATA") and "SIMULATED" not in ex.headers["content-disposition"]
step(f"real wellbore intelligence: status '{w['balance']['status']}', no demo calibration, PSD, PP/FG or risk matrix")
dp = cl.get("/analytics/drilling-performance", params={"range": "-6h"}).json()
assert dp["available"], dp.get("reason")
assert not dp["simulated"] and not dp["dysfunction"]["simulated"] and dp["dysfunction"]["spectrum"] is None
assert all(x["status"] in ("No limit set", "Unknown", "Not evaluated", "Stale") for x in dp["dysfunction"]["table"])   # no demo thresholds
assert dp["bit"] is None or all(not r["simulated"] for r in dp["bit"]["runs"])
ex = cl.get("/analytics/drilling-performance/export.csv", params={"range": "-6h"}); ok(ex)
assert ex.text.startswith("# REAL DATA")
ov = cl.get("/analytics/overview", params={"range": "-2h"}).json()
assert ov["available"], ov.get("reason")
assert not ov["simulated"] and ov["activity"]["reconciles"]
step(f"real overview: state {ov['state']['label']}, stale={ov['stale']}, no demo targets")
ok(cl.post("/analytics/records", json={"kind": "casing", "event_time": now - 3600, "md": 300, "payload": {"name": "bad", "od_in": 9.0, "id_in": 9.5, "status": "installed"}}), 400)
ok(cl.post("/analytics/records", json={"kind": "benchmark", "event_time": now - 3600, "payload": {"metric": "connection_s", "value": 300, "approval": "approved"}}), 400)
ok(cl.post("/analytics/records", json={"kind": "casing", "event_time": now - 3600, "md": 300, "payload": {"name": "13 3/8 surface", "od_in": 13.375, "id_in": 12.415, "status": "installed", "top_md": 0}}))
ok(cl.post("/analytics/records", json={"kind": "benchmark", "event_time": now - 3600, "payload": {"metric": "connection_s", "value": 300, "approval": "approved", "hole": "any", "source": "test"}}))
wm_ = cl.get("/analytics/well-management").json()
assert [c["shoe_md"] for c in wm_["casing"]["installed"]] == [300.0] and not wm_["casing"]["installed"][0]["simulated"]
assert all(not b.get("simulated") for b in wm_["benchmarks"]) and len(wm_["benchmarks"]) == 1
assert not any(x.get("simulated") for x in wm_["surveys"]["stations"])
sh = cl.get("/analytics/sheets", params={"range": "-6h"}).json()
assert not sh["source"]["simulated"]
assert not sh.get("available") or sh["trip_sheet"]["pipe_fill"] is None       # no demo assumption in real config
OLD = {"start": "2020-01-01T00:00:00Z", "stop": "2020-01-01T06:00:00Z"}     # a real period with no samples
for path in ("/analytics/wellbore", "/analytics/drilling-performance", "/analytics/predictive"):
    nd = cl.get(path, params=OLD); ok(nd); nd = nd.json()
    assert nd["available"] and nd["no_data"]["reason"].startswith("No samples") and not nd["source"]["simulated"], path
    assert nd["latest_t"] is None and "SIMULAT" not in json.dumps(nd).upper().replace('"SIMULATED": FALSE', ""), path
dnd = cl.get("/analytics/drilling", params=OLD).json()
assert dnd.get("no_data") and dnd["drillstring"]["available"] and not dnd["source"]["simulated"]
ond = cl.get("/analytics/overview", params=OLD).json()
assert ond["available"] is False and ond["blank"]["strip"] and all(p_["value"] is None for p_ in ond["blank"]["strip"])
step("real period without samples: pages return their layout with empty values + no-data notice (no simulated content)")
rd = cl.get("/analytics/requirements/detail", params={"scope": "real"}).json()
st_ = {i["id"]: i["status"] for i in rd["inputs"]}
assert st_["rec:casing"] == "available" and st_["rec:benchmark"] == "available" and rd["simulated"] is False
step(f"real well management: casing/benchmark validated and stored, no demo records; sheets available={sh.get('available')}")
step(f"real drilling performance: no demo bits, thresholds, waveform or spectrum; dysfunction rate check: {dp['dysfunction'].get('rate_reason') or 'ok'}"[:200])
step(f"real: {d['connections']['count']} connections, on-bottom ROP {d['rop']['on_bottom_rop_mph']} m/hr, no demo records/config")
ok(cl.post(f"/analytics/records/{demo_rec}/void", json={"reason": "x"}), 404)
step("demo record cannot be modified from real mode")
csv_real = cl.get("/analytics/drilling/export.csv", params={"range": "-1h"}).text
assert "SIMULATED" not in csv_real.split("\n", 1)[0]

print("5. Programme import -> draft -> review -> activation, with revisions")
mode_before = cl.get("/analytics/source").json()["source"]["mode"]
csv_text = ("section_name,md_from,md_to,depth_basis,hole_size_in,bit_size_in,casing_size_in,casing_shoe_md,wob_min,wob_max,wob_unit,rpm_min,rpm_max,"
            "discharge_min,discharge_max,discharge_unit,spp_min,spp_max,spp_unit\n"
            "S1,0,1000,MD,17.5,17.5,13.375,1000,5,10,t,60,90,700,800,,,,\n"
            "S2,1000,2500,MD,12.25,12.25,9.625,2500,8,14,t,80,120,,,,90,140,kg/cm2\n")
r = cl.post("/analytics/programme/import", params={"well": WREF}, files={"file": ("sections.csv", csv_text, "text/csv")}); ok(r)
draft = r.json()
assert draft["status"] == "draft" and any("without a unit" in i["message"] for i in draft["issues"])
assert cl.get("/analytics/source").json()["source"]["mode"] == mode_before
step("CSV imported as draft; missing discharge unit flagged; mode unchanged")
r = cl.post("/analytics/programme/import", params={"well": WREF}, files={"file": ("gto.pdf", b"%PDF-1.4 test", "application/pdf")}); ok(r)
assert r.json()["payload"]["source_document"]["sha256"] and r.json()["status"] == "draft"
step("PDF stored as source reference, values left for manual entry")
ok(cl.post(f"/analytics/programme/{draft['id']}/activate", json={"reviewed": True}), 422)
p = draft["payload"]
p["sections"][0]["discharge"]["unit"] = "gpm"
p["identity"].update(well_name="TEST-WELL-A", timezone="Asia/Kolkata", gto_revision="R1")
ok(cl.put(f"/analytics/programme/{draft['id']}", json={"payload": p}))
ok(cl.post(f"/analytics/programme/{draft['id']}/activate", json={}), 400)
t1 = now - 5 * 3600
r = cl.post(f"/analytics/programme/{draft['id']}/activate", json={"reviewed": True, "effective_from": datetime.fromtimestamp(t1, timezone.utc).isoformat()}); ok(r)
assert r.json()["existing_gto_sync"]["synced"]
gto = db.query(WellGTO).filter(WellGTO.well_id == well.id, WellGTO.is_active.is_(True)).first()
assert gto and len(gto.sections) == 2 and not gto.targets
step("activation requires zero errors + review; existing Well GTO sections mirrored, targets untouched")
ok(cl.put(f"/analytics/programme/{draft['id']}", json={"payload": p}), 409)
r = cl.post("/analytics/programme/draft", json={"well": WREF, "copy_from": draft["id"]}); ok(r)
rev2 = r.json(); p2 = rev2["payload"]; p2["identity"]["gto_revision"] = "R2"; p2["sections"][1]["rpm"]["max"] = 130
ok(cl.put(f"/analytics/programme/{rev2['id']}", json={"payload": p2}))
t2 = now - 2 * 3600
ok(cl.post(f"/analytics/programme/{rev2['id']}/activate", json={"reviewed": True, "effective_from": datetime.fromtimestamp(t2, timezone.utc).isoformat()}))
c_old = cl.get("/analytics/context", params={"well": WREF, "at": t1 + 600, "md": 1500}).json()
c_new = cl.get("/analytics/context", params={"well": WREF, "at": t2 + 600, "md": 1500}).json()
c_none = cl.get("/analytics/context", params={"well": WREF, "at": t1 - 600, "md": 1500}).json()
assert c_old["revision"]["id"] == draft["id"] and c_old["section"]["rpm"]["max"] == 120
assert c_new["revision"]["id"] == rev2["id"] and c_new["section"]["rpm"]["max"] == 130
assert c_none["revision"] is None
assert cl.get("/analytics/context", params={"well": WREF, "md": 500}).json()["section"]["name"] == "S1"
step("revision effective at each time + section by MD (historical results reproducible)")
progs = cl.get("/analytics/programme", params={"well": WREF}).json()
statuses = {r["id"]: r["status"] for r in progs["revisions"]}
assert statuses[rev2["id"]] == "active" and statuses[draft["id"]] == "superseded" and "draft" in statuses.values()

print("6. Configuration revisions per rig, applied by time")
cfg_a = cl.put("/analytics/config", params={"rig": "rig:RIG-T1"}, json={"connection_target_min": 5}).json()["active_revision"]
time.sleep(1.1)
cfg_b = cl.put("/analytics/config", params={"rig": "rig:RIG-T1"}, json={"connection_target_min": 8}).json()["active_revision"]
past = cl.get("/analytics/drilling", params={"rig": "rig:RIG-T1", "start": datetime.fromtimestamp(now - 3600, timezone.utc).isoformat(),
                                             "stop": datetime.fromtimestamp(cfg_a["effective_from"] + 0.5, timezone.utc).isoformat()}).json()
cur = cl.get("/analytics/drilling", params={"rig": "rig:RIG-T1", "range": "-1h"}).json()
assert past["config_revision"]["revision"] == cfg_a["revision"] and past["config"]["connection_target_min"] == 5
assert cur["config_revision"]["revision"] == cfg_b["revision"] and cur["config"]["connection_target_min"] == 8
other = cl.get("/analytics/drilling", params={"rig": "rig:OTHER", "range": "-1h"}).json()
assert other["config_revision"] is None and other["config"]["connection_target_min"] is None
step("each rig has its own config; past periods use the revision in force then")

print("7. Records, roles and requirements")
USER["role"] = "operator"
ok(cl.post("/analytics/records", json={"kind": "survey", "event_time": now - 100, "md": 1300, "payload": {"inc": 3.1, "azi": 120}}))
ok(cl.post("/analytics/records", json={"kind": "survey", "event_time": now - 100, "payload": {"inc": 3.1}}), 400)
ok(cl.post(f"/analytics/programme/{rev2['id']}/activate", json={"reviewed": True}), 403)
USER["role"] = "viewer"
ok(cl.post("/analytics/records", json={"kind": "event", "event_time": now, "payload": {"category": "NPT", "text": "x"}}), 403)
ok(cl.get("/analytics/records", params={"kind": "survey"}))
USER["role"] = "admin"
req = cl.get("/analytics/requirements").json()
assert req["features"] and any(f["feature"] == "MSE" and f["status"] != "Available" for f in req["features"])
dep = next(f for f in req["features"] if f["feature"] == "Drilled footage")
assert dep["required"][0]["tags"] and dep["status"] == "Available"
step("operator adds surveys/events; viewer read-only; requirements table reflects mappings + MSE prerequisites")

print("8. Database unavailable is reported, not shown as zero")
orig = api_mod.read_rows
api_mod.read_rows = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("connection refused"))
api_mod._cache.clear()
d = cl.get("/analytics/drilling", params={"range": "-15m"}).json()
assert d["db_ok"] is False and "connection refused" in d["db_error"] and d["rop"] is None and d["current"] is None
api_mod.read_rows = orig
step("db_ok=false with reason; no KPI values fabricated")

print("9. Back to demo; demo timeline unchanged")
ep_before = pref["demo_epoch"]
ok(cl.put("/analytics/source", json={"mode": "demo", "confirm": True}))
assert cl.get("/analytics/source").json()["demo_epoch"] == ep_before
d = cl.get("/analytics/drilling", params={"range": "-6h"}).json()
assert d["source"]["simulated"] and any(x.get("id") == demo_rec for x in d["records"])
p = cl.get("/analytics/predictive", params={"range": "-6h"}).json()
assert all(w["simulated"] for w in p["offsets"]["wells"]) and p["offsets"]["count"] == 3
step("demo resumed with the same simulated history and its own records; real offsets not visible in demo")
print("\nINTEGRATION OK")
