"""Page 3 - Wellbore Intelligence (Overview, Well Balance, Hole Cleaning, Hydraulics, Wellbore Risk).

Read-only. Every value carries its basis:
  MEASURED   rig sensor (units from the tag mapping) or a manual measurement record (mud check, LOT/FIT, PSD)
  CONFIGURED approved engineering input (PP/FG profile record, targets, calibration, pump data)
  PLANNED    well programme / GTO value - a planning reference, never a measured condition
  MODEL      calculation with a documented method (hydraulics.py: API RP 13D power law, Moore slip)
  INDICATOR  rule-based score 0-100 from configured limits - NOT an event probability

Depth handling: MD along the well path; TVD by minimum curvature from accepted surveys (planned
trajectory, labelled, when none are accepted). Pressures use TVD below the programme datum.
Pressure [bar] = EMW [sg] x 0.0980665 x TVD [m]. EMW (equivalent mud weight) is shown in sg or ppg
and is never mixed with pressure units.

Nothing here writes to the PLC or changes drilling set points.
"""
from __future__ import annotations

import bisect
import statistics
from typing import Any, Dict, List, Optional, Tuple

from services import hydraulics as hy
from services import wellbore as wbm

G_BAR = 0.0980665          # bar per (sg * m)
PSI_BAR = 0.0689476
LEVEL_PTS = {"Normal": 0.0, "Watch": 50.0, "Alert": 100.0}
RISKS = (("loss", "Loss"), ("influx", "Influx"), ("packoff", "Packoff"), ("stuck", "Stuck pipe"))
LIKELIHOOD = ("Low", "Moderate", "High", "Very High")
CONSEQUENCE = ("Low", "Moderate", "High", "Critical")
TARGET_KEYS = ("av_min_mps", "cuttings_max_pct", "overbalance_min_sg", "frac_margin_min_sg")
SCORE_METHOD = ("Indicator score = highest contributor level (Normal 0, Watch 50, Alert 100) + 10 per additional raised contributor, "
                "max 100; needs at least 2 evaluable contributors. Not a probability.")


def _num(v):
    return hy._num(v)


def _r(v, d=3):
    return None if v is None else round(v, d)


# ------------------------------------------------------------------ inputs
def ppfg_source(records: List[Dict[str, Any]], programme: Optional[Dict[str, Any]], t: float) -> Optional[Dict[str, Any]]:
    """Approved PP/FG profile record (latest effective at t) - else the programme formations (planning reference)."""
    recs = [r for r in records if r.get("kind") == "ppfg" and (r.get("event_time") or 0) <= t and (r.get("payload") or {}).get("points")]
    if recs:
        r = max(recs, key=lambda x: x["event_time"])
        p = r["payload"]
        pts = sorted(({"md": _num(x.get("md")), "pp": _num(x.get("pp_sg")), "fg": _num(x.get("fg_sg"))} for x in p["points"]), key=lambda x: x["md"] or 0)
        pts = [x for x in pts if x["md"] is not None]
        if len(pts) >= 2:
            return {"kind": "approved", "points": pts, "t": r["event_time"], "simulated": r.get("source") == "demo",
                    "label": f"Approved PP/FG profile {p.get('revision') or ''} ({p.get('source') or 'record'}, approved by {p.get('approved_by') or 'n/a'})".replace("  ", " ")}
    forms = [f for f in (programme or {}).get("formations") or [] if wbm.to_sg(f.get("pore_pressure")) or wbm.to_sg(f.get("frac_gradient"))]
    if forms:
        return {"kind": "planned", "programme": programme, "label": "Well programme / GTO formations - planning reference, not an approved or measured profile"}
    return None


def _interp(pts, md, key):
    vals = [(p["md"], p[key]) for p in pts if p[key] is not None]
    if not vals or md is None or md < vals[0][0] - 1e-6 or md > vals[-1][0] + 1e-6:
        return None   # no extrapolation outside the approved profile
    i = bisect.bisect_left([v[0] for v in vals], md)
    if i < len(vals) and abs(vals[i][0] - md) < 1e-9:
        return vals[i][1]
    (m0, v0), (m1, v1) = vals[max(0, i - 1)], vals[min(len(vals) - 1, i)]
    return v0 if m1 == m0 else v0 + (v1 - v0) * (md - m0) / (m1 - m0)


