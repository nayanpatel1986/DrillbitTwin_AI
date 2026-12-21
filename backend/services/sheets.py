"""Stand-by-stand drilling sheet, trip sheet and pump-stop flowback comparison.

All values are derived from recorded telemetry and the Well Management records. Methods:

* Stand sheet - a stand is the drilling between two detected connections. Footage is the validated hole-depth
  increase, on-bottom time is time classified as drilling, ROP = footage / on-bottom hours. Parameter adherence is
  the share of on-bottom time inside the planned programme range for that depth (planning references, not limits).
* Trip sheet - stands are detected from bit-depth movement legs (>= 60 % of the configured stand length).
  Expected displacement per stand = length x pipe cross-section of the component crossing the rotary table:
  open-end (pipe fills / drains) uses steel area pi/4 (OD^2 - ID^2); closed-end (float / wet pull) uses pi/4 OD^2.
  The assumption comes from Configure (trip_pipe_fill) and is never guessed. Measured = trip-tank change over the
  stand, with single-sample steps larger than trip_tank_step_m3 removed and flagged as refills / transfers.
  Deviation = measured - expected (POOH: fill taken by the hole; RIH: returns), shown incrementally and cumulatively.
* Flowback - each pump stop (flow in falls below flow_off after >= 60 s of pumping) is aligned at t = 0. The active
  pit change and the flow-out reading are sampled every 15 s for flowback_window_min (or until pumps restart).
  The reference envelope (P10/P50/P90 at each offset) is built only from >= flowback_min_events earlier comparable
  events (same programme section when known, flow before stop within +/-20 %). Values outside the envelope are
  indicators for review, not a diagnosis of influx or ballooning.
"""
import math
from typing import Any, Dict, List, Optional

from services import wellbore as wbm
from services.programme_schema import section_at, range_in
from services.drilling_perf import UNIT_TABLES

DRILLING = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
IN2_M2 = 0.0254 ** 2


def _r(v, d=2):
    return None if v is None else round(float(v), d)


def _pct(vals: List[float], q: float) -> Optional[float]:
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def distribution(vals: List[float], bins: int = 10) -> Optional[Dict[str, Any]]:
    v = [x for x in vals if x is not None]
    if not v:
        return None
    lo, hi = min(v), max(v)
    w = (hi - lo) / bins if hi > lo else 1.0
    h = [0] * bins
    for x in v:
        h[min(bins - 1, int((x - lo) / w))] += 1
    return {"n": len(v), "min": _r(lo), "p10": _r(_pct(v, .1)), "p50": _r(_pct(v, .5)), "p90": _r(_pct(v, .9)), "max": _r(hi),
            "hist": [{"from": _r(lo + i * w), "to": _r(lo + (i + 1) * w), "n": h[i]} for i in range(bins)]}


def _dts(rows, gap):
    out = []
    for i in range(len(rows)):
        d = rows[i + 1]["t"] - rows[i]["t"] if i + 1 < len(rows) else 0.0
        out.append(d if 0 < d <= gap else 0.0)
    return out


