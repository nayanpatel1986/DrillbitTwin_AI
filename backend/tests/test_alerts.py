"""Operational alerts (services/alerts.py): rules and lifecycle on SYNTHETIC data.
These prove the logic; they are not operational validation (that needs recorded rig data - see the validation procedure)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import alerts as al  # noqa: E402
from services import drilling_analytics as da  # noqa: E402

ALL_ON = {r["id"]: {"enabled": True} for r in al.RULES}


def cfg(**kw):
    base = {"spp_limit_psi": 3000, "hookload_limit_t": 150, "block_weight_t": 13.0, "slips_in_codes": [0], "alert_spp_rise_pct": 10,
            "alert_spp_fall_pct": 10, "alert_spp_include_drilling": 1, "alert_pit_change_m3": 2.0, "alert_pit_window_min": 10,
            "active_tanks": ["tank1", "tank2", "tank3"], "trip_speed_limit_mps": 1.2, "alert_overpull_t": 8, "alert_overpull_crit_t": 15,
            "alert_slackoff_t": 8, "trip_pipe_fill": "open", "trip_dev_watch_m3": 0.4, "trip_dev_alert_m3": 1.0, "alert_rules": ALL_ON}
    base.update(kw)
    return da.merged_config(base)


FACTS = {"mapped": None, "string_record": True, "hookload_zero": "ok"}


def row(t, **kw):
    r = {"t": t, "depth": 2000.0, "bit_depth": 2000.0, "spp": 2500.0, "spm": 120.0, "flow_in": 500.0, "hookload": 90.0, "slips": 1.0,
         "tank1": 40.0, "tank2": 30.0, "tank3": 20.0, "trip_tank": 5.0, "block": 10.0}
    r.update(kw)
    return r


def live(n_s=900, dt=0.5, t0=0.0, f=None):
    out = []
    for i in range(int(n_s / dt)):
        t = t0 + i * dt
        out.append(row(t, **(f(t) if f else {})))
    return out


def ctx_of(rows, op):
    return rows[::20], [op] * len(rows[::20])


def run(rule_id, rows, op="CIRCULATING", c=None, trips=None, records=None, facts=None, now=None, ctx=None):
    c = c or cfg()
    now = rows[-1]["t"] if now is None else now
    crow, cops = ctx if ctx else ctx_of(rows, op)
    cx = al.Context(rows, crow, cops, trips or [], records or [], c, now, facts or FACTS)
    return al.EVAL[rule_id](cx)


# ------------------------------------------------------------------ readiness / configuration path

def test_nothing_ready_without_approved_settings():
    rd = al.readiness(da.merged_config({}), {"string_record": False})
    assert all(not r["ready"] and not r["enabled"] for r in rd)
    assert any("SPP limit" in m for r in rd if r["id"] == "spp_limit" for m in r["missing"])


def test_trip_tank_in_active_set_blocks_pit_rule():
    rd = {r["id"]: r for r in al.readiness(cfg(active_tanks=["tank1", "trip_tank"]), FACTS)}
    assert not rd["pit"]["ready"] and any("trip tank" in m for m in rd["pit"]["missing"])


def test_ready_rules_run_individually():
    c = cfg(alert_overpull_t=None, alert_rules={"spp_limit": {"enabled": True}, "overpull": {"enabled": True}})
    rd = {r["id"]: r for r in al.readiness(c, FACTS)}
    assert rd["spp_limit"]["enabled"] and not rd["overpull"]["enabled"] and not rd["pit"]["enabled"]
    res = al.evaluate(al.Context(live(60), *ctx_of(live(60), "CIRCULATING"), [], [], c, 59.5, FACTS), list(rd.values()))
    assert res["overpull"]["state"] == "off" and res["spp_limit"]["state"] in ("normal", "hold")


def test_common_speed_limit_reused_for_both_directions():
    assert al.speed_limit(cfg(), "out") == (1.2, "trip_speed_limit_mps")
    assert al.speed_limit(cfg(trip_speed_limit_in_mps=0.9), "in") == (0.9, "trip_speed_limit_in_mps")


# ------------------------------------------------------------------ rules

def test_spp_limit_and_hysteresis():
    assert run("spp_limit", live(60, f=lambda t: {"spp": 3100}))["state"] == "abnormal"
    assert run("spp_limit", live(60, f=lambda t: {"spp": 2980}))["state"] == "hold"      # inside the 2 % clear band
    assert run("spp_limit", live(60, f=lambda t: {"spp": 2800}))["state"] == "normal"


def test_stale_signal_is_unavailable():
    rows = live(120, f=lambda t: {"spp": None if t > 50 else 3100})
    assert run("spp_limit", rows)["state"] == "unavailable"


def test_spp_steady_rise_and_pump_change():
    rows = live(900, f=lambda t: {"spp": 2500 if t < 800 else 2900})
    r = run("spp_steady", rows)
    assert r["state"] == "abnormal" and "rise" in r["title"]
    rows = live(900, f=lambda t: {"spm": 120 if t < 820 else 140, "spp": 2500 if t < 820 else 3000})   # pump rate raised: not judged
    assert run("spp_steady", rows)["state"] == "idle"


def test_spp_steady_drilling_needs_approval():
    rows = live(900)
    assert run("spp_steady", rows, op="DRILLING_ROTARY", c=cfg(alert_spp_include_drilling=None))["state"] == "idle"


def test_pit_gain_transfer_and_settle():
    gain = live(900, f=lambda t: {"tank1": 40 + max(0, t - 300) * 0.006})            # +3.6 m3
    r = run("pit", gain, op="DRILLING_ROTARY")
    assert r["state"] == "abnormal" and r["value"] > 2
    xfer = live(900, f=lambda t: {"tank1": 40 + max(0, t - 300) * 0.006, "trip_tank": 5 - max(0, t - 300) * 0.006})
    assert run("pit", xfer, op="DRILLING_ROTARY")["state"] == "hold"                    # explained by the opposite trip-tank change
    rec = [{"kind": "event", "event_time": 400, "payload": {"category": "Tank transfer", "duration_s": 300, "text": "mud build"}}]
    assert run("pit", gain, op="DRILLING_ROTARY", records=rec)["state"] == "idle"
    stop = live(900, f=lambda t: {"flow_in": 500 if t < 780 else 0, "tank1": 40 + max(0, t - 300) * 0.006})
    assert run("pit", stop, op="CONNECTION")["state"] == "idle"                         # settling after the pump stop
    assert run("pit", gain, op="TRIP_OUT")["state"] == "idle"


def test_trip_speed():
    rows = live(60, f=lambda t: {"bit_depth": 1500 - 1.5 * t, "depth": 2000})
    assert run("speed_out", rows, op="TRIP_OUT")["state"] == "abnormal"
    rows = live(60, f=lambda t: {"bit_depth": 1500 - 0.6 * t, "depth": 2000})
    assert run("speed_out", rows, op="TRIP_OUT")["state"] == "normal"
    rows = live(60, f=lambda t: {"bit_depth": 1500 + 1.5 * t, "depth": 2000})
    assert run("speed_in", rows, op="TRIP_IN")["state"] == "abnormal"
    assert run("speed_out", live(60), op="DRILLING_ROTARY")["state"] == "idle"


def _trip_out(stands=7, last_extra=0.0, stand_s=120):
    """Pull stands of 28 m: 60 s moving up (out of slips), 60 s in slips. Hook load trend 120 t -> lower with depth."""
    rows, t, bit = [], 0.0, 2000.0
    for k in range(stands):
        for i in range(120):        # 60 s pulling
            bit -= 28 / 120
            hl = 60 + bit * 0.02 + (last_extra if k == stands - 1 and i > 20 else 0)
            rows.append(row(t, bit_depth=bit, hookload=hl, slips=1.0, spp=0, spm=0, flow_in=0, trip_tank=5 - (t / 600)))
            t += 0.5
        for i in range(120):        # 60 s in slips
            rows.append(row(t, bit_depth=bit, hookload=13.0, slips=0.0, spp=0, spm=0, flow_in=0, trip_tank=5 - (t / 600)))
            t += 0.5
    return rows


def test_overpull_baseline_and_alert():
    rows = _trip_out(stands=8, last_extra=0)[:-120]          # end while pulling the 8th stand
    rows = rows[:len(rows) - 0]
    ctx = (rows[::20], ["TRIP_OUT"] * len(rows[::20]))
    trips = [{"direction": "TRIP_OUT", "start": 0, "end": rows[-1]["t"]}]
    assert run("overpull", rows, op="TRIP_OUT", trips=trips, ctx=ctx)["state"] in ("normal", "hold")
    rows2 = _trip_out(stands=8, last_extra=12)[:-120]
    ctx2 = (rows2[::20], ["TRIP_OUT"] * len(rows2[::20]))
    r = run("overpull", rows2, op="TRIP_OUT", trips=trips, ctx=ctx2)
    assert r["state"] == "abnormal" and r["severity"] == "warning" and 10 < r["value"] < 14


def test_overpull_baseline_building():
    rows = _trip_out(stands=3, last_extra=20)[:-120]
    ctx = (rows[::20], ["TRIP_OUT"] * len(rows[::20]))
    r = run("overpull", rows, op="TRIP_OUT", trips=[{"direction": "TRIP_OUT", "start": 0, "end": rows[-1]["t"]}], ctx=ctx)
    assert r["state"] == "idle" and "baseline building" in r["reason"]


def test_hookload_limit_needs_zero_check():
    rows = live(60, f=lambda t: {"hookload": 160})
    assert run("hookload_limit", rows, facts={**FACTS, "hookload_zero": None})["state"] == "unavailable"
    assert run("hookload_limit", rows)["state"] == "abnormal"
    z, _d = al.hookload_zero([row(i, hookload=13.5, slips=0.0) for i in range(20)], cfg())
    assert z == "ok"
    z, _d = al.hookload_zero([row(i, hookload=25.0, slips=0.0) for i in range(20)], cfg())
    assert z == "failing"


# ------------------------------------------------------------------ lifecycle

def drive(lc, seq, c=None):
    """seq: list of (t, state, extra) for rule spp_limit."""
    c = c or cfg()
    for t, state, extra in seq:
        lc.step({"spp_limit": {"state": state, "data_t": t, **extra}}, t, c, "CIRCULATING")


def test_short_spike_does_not_raise_and_sustained_does():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    drive(lc, [(0, "abnormal", {"value": 3100}), (5, "abnormal", {"value": 3100}), (6, "normal", {})])
    assert not st.events
    drive(lc, [(20, "abnormal", {"value": 3100}), (25, "abnormal", {"value": 3100}), (31, "abnormal", {"value": 3150})])
    assert len(st.events) == 1 and st.events[1]["state"] == "active" and st.events[1]["severity"] == "critical"


def test_unresolved_on_data_loss_then_clear_with_hysteresis():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    drive(lc, [(0, "abnormal", {"value": 3100}), (11, "abnormal", {"value": 3100})])
    drive(lc, [(20, "unavailable", {"reason": "stale"})])
    e = st.events[1]
    assert e["state"] == "active" and e["unresolved_since"] == 20
    drive(lc, [(30, "hold", {}), (40, "normal", {}), (60, "normal", {})])
    assert st.events[1]["state"] == "active"                  # 20 s normal < 30 s clear time
    drive(lc, [(71, "normal", {})])
    assert st.events[1]["state"] == "cleared" and st.events[1]["unresolved_since"] is None


def test_ack_keeps_open_and_escalation_reactivates():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    for t in (0, 6):
        lc.step({"overpull": {"state": "abnormal", "severity": "warning", "value": 9, "data_t": t}}, t, cfg(), "TRIP_OUT")
    st.update(1, {"state": "acknowledged", "ack_t": 7, "ack_by": "driller"})
    lc.step({"overpull": {"state": "abnormal", "severity": "warning", "value": 10, "data_t": 10}}, 10, cfg(), "TRIP_OUT")
    assert st.events[1]["state"] == "acknowledged"
    lc.step({"overpull": {"state": "abnormal", "severity": "critical", "value": 16, "data_t": 15}}, 15, cfg(), "TRIP_OUT")
    assert st.events[1]["severity"] == "critical" and st.events[1]["state"] == "active" and st.events[1]["notify"]


def test_operation_change_clears_with_reason():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    for t in (0, 6):
        lc.step({"overpull": {"state": "abnormal", "value": 9, "data_t": t}}, t, cfg(), "TRIP_OUT")
    lc.step({"overpull": {"state": "idle", "reason": "operation STATIONARY", "data_t": 10}}, 10, cfg(), "STATIONARY")
    lc.step({"overpull": {"state": "idle", "reason": "operation STATIONARY", "data_t": 26}}, 26, cfg(), "STATIONARY")
    assert st.events[1]["state"] == "cleared" and "operation changed" in st.events[1]["clear_reason"]


def test_cooldown_quiet_but_critical_bypasses():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    for t, s in ((0, "abnormal"), (6, "abnormal"), (10, "normal"), (26, "normal"), (30, "abnormal"), (36, "abnormal")):
        lc.step({"overpull": {"state": s, "severity": "warning", "value": 9, "data_t": t}}, t, cfg(), "TRIP_OUT")
    assert st.events[1]["state"] == "cleared" and st.events[2]["notify"] is False      # inside the 5 min cooldown
    for t, s in ((40, "normal"), (56, "normal"), (60, "abnormal"), (66, "abnormal")):
        lc.step({"overpull": {"state": s, "severity": "critical", "value": 16, "data_t": t}}, t, cfg(), "TRIP_OUT")
    assert st.events[3]["notify"] is True                                               # critical shows at once


def test_restart_reuses_open_event_no_duplicate():
    st = al.MemoryStore()
    drive(al.Lifecycle(st), [(0, "abnormal", {"value": 3100}), (11, "abnormal", {"value": 3100})])
    drive(al.Lifecycle(st), [(100, "abnormal", {"value": 3100}), (111, "abnormal", {"value": 3120})])   # new engine after a restart
    assert len(st.events) == 1 and st.events[1]["state"] == "active" and st.events[1]["value"] == 3120


def test_multiple_alerts_sorted_and_group_escalation():
    st = al.MemoryStore()
    lc = al.Lifecycle(st)
    for t in (0, 6):
        lc.step({"overpull": {"state": "abnormal", "severity": "warning", "value": 9, "data_t": t},
                 "triptank_out": {"state": "abnormal", "severity": "warning", "value": -0.5, "data_t": t},
                 "speed_out": {"state": "abnormal", "value": 1.4, "data_t": t}}, t, cfg(), "TRIP_OUT")
    ev = sorted(st.open_events("real").values(), key=al.sort_key)
    assert {e["rule_id"] for e in ev[:2]} == {"overpull", "triptank_out"}               # escalated to critical: hook load + trip tank
    assert all(e["severity"] == "critical" and "independent" in (e.get("escalated") or "") for e in ev[:2])
    assert ev[2]["rule_id"] == "speed_out" and ev[2]["severity"] == "warning"


def test_demo_and_real_never_mix():
    st = al.MemoryStore()
    drive(al.Lifecycle(st, "demo"), [(0, "abnormal", {"value": 3100}), (11, "abnormal", {"value": 3100})])
    assert st.open_events("real") == {} and len(st.open_events("demo")) == 1


def test_wording_never_claims_a_diagnosis():
    words = ("kick", "loss of", "pack-off", "stuck", "influx", "failure")
    texts = [r["title"] for r in al.RULES] + ["Active-pit gain (indicator)", "Active-pit loss (indicator)", "SPP rise at steady pump rate", "SPP drop at steady pump rate"]
    assert not any(w in t.lower() for t in texts for w in words)


def test_monitoring_status_counts_unavailable():
    rd = al.readiness(cfg(), FACTS)
    s = al.monitoring_status(rd, {"spp_limit": {"state": "normal"}, "pit": {"state": "idle", "reason": "trip"}})
    assert s["counts"]["unavailable"] == len(al.UNAVAILABLE) and s["counts"]["on"] == 1 and s["counts"]["suspended"] == 1


def test_trip_tank_fill_short_of_displacement():
    rows = _trip_out(stands=8)
    per_stand = 0.02                                        # trip tank gives 0.02 m3 per stand: less than the steel displacement
    for r in rows:
        r["trip_tank"] = 5 - per_stand * (r["t"] / 120.0)
    recs = [{"kind": "equipment", "event_time": -10, "payload": {"bit_size_in": 8.5, "dp_od_in": 5.0, "dp_id_in": 4.276}}]
    trips = [{"direction": "TRIP_OUT", "start": 0, "end": rows[-1]["t"]}]
    r = run("triptank_out", rows, op="TRIP_OUT", trips=trips, records=recs, ctx=(rows, ["TRIP_OUT"] * len(rows)))
    assert r["state"] == "abnormal" and "short" in r["ref"]
    assert r["evidence"]["stands"] and r["evidence"]["settings"]["pipe_fill"] == "open"
    ok = _trip_out(stands=8)
    for x in ok:
        x["trip_tank"] = 5 - 0.0954 * (x["t"] / 120.0)      # matches open-end displacement of 5 in x 4.276 in pipe, 28 m stands
    r2 = run("triptank_out", ok, op="TRIP_OUT", trips=trips, records=recs, ctx=(ok, ["TRIP_OUT"] * len(ok)))
    assert r2["state"] in ("normal", "hold")