def ppfg_at(src: Optional[Dict[str, Any]], md: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    if not src or md is None:
        return None, None
    if src["kind"] == "approved":
        return _interp(src["points"], md, "pp"), _interp(src["points"], md, "fg")
    f = wbm._formation_at(src["programme"], md)
    return (wbm.to_sg((f or {}).get("pore_pressure")), wbm.to_sg((f or {}).get("frac_gradient"))) if f else (None, None)


def fit_at_shoe(records, shoe_md, t):
    """Latest LOT/FIT record at (within 30 m of) the current casing shoe."""
    if shoe_md is None:
        return None
    cand = [r for r in records if r.get("kind") == "fit" and (r.get("event_time") or 0) <= t and r.get("md") is not None
            and abs(r["md"] - shoe_md) <= 30 and _num((r.get("payload") or {}).get("emw_sg"))]
    if not cand:
        return None
    r = max(cand, key=lambda x: x["event_time"])
    return {"md": r["md"], "emw_sg": _num(r["payload"]["emw_sg"]), "type": r["payload"].get("test_type") or "FIT", "t": r["event_time"],
            "simulated": r.get("source") == "demo"}


def targets_for(cfg: Dict[str, Any], hole_in: Optional[float]) -> Dict[str, Any]:
    """Section-specific approved targets (keyed by hole size) override the global limits."""
    out = {k: cfg.get(k) for k in TARGET_KEYS}
    src = {k: ("global limit" if cfg.get(k) is not None else "not set") for k in TARGET_KEYS}
    sec = None
    for key, vals in (cfg.get("section_targets") or {}).items():
        if hole_in is not None and _num(key) is not None and abs(_num(key) - hole_in) < 0.01:
            sec = key
            for k in TARGET_KEYS:
                if _num((vals or {}).get(k)) is not None:
                    out[k], src[k] = _num(vals[k]), f'{key}" section target'
    return {**out, "source": src, "section": sec}


def calibrated_out(pct: Optional[float], cal) -> Optional[float]:
    """Return-flow rate [gpm] from paddle % through the configured calibration table (no extrapolation)."""
    if pct is None or not cal or len(cal) < 2:
        return None
    pts = sorted((float(a), float(b)) for a, b in cal)
    if pct < pts[0][0] - 1e-9 or pct > pts[-1][0] + 1e-9:
        return None
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= pct <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (pct - x0) / (x1 - x0)
    return None


# ------------------------------------------------------------------ geometry along the hole
def ann_segments(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Annular intervals from surface to bit with their MD range (hydraulics.compute lists them top-down)."""
    out, top = [], 0.0
    for a in res.get("annulus") or []:
        out.append({**a, "top_md": round(top, 1), "base_md": round(top + a["length_m"], 1)})
        top += a["length_m"]
    return out


def apl_to(md: float, segs: List[Dict[str, Any]]) -> Optional[float]:
    """Cumulative annular friction loss [psi] from surface to md (below the bit: the full loss)."""
    if not segs:
        return None
    acc = 0.0
    for s in segs:
        if md >= s["base_md"]:
            acc += s["loss_psi"]
        elif md > s["top_md"]:
            acc += s["loss_psi"] * (md - s["top_md"]) / max(1e-6, s["base_md"] - s["top_md"])
    return acc


def ecd_at(md, tvd, mw_sg, segs) -> Optional[float]:
    loss = apl_to(md, segs)
    if loss is None or mw_sg is None or not tvd or tvd <= 0:
        return None
    return mw_sg + loss * PSI_BAR / (G_BAR * tvd)


def cuttings_by_interval(res: Dict[str, Any], cut: Dict[str, Any], rop_mph: Optional[float], q: Optional[float], hole_in) -> Optional[List[Dict[str, Any]]]:
    """Steady-state cuttings concentration per annular interval (Moore slip velocity, same model as hydraulics.compute)."""
    ds, sgs = _num(cut.get("ds_in")), _num(cut.get("sg"))
    if not (ds and sgs and res.get("n") and res.get("mw_ppg") and q and rop_mph is not None and hole_in):
        return None
    n, k, rho = res.get("n_ann", res["n"]), res.get("k_ann", res["k"]), res["mw_ppg"]
    qs = (rop_mph / hy.FT) * hole_in ** 2 / 1471
    out = []
    for s in ann_segments(res):
        va = s["va_mps"] / hy.FT
        if va <= 0:
            continue
        vs, _mu = hy.moore_slip(va, rho, n, k, s["d_hole_in"], s["d_pipe_in"], ds, sgs * hy.SG_TO_PPG)
        rt = max(0.0, 1 - vs / va)
        ca = qs / (qs + q * rt) if rt > 0 else 1.0
        out.append({"top_md": s["top_md"], "base_md": s["base_md"], "ca_pct": round(100 * ca, 3), "rt": round(rt, 3), "va_mps": s["va_mps"]})
    return out


# ------------------------------------------------------------------ evaluation helpers
def level(value, limit, lower_is_worse=True):
    lv = wbm._level(value, limit, lower_is_worse)
    return lv if lv in LEVEL_PTS else None, lv


def utilisation(value, limit, lower_is_worse=True):
    """Share of the approved limit used, % (100 = at the limit)."""
    if value is None or limit is None or limit <= 0:
        return None
    if lower_is_worse:
        return 999.0 if value <= 0 else min(999.0, 100.0 * limit / value)
    return min(999.0, 100.0 * value / limit)


def score_of(contribs: List[Dict[str, Any]]) -> Optional[float]:
    avail = [c for c in contribs if c.get("level") in LEVEL_PTS]
    if len(avail) < 2:
        return None
    raised = sorted((LEVEL_PTS[c["level"]] for c in avail if LEVEL_PTS[c["level"]] > 0), reverse=True)
    return min(100.0, (raised[0] if raised else 0.0) + 10.0 * max(0, len(raised) - 1))


def band(score):
    return None if score is None else ("High" if score >= 60 else "Elevated" if score >= 25 else "Low")


def open_hole_margins(mw_sg, src, segs, surveys, shoe_md, hole_md, bit_md, fit, pumping):
    """Minimum overbalance (MW - PP) and fracture margin (FG - ECD, or FG - MW static) over the open hole.
    Evaluated at the same MD/TVD for PP, FG, MW and ECD."""
    if hole_md is None or mw_sg is None or src is None:
        return None
    top = min(shoe_md, hole_md) if shoe_md is not None else 0.0   # cased to bottom: evaluate at the shoe only
    n = 1 if hole_md - top < 1.0 else max(2, min(40, int((hole_md - top) / 10) + 1))
    best_ob, best_fm, stations = None, None, []
    for i in range(n):
        md = top + (hole_md - top) * i / (n - 1) if n > 1 else hole_md
        tvd, _m = hy.tvd_at(md, surveys)
        pp, fg = ppfg_at(src, md)
        fg_src = "profile"
        if fit and i == 0 and shoe_md is not None and abs(md - shoe_md) < 1:
            fg, fg_src = fit["emw_sg"], f"{fit['type']} at shoe"
        ecd = ecd_at(min(md, bit_md or md), tvd, mw_sg, segs) if pumping and segs else None
        if ecd is not None and bit_md is not None and md > bit_md:
            # below the bit the annulus is static: same pressure as at the bit plus hydrostatic
            ecd = mw_sg + (apl_to(bit_md, segs) or 0) * PSI_BAR / (G_BAR * tvd) if tvd else None
        ob = mw_sg - pp if pp is not None else None
        load = ecd if ecd is not None else mw_sg
        fm = fg - load if fg is not None else None
        stations.append({"md": _r(md, 1), "tvd": _r(tvd, 1), "pp": _r(pp), "fg": _r(fg), "ecd": _r(ecd), "fg_src": fg_src})
        if ob is not None and (best_ob is None or ob < best_ob[0]):
            best_ob = (ob, md, tvd, pp)
        if fm is not None and (best_fm is None or fm < best_fm[0]):
            best_fm = (fm, md, tvd, fg, load)
    return {"overbalance_sg": _r(best_ob[0]) if best_ob else None, "ob_md": _r(best_ob[1], 1) if best_ob else None,
            "ob_tvd": _r(best_ob[2], 1) if best_ob else None, "ob_pp_sg": _r(best_ob[3]) if best_ob else None,
            "frac_margin_sg": _r(best_fm[0]) if best_fm else None, "fm_md": _r(best_fm[1], 1) if best_fm else None,
            "fm_tvd": _r(best_fm[2], 1) if best_fm else None, "fm_fg_sg": _r(best_fm[3]) if best_fm else None,
            "fm_load_sg": _r(best_fm[4]) if best_fm else None, "fm_basis": "ECD (circulating)" if pumping and segs else "MW (static)",
            "open_hole_top_md": _r(top, 1), "stations": stations}


def balance_status(m, lim_ob, lim_fm, stale):
    if stale:
        return "Stale data", "muted", "Latest telemetry is older than the stale limit - status not evaluated."
    if not m or m["overbalance_sg"] is None or m["frac_margin_sg"] is None:
        miss = []
        if not m or m["overbalance_sg"] is None:
            miss.append("pore pressure at the open-hole depths")
        if not m or m["frac_margin_sg"] is None:
            miss.append("fracture gradient at the open-hole depths")
        return "Unknown", "muted", "Missing: " + " and ".join(miss) + "."
    if m["overbalance_sg"] < 0:
        return "Below pore pressure", "bad", (f"Static mud weight is {abs(m['overbalance_sg']):.3f} sg below the pore-pressure estimate at {m['ob_md']:.0f} m MD - "
                                              "not acceptable even if ECD is below the fracture gradient.")
    if m["frac_margin_sg"] < 0:
        return "Above fracture gradient", "bad", f"{m['fm_basis']} exceeds the fracture gradient at {m['fm_md']:.0f} m MD by {abs(m['frac_margin_sg']):.3f} sg."
    if lim_ob is None or lim_fm is None:
        return "Inside estimated window", "info", "Margins are positive, but approved minimum margins are not configured - no margin status."
    if m["overbalance_sg"] < lim_ob or m["frac_margin_sg"] < lim_fm:
        which = "overbalance" if m["overbalance_sg"] < lim_ob else "fracture margin"
        return "Margin below limit", "warn", f"Minimum {which} is below the approved minimum."
    if m["overbalance_sg"] < 1.5 * lim_ob or m["frac_margin_sg"] < 1.5 * lim_fm:
        which = "overbalance" if m["overbalance_sg"] < 1.5 * lim_ob else "fracture margin"
        return "Near margin limit", "warn", f"Minimum {which} is within 1.5 x the approved minimum (Watch)."
    return "Within window", "ok", "Both minimum margins meet the approved limits (above 1.5 x minimum)."


# ------------------------------------------------------------------ main
def build(rows, ops, analysis, wb, records, programme, cfg, anomaly, now, simulated, datum=None) -> Dict[str, Any]:
    if not rows:
        return {"available": False, "reason": "No samples in the selected period."}
    start, stop = analysis["start"], analysis["stop"]
    flow_on = cfg.get("flow_on") or 50.0
    latest = rows[-1]
    latest_age = None if simulated else max(0.0, now - latest["t"])
    stale = latest_age is not None and latest_age > (cfg.get("health_stale_s") or 60.0)
    survey_list, traj = wbm._surveys(records, programme)
    cur = (wb or {}).get("current") or {}
    inputs = (wb or {}).get("inputs") or {}
    src = ppfg_source(records, programme, stop)
    hole_md = latest.get("depth")
    bit_md = latest.get("bit_depth") if latest.get("bit_depth") is not None else hole_md
    tvd_hole, _ = hy.tvd_at(hole_md, survey_list) if hole_md is not None else (None, None)
    tvd_bit, _ = hy.tvd_at(bit_md, survey_list) if bit_md is not None else (None, None)
    hole_in = inputs.get("hole_in")
    tg = targets_for(cfg, hole_in)
    shoe_md = inputs.get("casing_shoe_md")
    fit = fit_at_shoe(records, shoe_md, stop)
    mud = inputs.get("mud_check") or {}
    mw_sg = _num(mud.get("mud_weight_sg"))
    mw_age_h = (stop - mud["t"]) / 3600 if mud.get("t") else None
    pumping_now = (latest.get("flow_in") or 0) > flow_on
    segs = ann_segments(cur) if cur.get("annulus") else []
    ref_t = cur.get("at_t")
    margins = open_hole_margins(mw_sg, src, segs, survey_list, shoe_md, hole_md, _num(inputs.get("bit_md")), fit, pumping_now and bool(segs))
    st_name, st_tone, st_why = balance_status(margins, tg["overbalance_min_sg"], tg["frac_margin_min_sg"], stale)
    pp_hole, fg_hole = ppfg_at(src, hole_md)

    # ---------------- time series (sampled) through the same calculations
    cal = cfg.get("flow_out_cal")
    step = max(1, len(rows) // 160)
    series, heat_cols = [], []
    gap = cfg.get("gap_s") or 30.0
    prev_t = None
    for i in range(0, len(rows), step):
        r = rows[i]
        if prev_t is not None and r["t"] - prev_t > max(gap, 2.5 * step * (analysis.get("sample_s") or 5)):
            series.append({"t": prev_t + 1, "gap": True})
        prev_t = r["t"]
        md_h, md_b = r.get("depth"), r.get("bit_depth") if r.get("bit_depth") is not None else r.get("depth")
        tv, _ = hy.tvd_at(md_h, survey_list) if md_h is not None else (None, None)
        pp, fg = ppfg_at(src, md_h)
        item = {"t": r["t"], "hole_md": _r(md_h, 1), "bit_md": _r(md_b, 1), "tvd": _r(tv, 1), "pp_sg": _r(pp), "fg_sg": _r(fg),
                "flow_in": r.get("flow_in"), "flow_out_pct": r.get("flow_out_pct"), "spp": r.get("spp"), "spm1": r.get("spm1"), "spm2": r.get("spm2"),
                "flow_out_cal": _r(calibrated_out(r.get("flow_out_pct"), cal), 1), "op": ops[i] if i < len(ops) else None}
        st = wbm.state_at(r, records, programme, cfg, (survey_list, traj))
        item["mw_sg"] = _r(_num(st["mud"].get("mud_weight_sg")))
        eqp = st["string"]
        outs = [wbm._pump_output(eqp, r.get(k)) for k in ("spm1", "spm2")]
        item["pump_out"] = _r(sum(o for o in outs if o is not None), 1) if any(o is not None for o in outs) else None
        if (r.get("flow_in") or 0) > flow_on:
            res = hy.compute(st)
            sg = ann_segments(res)
            item.update({"ecd_sg": res.get("ecd_sg"), "apl_psi": res.get("annulus_loss_psi"), "va_mps": res.get("va_openhole_mps"),
                         "cuttings_pct": res.get("cuttings_conc_pct") if ops[i] in ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN") else None,
                         "rt": res.get("transport_ratio"), "model_spp": res.get("model_spp_psi")})
            if item["mw_sg"] is not None and pp is not None:
                item["ob_sg"] = _r(item["mw_sg"] - pp)
            if fg is not None and res.get("ecd_sg") is not None and tv:
                e_h = ecd_at(min(md_h, md_b or md_h), tv, item["mw_sg"], sg) if sg else None
                item["fm_sg"] = _r(fg - (e_h if e_h is not None else res["ecd_sg"]))
            if ops[i] in ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN"):
                ci = cuttings_by_interval(res, st["cuttings"], r.get("rop"), r.get("flow_in"), st["hole_in"])
                if ci:
                    heat_cols.append({"t": r["t"], "cells": ci})
        else:
            item.update({"va_mps": 0.0 if r.get("flow_in") is not None else None})
            if item["mw_sg"] is not None and pp is not None:
                item["ob_sg"] = _r(item["mw_sg"] - pp)
            if item["mw_sg"] is not None and fg is not None:
                item["fm_sg"] = _r(fg - item["mw_sg"])
        series.append(item)

    # ---------------- flow balance (calibrated only, steady flow, lag-aligned)
    lag = cfg.get("flow_balance_lag_s") or 0.0
    steady_s = cfg.get("flow_balance_steady_s") or 120.0
    times = [r["t"] for r in rows]
    fb = []
    if cal:
        for s in series:
            if s.get("gap") or s.get("flow_out_cal") is None or (s.get("flow_in") or 0) <= flow_on:
                continue
            j = bisect.bisect_left(times, s["t"] - lag)
            j0 = bisect.bisect_left(times, s["t"] - lag - steady_s)
            w = [rows[k].get("flow_in") for k in range(j0, min(j + 1, len(rows))) if rows[k].get("flow_in") is not None]
            if len(w) < 3 or max(w) - min(w) > 0.05 * max(w):
                continue   # pump rate changing: not evaluated
            fin = rows[min(j, len(rows) - 1)].get("flow_in")
            if fin is None or fin <= flow_on:
                continue
            fb.append({"t": s["t"], "delta_gpm": _r(s["flow_out_cal"] - fin, 1), "delta_pct": _r(100 * (s["flow_out_cal"] - fin) / fin, 1)})
    fb_last = fb[-1] if fb and stop - fb[-1]["t"] < 600 else None

    # ---------------- volumes (measured) and events (transfer / tripping aware, from drilling_analytics.mud_analysis)
    mud_a = analysis.get("mud") or {}
    events = mud_a.get("events") or []
    tanks_latest = {k: latest.get(k) for k in ("tank1", "tank2", "tank3", "trip_tank")}
    active_tanks = mud_a.get("active_tanks") or []
    active_now = sum(tanks_latest[k] for k in active_tanks) if active_tanks and all(tanks_latest.get(k) is not None for k in active_tanks) else None
    unexplained = [e for e in events if e["status"] == "Indicator - verify"]

    # ---------------- hole cleaning (current)
    drilling_now = (ops[-1] if ops else None) in ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
    last_drill = next((s for s in reversed(series) if s.get("cuttings_pct") is not None), None)
    rt_vals = [(s["t"], s["rt"]) for s in series if s.get("rt") is not None and s["t"] >= stop - 3600]
    rt_trend = None
    if len(rt_vals) >= 6:
        half = len(rt_vals) // 2
        a_, b_ = statistics.median(v for _, v in rt_vals[:half]), statistics.median(v for _, v in rt_vals[half:])
        rt_trend = {"from": _r(a_), "to": _r(b_), "change": _r(b_ - a_), "dir": "Decreasing" if b_ - a_ < -0.02 else "Increasing" if b_ - a_ > 0.02 else "Steady"}
    cut_lv, cut_lv_raw = level(last_drill["cuttings_pct"] if last_drill else None, tg["cuttings_max_pct"], lower_is_worse=False)
    av_now = cur.get("va_openhole_mps") if pumping_now else (0.0 if latest.get("flow_in") is not None else None)
    av_lv, av_lv_raw = level(av_now if pumping_now else None, tg["av_min_mps"])
    heat = _heatmap(heat_cols, start, stop, max((s.get("hole_md") or 0) for s in series if not s.get("gap")) or None)
    psd = _psd(records, stop)

    # ---------------- hydraulics (current)
    eqp = (inputs.get("equipment") or {})
    pumps = []
    for key, name in (("spm1", "Pump 1"), ("spm2", "Pump 2")):
        spm = latest.get(key)
        out = wbm._pump_output(eqp, spm)
        pumps.append({"name": name, "spm": spm, "running": None if spm is None else spm >= (cfg.get("spm_on") or 10),
                      "output_gpm": _r(out, 0), "liner_in": _num(eqp.get("liner_in")), "stroke_in": _num(eqp.get("stroke_in")),
                      "eff_pct": _num(eqp.get("pump_eff_pct")), "eff_basis": "configured (bit/BHA/pump record), not measured" if eqp.get("pump_eff_pct") is not None else None})
    n_running = sum(1 for p in pumps if p["running"]) if any(p["running"] is not None for p in pumps) else None
    spp_m = latest.get("spp")
    comps = None
    if cur.get("model_spp_psi") is not None and pumping_now:
        parts = [("String (drill pipe + BHA)", cur.get("string_loss_psi")), ("Bit nozzles", cur.get("bit_loss_psi")), ("Annulus", cur.get("annulus_loss_psi"))]
        if cur.get("surface_loss_psi") is not None:
            parts.insert(0, ("Surface lines (configured)", cur.get("surface_loss_psi")))
        resid = (spp_m - cur["model_spp_psi"]) if spp_m is not None else None
        comps = {"parts": [{"name": n_, "psi": v} for n_, v in parts], "measured_psi": spp_m, "model_psi": cur["model_spp_psi"],
                 "residual_psi": _r(resid, 0), "residual_note": (("Unallocated: motor/MWD and model error" if cur.get("surface_loss_psi") is not None else "Unallocated: surface equipment, motor/MWD and model error (not modelled separately)")
                                                                 if resid is not None and resid >= 0 else "Model exceeds measured SPP - review rheology, TFA or flow-meter inputs")}
    bit_share = cur.get("bit_hhp_pct") if pumping_now else None
    spp_pts = [{"md": s["bit_md"], "measured": s["spp"], "model": s["model_spp"]} for s in series if s.get("model_spp") is not None and s.get("spp") is not None]
    drill_t = {r["t"] for r, o in zip(rows, ops) if o in ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")}
    rot_t = {r["t"] for r, o in zip(rows, ops) if o == "DRILLING_ROTARY"}
    spp_cond = lambda r: r["t"] in drill_t and (r.get("flow_in") or 0) > flow_on  # noqa: E731
    tq_cond = lambda r: r["t"] in rot_t  # noqa: E731
    spp_chg, n1, n2 = wbm._change(rows, "spp", 1800, spp_cond)
    tq_chg, _a, _b = wbm._change(rows, "torque", 1800, tq_cond)

    # ---------------- risk indicator scores (current + trend)
    an_events = (anomaly or {}).get("events") or []
    ind = {i["name"]: i for i in (wb or {}).get("indicators") or []}
    drag = next((v for k, v in ind.items() if k.startswith("Drag")), None)
    cur_ctx = {"ob": margins and margins["overbalance_sg"], "fm": margins and margins["frac_margin_sg"], "cut": last_drill and last_drill["cuttings_pct"],
               "av": av_now if pumping_now else None, "spp_chg": spp_chg, "tq_chg": tq_chg, "drag": drag and drag.get("value"),
               "fb": fb_last and fb_last["delta_pct"]}
    contrib = _contributors(cur_ctx, tg, cfg, events, an_events, stop - 3600, stop, stale)
    scores = {k: score_of(contrib[k]) for k, _ in RISKS}
    overall = max((v for v in scores.values() if v is not None), default=None)
    trend, depth_risk = _risk_trend(rows, series, events, an_events, tg, cfg, start, stop, spp_cond, tq_cond)
    matrix = _matrix(cfg.get("risk_matrix"), scores)

    # ---------------- recommendations (rule-based from evidence + configured guidance)
    recs = _recommendations(st_name, margins, tg, cut_lv, av_lv, rt_trend, unexplained, fb_last, cfg, contrib, comps, pumps, cur, src, fit, mw_age_h, stale, cal)

    out = {
        "available": True, "simulated": simulated,
        "status_note": "SIMULATED EXAMPLE - NOT VALIDATED" if simulated else None,
        "stale": stale, "latest_age_s": _r(latest_age, 0), "latest_t": latest["t"], "start": start, "stop": stop,
        "depth": {"hole_md": _r(hole_md, 1), "bit_md": _r(bit_md, 1), "hole_tvd": _r(tvd_hole, 1), "bit_tvd": _r(tvd_bit, 1), "trajectory": traj,
                  "datum": datum or "not set in programme", "shoe_md": shoe_md, "casing_id_in": inputs.get("casing_id_in"), "hole_in": hole_in,
                  "hole_source": inputs.get("hole_source")},
        "inputs": {"mud_check": mud or None, "mw_age_h": _r(mw_age_h, 1), "equipment": eqp or None, "ppfg": {k: v for k, v in (src or {}).items() if k != "programme"} if src else None,
                   "fit": fit, "targets": tg, "flow_cal": {"points": cal, "ref": cfg.get("flow_out_cal_ref")} if cal else None,
                   "cuttings": inputs.get("cuttings"), "missing": cur.get("missing") or [], "cleaning_missing": cur.get("cleaning_missing")},
        "current": {**{k: cur.get(k) for k in ("ecd_sg", "ecd_ppg", "apl_gradient_ppg", "annulus_loss_psi", "string_loss_psi", "bit_loss_psi", "model_spp_psi", "surface_loss_psi", "surface_lines", "rheology_source", "ann_rheology_source", "n_ann", "k_ann",
                                              "unaccounted_psi", "hhp_total", "hhp_bit", "hsi", "jet_velocity_fts", "va_openhole_mps", "va_min_mps", "transport_ratio",
                                              "slip_velocity_mps", "regimes", "method", "n", "k", "tvd_m", "dp_loss_psi", "bha_loss_psi")},
                    "at_t": ref_t, "pumping_now": pumping_now, "drilling_now": drilling_now, "flow_in": latest.get("flow_in"), "flow_out_pct": latest.get("flow_out_pct"),
                    "flow_out_cal": _r(calibrated_out(latest.get("flow_out_pct"), cal), 1), "spp": spp_m, "av_now": av_now,
                    "annulus": segs},
        "balance": {"mw_sg": mw_sg, "ecd_sg": cur.get("ecd_sg") if pumping_now else None, "ecd_last_sg": cur.get("ecd_sg"), "pp_hole_sg": _r(pp_hole), "fg_hole_sg": _r(fg_hole),
                    "margins": margins, "status": st_name, "tone": st_tone, "why": st_why,
                    "window_use_pct": _r(100 * ((cur.get("ecd_sg") if pumping_now else mw_sg) - pp_hole) / (fg_hole - pp_hole), 1)
                    if (pp_hole is not None and fg_hole is not None and fg_hole > pp_hole and (mw_sg is not None)) else None,
                    "profile": _profile(src, survey_list, mw_sg, segs if pumping_now else [], hole_md, inputs.get("bit_md"), fit, shoe_md),
                    "apl_measured": None, "apl_measured_reason": "No downhole annular pressure (PWD) tag is mapped - measured APL is not available."},
        "cleaning": {"cuttings_pct": last_drill and last_drill["cuttings_pct"], "cuttings_t": last_drill and last_drill["t"], "cut_level": cut_lv_raw,
                     "av_level": av_lv_raw, "rt_trend": rt_trend, "transport_ratio": cur.get("transport_ratio"), "heatmap": heat, "psd": psd,
                     "tanks": tanks_latest, "active_tanks": active_tanks, "active_m3": _r(active_now, 2), "active_change_m3": mud_a.get("active_change_m3"),
                     "unexplained_m3": _r(sum(e["change_m3"] for e in unexplained), 2) if events else 0.0, "volume_events": events[-20:],
                     "flow_balance": fb[-200:], "flow_balance_last": fb_last,
                     "bed": None, "bed_reason": "Cuttings-bed height is not modelled (needs an approved inclined-hole bed model and calibration)."},
        "hydraulics": {"pumps": pumps, "running": n_running, "pump_check": (wb or {}).get("pump_check"), "distribution": comps, "bit_share_pct": bit_share,
                       "spp_vs_depth": spp_pts[-120:], "spp_change_pct": _r(spp_chg, 1), "spp_change_n": [n1, n2],
                       "liner_condition": None, "liner_reason": "Liner condition needs inspection records or a validated diagnostic method."},
        "risk": {"scores": scores, "overall": overall, "bands": {k: band(v) for k, v in scores.items()}, "overall_band": band(overall),
                 "contributors": contrib, "trend": trend, "depth": depth_risk, "matrix": matrix, "method": SCORE_METHOD,
                 "events": _risk_events(an_events, events, contrib, stop)},
        "series": series, "recommendations": recs,
        "indicators": (wb or {}).get("indicators"),
        "schematic": _schematic(programme, hole_md, bit_md, inputs, survey_list),
        "definitions": DEFINITIONS,
    }
    return out


def _profile(src, surveys, mw_sg, segs, hole_md, bit_md, fit, shoe_md):
    """PP / FG (profile), MW and ECD vs depth, with TVD and pressures at TVD."""
    if hole_md is None or hole_md <= 0:
        return []
    out = []
    n = 30
    for i in range(n + 1):
        md = hole_md * i / n
        tvd, _ = hy.tvd_at(md, surveys)
        pp, fg = ppfg_at(src, md)
        e = ecd_at(min(md, bit_md or md), tvd, mw_sg, segs) if segs and md > 0 else None
        p = lambda sg: _r(sg * G_BAR * tvd, 1) if sg is not None and tvd is not None else None  # noqa: E731
        out.append({"md": _r(md, 1), "tvd": _r(tvd, 1), "pp_sg": _r(pp), "fg_sg": _r(fg), "mw_sg": _r(mw_sg), "ecd_sg": _r(e),
                    "pp_bar": p(pp), "fg_bar": p(fg), "mw_bar": p(mw_sg), "ecd_bar": p(e)})
    if fit and shoe_md is not None:
        tvd, _ = hy.tvd_at(shoe_md, surveys)
        out.append({"md": shoe_md, "tvd": _r(tvd, 1), "fit_sg": fit["emw_sg"], "fit_bar": _r(fit["emw_sg"] * G_BAR * tvd, 1) if tvd else None})
    return out


def _heatmap(cols, start, stop, max_md, nt=40, nd=24):
    """Modelled steady-state cuttings concentration per annular interval: time x depth grid (mean of samples)."""
    if not cols or not max_md:
        return None
    dt = (stop - start) / nt
    dd = max_md / nd
    acc = [[[0.0, 0] for _ in range(nd)] for _ in range(nt)]
    for c in cols:
        ti = min(nt - 1, max(0, int((c["t"] - start) / dt)))
        for cell in c["cells"]:
            for di in range(nd):
                d = (di + 0.5) * dd
                if cell["top_md"] <= d < cell["base_md"]:
                    acc[ti][di][0] += cell["ca_pct"]
                    acc[ti][di][1] += 1
    grid = [[_r(a[0] / a[1], 2) if a[1] else None for a in row] for row in acc]
    vals = [v for row in grid for v in row if v is not None]
    return {"t0": start, "dt": dt, "dd": dd, "nt": nt, "nd": nd, "grid": grid, "max": max(vals) if vals else None,
            "method": "Moore slip velocity per annular interval, steady state, while drilling; mean per cell"}


def _psd(records, t):
    recs = [r for r in records if r.get("kind") == "psd" and (r.get("event_time") or 0) <= t and (r.get("payload") or {}).get("bins")]
    if not recs:
        return None
    r = max(recs, key=lambda x: x["event_time"])
    bins = sorted(({"size_um": _num(b.get("size_um")), "pct": _num(b.get("pct"))} for b in r["payload"]["bins"]), key=lambda b: b["size_um"] or 0)
    bins = [b for b in bins if b["size_um"] and b["pct"] is not None]
    cum, acc = [], 0.0
    for b in bins:
        acc += b["pct"]
        cum.append({**b, "cum": round(acc, 2)})
    d50 = next((b["size_um"] for b in cum if b["cum"] >= 50 * acc / 100), None) if acc else None
    return {"t": r["event_time"], "md": r.get("md"), "bins": cum, "d50_um": d50, "sample_point": r["payload"].get("sample_point"),
            "method": r["payload"].get("method"), "simulated": r.get("source") == "demo"}


def _contributors(c, tg, cfg, vol_events, an_events, a, b, stale):
    """Contributors per risk with value, limit, level and limit utilisation. Missing limits/inputs -> level None."""
    def item(name, value, limit, unit, lower=True, basis=""):
        lv, raw = level(value, limit, lower)
        if stale:
            lv, raw = None, "Stale"
        return {"name": name, "value": _r(value, 3) if isinstance(value, float) else value, "limit": limit, "unit": unit, "level": lv, "status": raw,
                "utilisation_pct": _r(utilisation(value, limit, lower), 0), "basis": basis}

    def vol(kind_sign):
        ev = [e for e in vol_events if e["status"] == "Indicator - verify" and e["end"] >= a and (e["change_m3"] or 0) * kind_sign > 0]
        thr = cfg.get("volume_change_m3") or 1.0
        mx = max((abs(e["change_m3"]) for e in ev), default=0.0)
        lv = None if stale else ("Alert" if mx >= 2 * thr else "Watch" if ev else "Normal")
        return {"name": "Unexplained active-volume " + ("increase" if kind_sign > 0 else "decrease"), "value": _r(mx, 2) if ev else 0.0, "limit": thr, "unit": "m³",
                "level": lv, "status": lv or "Stale", "utilisation_pct": _r(100 * mx / thr, 0), "basis": f"{len(ev)} event(s) in the last hour not explained by transfers / tripping / single-sample steps"}

    def anom(key, direction, name):
        ev = [e for e in an_events if e["key"] == key and e["direction"] == direction and (e["end"] is None or e["end"] >= a)]
        lv = None if stale else ("Alert" if any(e["level"] == "Critical" for e in ev) else "Watch" if ev else "Normal")
        return {"name": name, "value": len(ev), "limit": None, "unit": "events", "level": lv, "status": lv or "Stale", "utilisation_pct": None,
                "basis": "ROBUST-Z anomaly vs same-operation baseline (last hour)"}

    fb_lim = cfg.get("flow_balance_tol_pct")
    fb_loss = item("Return flow below flow in (calibrated)", -c["fb"] if c["fb"] is not None else None, fb_lim, "%", False, "calibrated return flow vs flow in, steady flow, lag-aligned") if fb_lim else None
    fb_gain = item("Return flow above flow in (calibrated)", c["fb"] if c["fb"] is not None else None, fb_lim, "%", False, "calibrated return flow vs flow in, steady flow, lag-aligned") if fb_lim else None
    ob = item("Overbalance (MW − PP), open hole", c["ob"], tg["overbalance_min_sg"], "sg", True, "static MW (mud check) vs PP estimate at the same depth")
    fm = item("Fracture margin (FG − ECD), open hole", c["fm"], tg["frac_margin_min_sg"], "sg", True, "ECD (model) or static MW vs FG at the same depth")
    cut = item("Cuttings concentration (model)", c["cut"], tg["cuttings_max_pct"], "%", False, "Moore slip / transport ratio while drilling")
    av = item("Open-hole annular velocity", c["av"], tg["av_min_mps"], "m/s", True, "flow in and annular geometry")
    spp = item("SPP change while drilling (30 min)", abs(c["spp_chg"]) if c["spp_chg"] is not None else None, cfg.get("spp_change_max_pct"), "%", False, "last 30 min vs earlier median, drilling samples with pumps on")
    tq = item("Torque change while rotary drilling (30 min)", abs(c["tq_chg"]) if c["tq_chg"] is not None else None, cfg.get("torque_change_max_pct"), "%", False, "last 30 min vs earlier median, rotary-drilling samples")
    dr = item("Drag (trip-out − trip-in hook load)", c["drag"], cfg.get("drag_max_t"), "t", False, "median moving hook load in the period's trips")
    out = {
        "loss": [x for x in (fm, vol(-1), anom("flow_out_pct", "low", "Return-flow paddle drop (anomaly)"), fb_loss) if x],
        "influx": [x for x in (ob, vol(+1), anom("flow_out_pct", "high", "Return-flow paddle rise (anomaly)"), fb_gain) if x],
        "packoff": [spp, cut, av, anom("spp", "high", "SPP rise (anomaly)")],
        "stuck": [tq, dr, cut, {**fm, "name": "Fracture margin (differential-sticking context)"}, anom("torque", "high", "Torque rise (anomaly)")],
    }
    return out


def _risk_trend(rows, series, vol_events, an_events, tg, cfg, start, stop, spp_cond, tq_cond, nb=48):
    """Indicator scores per time bin using the same contributor rules (time-resolved inputs only)."""
    dt = (stop - start) / nb
    times = [r["t"] for r in rows]
    s_t = [s["t"] for s in series]
    out, depth = [], []
    flow_on = cfg.get("flow_on") or 50.0
    for k in range(nb):
        a, b = start + k * dt, start + (k + 1) * dt
        i0, i1 = bisect.bisect_left(times, a), bisect.bisect_right(times, b)
        if i1 <= i0:
            out.append({"t": round(a + dt / 2), "loss": None, "influx": None, "packoff": None, "stuck": None})
            continue
        ss = [s for s in series[bisect.bisect_left(s_t, a):bisect.bisect_right(s_t, b)] if not s.get("gap")]
        mn = lambda key: min((s[key] for s in ss if s.get(key) is not None), default=None)  # noqa: E731
        mx = lambda key: max((s[key] for s in ss if s.get(key) is not None), default=None)  # noqa: E731
        sub = rows[bisect.bisect_left(times, b - 7200):i1]
        spp_chg, _x, _y = wbm._change(sub, "spp", 1800, spp_cond)
        tq_chg, _x, _y = wbm._change(sub, "torque", 1800, tq_cond)
        av_p = [s["va_mps"] for s in ss if (s.get("flow_in") or 0) > flow_on and s.get("va_mps") is not None]
        ctx = {"ob": mn("ob_sg"), "fm": mn("fm_sg"), "cut": mx("cuttings_pct"), "av": statistics.median(av_p) if av_p else None,
               "spp_chg": spp_chg, "tq_chg": tq_chg, "drag": None, "fb": None}
        cb = _contributors(ctx, tg, cfg, [e for e in vol_events if e["start"] <= b], [e for e in an_events if e["start"] <= b], a, b, False)
        sc = {key: score_of(cb[key]) for key, _ in RISKS}
        bits = [rows[i].get("bit_depth") for i in range(i0, i1) if rows[i].get("bit_depth") is not None]
        md = statistics.median(bits) if bits else None
        out.append({"t": round(a + dt / 2), **sc, "bit_md": _r(md, 0)})
        if md is not None:
            depth.append({"md": _r(md, 0), **sc})
    # depth profile: max score per 50 m bit-depth bin
    agg: Dict[int, Dict[str, Any]] = {}
    for d in depth:
        key = int(d["md"] // 50)
        g = agg.setdefault(key, {"md": key * 50 + 25})
        for r_, _n in RISKS:
            if d.get(r_) is not None:
                g[r_] = max(g.get(r_) or 0, d[r_])
    return out, [agg[k] for k in sorted(agg)]


def _matrix(rm, scores):
    if not rm or not rm.get("likelihood_bands") or not rm.get("consequence"):
        return {"available": False, "reason": "No approved likelihood/consequence method configured (Configure › Detection rules › Risk matrix method)."}
    bands = rm["likelihood_bands"]
    items = []
    for key, name in RISKS:
        s = scores.get(key)
        cons = (rm.get("consequence") or {}).get(key)
        if s is None or cons not in CONSEQUENCE:
            items.append({"key": key, "name": name, "likelihood": None, "consequence": cons, "score": s,
                          "reason": "no indicator score" if s is None else "consequence not configured"})
            continue
        li = sum(1 for x in bands if s >= x)
        items.append({"key": key, "name": name, "likelihood": LIKELIHOOD[min(3, li)], "consequence": cons, "score": s})
    return {"available": True, "items": items, "likelihood_labels": LIKELIHOOD, "consequence_labels": CONSEQUENCE, "bands": bands,
            "reference": rm.get("reference"), "cell_rating": rm.get("cell_rating"),
            "method": "Likelihood category from the indicator score bands; consequence per risk type - both from the approved configuration"}


def _risk_events(an_events, vol_events, contrib, stop):
    out = []
    for e in an_events[:12]:
        out.append({"t": e["start"], "event": f"{e['label']} {'rise' if e['direction'] == 'high' else 'drop'} (anomaly)", "severity": "High" if e["level"] == "Critical" else "Moderate",
                    "value": f"{e['peak_value']} {e['unit']}" if e.get("peak_value") is not None else None, "status": e["status"], "basis": "ROBUST-Z"})
    for e in vol_events[-8:]:
        sev = "Moderate" if e["status"] == "Indicator - verify" else "Low"
        out.append({"t": e["start"], "event": e["kind"] + (" - " + e["status"].lower() if e["status"] != "Indicator - verify" else ""), "severity": sev,
                    "value": f"{e['change_m3']:+.2f} m³", "status": "Monitoring" if stop - e["end"] < 3600 else "Closed", "basis": e["evidence"]})
    seen = set()
    for key in contrib:
        for c in contrib[key]:
            if c.get("level") in ("Watch", "Alert") and c["name"] not in seen and c["unit"] != "events" and "volume" not in c["name"]:
                seen.add(c["name"])
                out.append({"t": stop, "event": c["name"], "severity": "High" if c["level"] == "Alert" else "Moderate",
                            "value": f"{c['value']} {c['unit']}", "status": "Active", "basis": f"limit {c['limit']} {c['unit']}"})
    out.sort(key=lambda x: -x["t"])
    return out[:20]


def _recommendations(st_name, m, tg, cut_lv, av_lv, rt_trend, unexplained, fb_last, cfg, contrib, comps, pumps, cur, src, fit, mw_age_h, stale, cal):
    """Advisory checks for the crew/engineer. Never a set-point change or PLC command."""
    r = []
    add = lambda area, text, lvl="info": r.append({"area": area, "text": text, "level": lvl})  # noqa: E731
    if stale:
        add("Data", "Telemetry is stale - restore the data feed before relying on any wellbore status.", "bad")
    if st_name == "Below pore pressure":
        add("Balance", "Static mud weight is below the pore-pressure estimate in open hole: verify the PP estimate and mud weight per the well-control procedure.", "bad")
    elif st_name == "Above fracture gradient":
        add("Balance", "ECD/MW exceeds the fracture gradient estimate: review flow rate and mud properties with the engineer per the approved programme.", "bad")
    elif st_name == "Margin below limit":
        add("Balance", "A minimum margin is below the approved limit: review with the drilling engineer.", "warn")
    if src and src.get("kind") == "planned":
        add("Balance", "PP/FG come from the planning programme. Enter the approved PP/FG profile (Configure › Records › PP/FG profile).", "info")
    if not src:
        add("Balance", "No PP/FG profile: well-balance margins cannot be evaluated.", "warn")
    if m and fit is None and m.get("open_hole_top_md"):
        add("Balance", "No LOT/FIT recorded at the current shoe - fracture margin at the shoe uses the profile estimate.", "info")
    if mw_age_h is not None and mw_age_h > 12:
        add("Mud", f"Latest mud check is {mw_age_h:.0f} h old - record a current mud check.", "warn")
    if None in (tg["overbalance_min_sg"], tg["frac_margin_min_sg"]):
        add("Targets", "Approved minimum overbalance / fracture margin are not configured for this section.", "info")
    if cut_lv == "Alert" or cut_lv == "Watch":
        add("Cleaning", f"Modelled cuttings concentration is at {cut_lv}: review circulation and ROP against the section's hole-cleaning practice.", "warn")
    if av_lv == "Alert":
        add("Cleaning", f"Open-hole annular velocity is below the section minimum ({tg['av_min_mps']} m/s).", "warn")
    if rt_trend and rt_trend["dir"] == "Decreasing":
        add("Cleaning", f"Transport ratio decreasing ({rt_trend['from']} → {rt_trend['to']}) over the last hour - watch for settling.", "warn")
    if unexplained:
        add("Volumes", f"{len(unexplained)} unexplained active-volume change(s) in the period - verify with flow check and tank records (surface indicator, not a diagnosis).", "warn")
    if not cal:
        add("Flow", "Return-flow paddle is not calibrated - flow in vs return flow is shown in separate units and not compared.", "info")
    if fb_last and cfg.get("flow_balance_tol_pct") and abs(fb_last["delta_pct"]) > cfg["flow_balance_tol_pct"]:
        add("Flow", f"Calibrated return flow differs from flow in by {fb_last['delta_pct']:+.1f} % at steady rate - verify (surface indicator).", "warn")
    if comps and comps["residual_psi"] is not None and comps["measured_psi"]:
        frac = comps["residual_psi"] / comps["measured_psi"]
        if frac < -0.05:
            add("Hydraulics", "Modelled SPP exceeds measured SPP - check rheology (PV/YP), nozzle TFA and flow-meter calibration.", "warn")
        elif frac > 0.25:
            add("Hydraulics", "More than 25 % of SPP is unallocated by the model - check surface-equipment losses and inputs.", "info")
    for p in pumps:
        if p["running"] and p["output_gpm"] is None:
            add("Pumps", "Pump liner/stroke/efficiency not recorded - calculated pump output unavailable.", "info")
            break
    done = set()
    for key, name in RISKS:
        for c in contrib[key]:
            if c.get("level") in ("Watch", "Alert") and c["name"] not in done:
                done.add(c["name"])
                lim = f" vs limit {c['limit']} {c['unit']}" if c.get("limit") is not None else ""
                add("Risk", f"{c['name']} at {c['level']} ({c['value']} {c['unit']}{lim}) - relates to {name.lower()} risk; verify on the rig floor.",
                    "bad" if c["level"] == "Alert" else "warn")
    if not [x for x in r if x["level"] in ("warn", "bad")]:
        add("General", "No indicator at Watch or Alert - continue routine monitoring per the approved programme.", "ok")
    seen, out = set(), []
    for x in r:
        if x["text"] not in seen:
            seen.add(x["text"])
            out.append(x)
    return out


def _schematic(programme, hole_md, bit_md, inputs, surveys):
    casings = []
    for s in (programme or {}).get("sections") or []:
        shoe = _num(s.get("casing_shoe_md"))
        if shoe is not None and hole_md is not None and shoe <= hole_md + 0.5:
            casings.append({"size_in": _num(s.get("casing_size_in")), "id_in": _num(s.get("casing_id_in")), "shoe_md": shoe, "hole_in": _num(s.get("hole_size_in")),
                            "label": s.get("casing_text") or s.get("name")})
    eq = inputs.get("equipment") or {}
    return {"hole_md": hole_md, "bit_md": bit_md, "hole_in": inputs.get("hole_in"), "casings": sorted(casings, key=lambda c: c["shoe_md"]),
            "bha_length_m": _num(eq.get("bha_length_m")), "dp_od_in": _num(eq.get("dp_od_in")), "dc_od_in": _num(eq.get("dc_od_in")),
            "hole_tvd": _r(hy.tvd_at(hole_md, surveys)[0], 1) if hole_md is not None else None}


DEFINITIONS = {
    "pressure": "Pressure [bar] = EMW [sg] × 0.0980665 × TVD [m]; EMW = equivalent mud weight (sg or ppg), never a pressure unit.",
    "ecd": "ECD(d) = MW + cumulative annular friction loss to depth d ÷ (0.0980665 × TVD(d)); loss per annular interval from the API RP 13D power-law model; "
           "cuttings loading and temperature/pressure effects on density are not included.",
    "overbalance": "Overbalance = static MW − pore-pressure estimate, minimum over the open hole (shoe to hole depth), same MD/TVD.",
    "frac_margin": "Fracture margin = FG − ECD (circulating) or FG − MW (static), minimum over the open hole; FG at the shoe = recorded LOT/FIT EMW when available.",
    "window_use": "Window used = (ECD or MW − PP) ÷ (FG − PP) at hole depth, %.",
    "av": "Annular velocity = Q ÷ annular area per interval (hole or casing ID vs pipe OD); open-hole AV = slowest open-hole interval.",
    "transport_ratio": "Transport ratio = 1 − slip velocity (Moore) ÷ annular velocity.",
    "cuttings": "Cuttings concentration = qs ÷ (qs + Q × transport ratio), qs from ROP and hole size; steady state, while drilling only.",
    "bit_share": "Bit pressure share = modelled bit-nozzle pressure loss ÷ measured SPP, %.",
    "residual": "Unallocated SPP = measured SPP − (string + bit + annulus model losses); includes surface equipment, motor/MWD and model error.",
    "pump_output": "Pump output = SPM × 0.0102 × liner² × stroke × configured volumetric efficiency (triplex, gpm).",
    "flow_balance": "Flow balance = calibrated return flow − flow in (lag-aligned), only at steady pump rate (±5 % over the steady window).",
    "score": SCORE_METHOD,
    "utilisation": "Limit used = value ÷ limit × 100 (lower-is-worse inputs: limit ÷ value × 100); 100 % = at the approved limit.",
}