# ------------------------------------------------------------------ stand-by-stand drilling sheet
def stand_sheet(rows: List[Dict[str, Any]], ops: List[str], analysis: Dict[str, Any], cfg: Dict[str, Any], programme=None) -> Dict[str, Any]:
    conns = sorted((analysis.get("connections") or {}).get("items") or [], key=lambda c: c["start"])
    if not rows:
        return {"available": False, "reason": "No samples in the period.", "stands": []}
    gap = cfg.get("gap_s") or 30.0
    dts = _dts(rows, gap)
    times = [r["t"] for r in rows]
    bounds = [rows[0]["t"]] + [x for c in conns for x in (c["start"], c["end"])] + [rows[-1]["t"]]
    tgt = cfg.get("connection_target_min")
    stands = []
    i = 0
    for k in range(0, len(bounds) - 1, 2):
        a, b = bounds[k], bounds[k + 1]
        conn = conns[k // 2] if k // 2 < len(conns) else None
        while i < len(rows) and times[i] < a:
            i += 1
        j = i
        idx = []
        while j < len(rows) and times[j] <= b:
            if ops[j] in DRILLING:
                idx.append(j)
            j += 1
        if not idx:
            continue
        d0 = next((rows[x]["depth"] for x in idx if rows[x].get("depth") is not None), None)
        d1 = next((rows[x]["depth"] for x in reversed(idx) if rows[x].get("depth") is not None), None)
        footage = max(0.0, d1 - d0) if d0 is not None and d1 is not None else None
        on_s = sum(dts[x] for x in idx)
        if not footage or on_s <= 0:
            continue
        mid = (d0 + d1) / 2
        sec = section_at(programme, mid) if programme else None
        avg, adh = {}, {}
        for key, sig, tbl in (("wob", "wob", "wob"), ("rpm", "rpm", "rpm"), ("flow", "flow_in", "discharge"), ("spp", "spp", "spp"), ("torque", "torque", None)):
            pts = [(rows[x][sig], dts[x]) for x in idx if rows[x].get(sig) is not None and dts[x] > 0]
            tw = sum(w for _, w in pts)
            avg[key] = _r(sum(v * w for v, w in pts) / tw) if tw else None
            rng = range_in(sec.get(tbl), UNIT_TABLES[tbl]) if (sec and tbl) else None
            if rng and tw and (rng["min"] is not None or rng["max"] is not None):
                inside = sum(w for v, w in pts if (rng["min"] is None or v >= rng["min"]) and (rng["max"] is None or v <= rng["max"]))
                adh[key] = {"pct_in_range": _r(100 * inside / tw, 0), "min": rng["min"], "max": rng["max"]}
        slide_s = sum(dts[x] for x in idx if ops[x] == "DRILLING_SLIDE")
        row = {"n": len(stands) + 1, "start": rows[idx[0]]["t"], "end": rows[idx[-1]]["t"], "depth_from": _r(d0, 1), "depth_to": _r(d1, 1),
               "footage_m": _r(footage, 1), "on_bottom_s": _r(on_s, 0), "rop_mph": _r(footage / (on_s / 3600.0), 1), "slide_pct": _r(100 * slide_s / on_s, 0),
               "avg": avg, "adherence": adh, "section": (sec or {}).get("name"),
               "connection_s": _r(conn["duration_s"], 0) if conn else None,
               "phases": (conn or {}).get("phases"),
               "conn_excess_s": _r(max(0.0, conn["duration_s"] - tgt * 60), 0) if (conn and tgt) else None}
        bmv = cfg.get("_bm") or {}
        stand_s = rows[idx[-1]]["t"] - a if k > 0 else None          # previous connection end -> this connection start
        row["stand_s"] = _r(stand_s, 0)
        ph_ = (conn or {}).get("phases") or {}
        row["bm_excess"] = {key: _r(max(0.0, val - bmv[bk]), 0)
                            for key, val, bk in (("stand_s", stand_s, "stand_time_s"), ("pre_connection_s", ph_.get("bottom_to_slips_s"), "pre_connection_s"),
                                                 ("post_connection_s", ph_.get("slips_to_bottom_s"), "post_connection_s"))
                            if val is not None and bmv.get(bk)}
        stands.append(row)
    cs = [s["connection_s"] for s in stands if s["connection_s"] is not None]
    bm_used = {k: v for k, v in (cfg.get("_bm") or {}).items() if k in ("stand_time_s", "pre_connection_s", "post_connection_s")}
    ph = lambda key: [s["phases"][key] for s in stands if s.get("phases") and s["phases"].get(key) is not None]  # noqa: E731
    return {"available": bool(stands), "reason": None if stands else "No drilled stands in the period.", "stands": stands,
            "distributions": {"connection_s": distribution(cs), "bottom_to_slips_s": distribution(ph("bottom_to_slips_s")),
                              "in_slips_s": distribution(ph("in_slips_s")), "slips_to_bottom_s": distribution(ph("slips_to_bottom_s")),
                              "rop_mph": distribution([s["rop_mph"] for s in stands]), "on_bottom_s": distribution([s["on_bottom_s"] for s in stands])},
            "stand_time": distribution([s["stand_s"] for s in stands]), "phase_benchmarks": bm_used,
            "benchmark_connection_s": _r(tgt * 60, 0) if tgt else None, "benchmark_source": (cfg.get("_benchmark_sources") or {}).get("connection_target_min")
            or ("Thresholds › connection target" if tgt else None),
            "method": "Stand = drilling between two detected connections; footage = validated hole-depth increase; ROP = footage / on-bottom hours; "
                      "adherence = % of on-bottom time inside the planned programme range at that depth (planning reference, not a limit). "
                      "Connection excess only against an approved benchmark."}


# ------------------------------------------------------------------ trip sheet
def _pipe_at(string_rec: Optional[Dict[str, Any]], dist_from_bit: float):
    """(OD in, ID in, name) of the string component at `dist_from_bit` metres above the bit."""
    if not string_rec:
        return None
    p = string_rec.get("payload") or {}
    comps = p.get("components") if isinstance(p.get("components"), list) else None
    if comps:
        acc = 0.0
        for c in comps:
            ln = c.get("length_m") or 0.0
            if acc <= dist_from_bit < acc + ln and c.get("od_in"):
                return c.get("od_in"), c.get("id_in") or 0.0, c.get("name") or c.get("kind") or "component"
            acc += ln
    bha = p.get("bha_length_m")
    if bha is not None and dist_from_bit < bha and p.get("dc_od_in"):
        return p["dc_od_in"], p.get("dc_id_in") or 0.0, "BHA (drill collars)"
    if p.get("dp_od_in") and p.get("dp_id_in"):
        return p["dp_od_in"], p["dp_id_in"], "drill pipe"
    return None


def _legs(rows, i0, i1, cfg):
    """Moving legs of the bit between stationary periods: (start_i, end_i, distance)."""
    thr = (cfg.get("bit_move_mpm") or 3.0) / 60.0
    legs, cur = [], None
    for i in range(i0, i1):
        b0, b1 = rows[i].get("bit_depth"), rows[i + 1].get("bit_depth")
        dt = rows[i + 1]["t"] - rows[i]["t"]
        mv = b0 is not None and b1 is not None and 0 < dt <= (cfg.get("gap_s") or 30) and abs(b1 - b0) / dt > thr
        if mv:
            if cur is None:
                cur = [i, i + 1, 0.0]
            cur[1] = i + 1
            cur[2] += abs(b1 - b0)
        elif cur is not None:
            legs.append(tuple(cur))
            cur = None
    if cur is not None:
        legs.append(tuple(cur))
    return legs


def trip_sheet(rows: List[Dict[str, Any]], analysis: Dict[str, Any], cfg: Dict[str, Any], records: List[Dict[str, Any]]) -> Dict[str, Any]:
    trips = (analysis.get("trips") or {}).get("items") or []
    fill = cfg.get("trip_pipe_fill")
    step = cfg.get("trip_tank_step_m3") or 0.5
    watch, alert = cfg.get("trip_dev_watch_m3"), cfg.get("trip_dev_alert_m3")
    stand_len = cfg.get("stand_length_m") or 28.0
    has_tt = any(r.get("trip_tank") is not None for r in rows)
    transfers = [r for r in records if r.get("kind") == "event" and (r.get("payload") or {}).get("category") in TRANSFER_CATS]
    times = [r["t"] for r in rows]
    out = []
    for tr in trips:
        i0 = next((i for i in range(len(rows)) if times[i] >= tr["start"]), None)
        i1 = next((i for i in range(len(rows) - 1, -1, -1) if times[i] <= tr["end"]), None)
        if i0 is None or i1 is None or i1 <= i0:
            continue
        legs = [lg for lg in _legs(rows, i0, i1, cfg) if lg[2] >= 0.6 * stand_len]
        string_rec = wbm.active_bit_record(records, tr["start"])
        pooh = tr["direction"] != "TRIP_IN"
        stands, cum, cum_open, cum_closed = [], 0.0, 0.0, 0.0
        for k, (a, b, dist) in enumerate(legs):
            e = legs[k + 1][0] if k + 1 < len(legs) else i1
            bit_a, bit_b = rows[a].get("bit_depth"), rows[b].get("bit_depth")
            pipe = _pipe_at(string_rec, ((bit_a or 0) + (bit_b or 0)) / 2)
            exp_open = exp_closed = None
            if pipe:
                od, idd, _n = pipe
                exp_open = math.pi / 4 * (od ** 2 - idd ** 2) * IN2_M2 * dist
                exp_closed = math.pi / 4 * od ** 2 * IN2_M2 * dist
            meas, flags = None, []
            if has_tt:
                vals = [(rows[x]["t"], rows[x]["trip_tank"]) for x in range(a, e + 1) if rows[x].get("trip_tank") is not None]
                if len(vals) >= 2:
                    raw = 0.0
                    for (_t0, v0), (t1, v1) in zip(vals, vals[1:]):
                        dv = v1 - v0
                        if abs(dv) > step:
                            flags.append(f"Trip-tank step {dv:+.2f} m3 at {t1:.0f} treated as refill/transfer (excluded)")
                            continue
                        raw += dv
                    meas = -raw if pooh else raw
            if any(r.get("event_time") is not None and rows[a]["t"] <= r["event_time"] <= rows[e]["t"] for r in transfers):
                flags.append("Recorded transfer during this stand")
            exp = exp_open if fill == "open" else exp_closed if fill == "closed" else None
            dev = (meas - exp) if (meas is not None and exp is not None) else None
            if dev is not None:
                cum += dev
            if meas is not None:
                if exp_open is not None:
                    cum_open += meas - exp_open
                if exp_closed is not None:
                    cum_closed += meas - exp_closed
            level = None
            if dev is not None and (watch or alert):
                ind = -cum if pooh else cum   # POOH: less fill than calculated; RIH: more return than calculated
                level = "alert" if (alert and ind >= alert) else "watch" if (watch and ind >= watch) else None
            cyc = rows[e]["t"] - rows[a]["t"]
            bcyc = (cfg.get("_bm") or {}).get("trip_out_stand_s" if pooh else "trip_in_stand_s")
            stands.append({"cycle_s": _r(cyc, 0), "cycle_excess_s": _r(max(0.0, cyc - bcyc), 0) if bcyc else None,
                           "n": k + 1, "start": rows[a]["t"], "end": rows[e]["t"], "bit_from": _r(bit_a, 1), "bit_to": _r(bit_b, 1), "length_m": _r(dist, 2),
                           "component": pipe[2] if pipe else None, "expected_open_m3": _r(exp_open, 3), "expected_closed_m3": _r(exp_closed, 3),
                           "expected_m3": _r(exp, 3), "measured_m3": _r(meas, 3), "deviation_m3": _r(dev, 3), "cum_deviation_m3": _r(cum, 3) if dev is not None else None,
                           "flags": flags, "indicator": level})
        reason = None
        if not has_tt:
            reason = "No trip-tank signal mapped - measured volumes unavailable."
        elif not string_rec:
            reason = "No active bit/BHA record with drill-pipe OD/ID at this trip - expected displacement unavailable."
        elif fill not in ("open", "closed"):
            reason = "Pipe-fill assumption not configured (Configure › Thresholds › Trip sheet: open-end or closed-end). Both expected columns shown; no deviation computed."
        out.append({"breakdown_s": tr.get("breakdown_s"), "definitions": tr.get("definitions"), "trip_speed_mph": tr.get("trip_speed_mph"),
                    "moving_speed_mpm": tr.get("moving_speed_mpm"), "median_stand_cycle_s": tr.get("median_stand_cycle_s"),
                    "direction": tr["direction"], "start": tr["start"], "end": tr["end"], "bit_start": tr.get("bit_start"), "bit_end": tr.get("bit_end"),
                    "stands": stands, "n_stands": len(stands), "reason": reason,
                    "total_expected_m3": _r(sum(s["expected_m3"] or 0 for s in stands), 3) if fill in ("open", "closed") else None,
                    "total_measured_m3": _r(sum(s["measured_m3"] or 0 for s in stands), 3) if has_tt else None,
                    "cum_deviation_m3": _r(cum, 3) if fill in ("open", "closed") and has_tt else None,
                    "cum_deviation_open_m3": _r(cum_open, 3), "cum_deviation_closed_m3": _r(cum_closed, 3),
                    "stand_cycle_benchmark_s": (cfg.get("_bm") or {}).get("trip_out_stand_s" if pooh else "trip_in_stand_s"),
                    "max_indicator": "alert" if any(s["indicator"] == "alert" for s in stands) else "watch" if any(s["indicator"] == "watch" for s in stands) else None})
    return {"available": bool(out), "reason": None if out else "No trips detected in the period.", "trips": out, "pipe_fill": fill,
            "thresholds": {"watch_m3": watch, "alert_m3": alert, "step_m3": step},
            "method": "Expected = stand length x pipe area of the component at the rotary (open-end: steel pi/4(OD²-ID²); closed-end: pi/4 OD²). "
                      "Measured = trip-tank change over the stand (POOH: volume pumped into the hole; RIH: returns), single-sample steps above "
                      f"{step:g} m3 removed as refills/transfers. Deviation = measured - expected. Indicators compare the cumulative deviation with "
                      "the configured watch/alert volumes; they prompt a check (flow check, tank line-up), they are not a diagnosis."}


# ------------------------------------------------------------------ pump-stop flowback comparison
def _pit(row, tanks):
    vals = [row.get(t) for t in tanks]
    return sum(vals) if vals and all(v is not None for v in vals) else None


TRANSFER_CATS = ("Tank transfer", "Transfer")


def flowback(rows: List[Dict[str, Any]], ops: List[str], cfg: Dict[str, Any], programme=None, records=None) -> Dict[str, Any]:
    tanks = cfg.get("active_tanks") or []
    on, off = cfg.get("flow_on") or 50.0, cfg.get("flow_off") or 25.0
    win = (cfg.get("flowback_window_min") or 10.0) * 60
    nmin = int(cfg.get("flowback_min_events") or 5)
    step = 15.0
    if not tanks or not any(_pit(r, tanks) is not None for r in rows[:50] + rows[-50:]):
        return {"available": False, "reason": "Active pit tanks not mapped/configured - flowback volume unavailable.", "events": []}
    times = [r["t"] for r in rows]
    n = len(rows)
    events = []
    pumping_since = None
    for i in range(1, n):
        f0, f1 = rows[i - 1].get("flow_in"), rows[i].get("flow_in")
        if f0 is None or f1 is None:
            continue
        if f0 >= on and pumping_since is None:
            pumping_since = times[i - 1]
        if pumping_since is not None and f1 < off and f0 >= off:
            if times[i] - pumping_since >= 60:
                events.append(i)
            pumping_since = None
        elif f1 < off:
            pumping_since = None
    offs = [k * step for k in range(int(win / step) + 1)]
    xfer = [(r["event_time"], r["event_time"] + float((r.get("payload") or {}).get("duration_s") or 0)) for r in (records or [])
            if r.get("kind") == "event" and r.get("event_time") is not None and (r.get("payload") or {}).get("category") in TRANSFER_CATS]
    ev_out = []
    for i in events:
        t0 = times[i]
        pre = [_pit(rows[j], tanks) for j in range(max(0, i - 20), i) if t0 - 30 <= times[j] < t0]
        pre = [v for v in pre if v is not None]
        if not pre:
            continue
        base = sorted(pre)[len(pre) // 2]
        q_before = [rows[j]["flow_in"] for j in range(max(0, i - 20), i) if rows[j].get("flow_in") is not None and times[j] >= t0 - 60]
        restart = next((times[j] for j in range(i, n) if times[j] <= t0 + win and (rows[j].get("flow_in") or 0) >= on), None)
        end = restart if restart is not None else t0 + win
        vol, fo = [], []
        j = i
        for o in offs:
            if t0 + o > end or t0 + o > times[-1]:
                break
            while j + 1 < n and times[j + 1] <= t0 + o:
                j += 1
            p = _pit(rows[j], tanks)
            vol.append(None if p is None else _r(p - base, 3))
            fo.append(_r(rows[j].get("flow_out_pct"), 1))
        if len(vol) < 3:
            continue
        decay = next((offs[k] for k, v in enumerate(fo) if v is not None and v <= 5.0), None)
        contaminated = any(a <= end and b >= t0 - 30 for a, b in xfer)
        md = rows[i].get("depth")
        sec = section_at(programme, md) if programme else None
        ev_out.append({"t": t0, "depth": _r(md, 1), "bit_depth": _r(rows[i].get("bit_depth"), 1), "op_before": ops[i - 1] if ops else None,
                       "flow_before_gpm": _r(sum(q_before) / len(q_before), 0) if q_before else None, "section": (sec or {}).get("name"),
                       "duration_s": _r(end - t0, 0), "partial": restart is not None, "offsets_s": offs[:len(vol)], "pit_change_m3": vol, "flow_out_pct": fo,
                       "max_gain_m3": _r(max((v for v in vol if v is not None), default=None), 3), "flow_out_decay_s": decay,
                       "transfer_in_window": contaminated})
    # reference envelope from earlier comparable events only
    for k, ev in enumerate(ev_out):
        if ev["transfer_in_window"]:
            ev.update(n_reference=0, envelope=None, indicator=None, note="Recorded tank transfer in the window - not compared and not used as a reference.")
            continue
        comp = [e for e in ev_out[:k] if not e["transfer_in_window"] and (ev["section"] is None or e["section"] == ev["section"])
                and ev["flow_before_gpm"] and e["flow_before_gpm"] and abs(e["flow_before_gpm"] - ev["flow_before_gpm"]) <= 0.2 * ev["flow_before_gpm"]]
        ev["n_reference"] = len(comp)
        if len(comp) < nmin:
            ev["envelope"] = None
            ev["indicator"] = None
            ev["note"] = f"Only {len(comp)} comparable earlier event(s); at least {nmin} needed for a reference envelope."
            continue
        env = []
        for m in range(len(ev["offsets_s"])):
            vals = [e["pit_change_m3"][m] for e in comp if m < len(e["pit_change_m3"]) and e["pit_change_m3"][m] is not None]
            env.append({"p10": _r(_pct(vals, .1), 3), "p50": _r(_pct(vals, .5), 3), "p90": _r(_pct(vals, .9), 3), "n": len(vals)} if len(vals) >= nmin else None)
        ev["envelope"] = env
        # outside = above P90 by more than the envelope's own upper spread (P90 - P50), at >= 3 consecutive offsets (45 s)
        out_m = [m for m, v in enumerate(ev["pit_change_m3"]) if v is not None and env[m] and env[m]["p90"] is not None
                 and v > env[m]["p90"] + max(0.0, env[m]["p90"] - env[m]["p50"])]
        run = best = 0
        for m in range(len(ev["pit_change_m3"])):
            run = run + 1 if m in out_m else 0
            best = max(best, run)
        above = out_m if best >= 3 else []
        dec = [e["flow_out_decay_s"] for e in comp if e["flow_out_decay_s"] is not None]
        slow = ev["flow_out_decay_s"] is not None and len(dec) >= nmin and ev["flow_out_decay_s"] > (_pct(dec, .9) or 0) + step
        ind = []
        if above:
            ex = max(ev["pit_change_m3"][m] - env[m]["p90"] for m in above)
            ind.append(f"Pit change outside the reference envelope of {len(comp)} comparable events at {len(above)} of {len(env)} offsets (max {ex:+.2f} m3 above P90)")
        if slow:
            ind.append("Flow-out took longer to fall below 5 % than the P90 of comparable events")
        if ev["flow_out_decay_s"] is None and not ev["partial"]:
            ind.append("Flow-out did not fall below 5 % within the window")
        ev["indicator"] = "; ".join(ind) or None
        ev["note"] = None
    return {"available": bool(ev_out), "reason": None if ev_out else "No pump stops (after >= 60 s of pumping) in the period.",
            "events": ev_out, "active_tanks": tanks, "window_s": win, "min_events": nmin,
            "method": "Pump stop = flow in falls below flow_off after >= 60 s above flow_on; t = 0 at the stop. Pit change = active-tank sum minus the "
                      "median of the 30 s before the stop, sampled every 15 s until pumps restart or the window ends. Envelope = P10/P50/P90 of earlier "
                      f"comparable events (same programme section, flow before stop within ±20 %), shown only with >= {nmin} events. "
                      "Outside = above P90 by more than (P90 - P50) for >= 3 consecutive offsets; events with a recorded tank transfer are excluded. "
                      "Outside-envelope values are indicators for a flow check, not a diagnosis (ballooning, influx and surface effects look alike)."}
