"""Page 2 - Drilling Performance (Overview, Optimization, Bit Performance, Drilling Dysfunction).

Read-only and advisory. Basis of every value:
  MEASURED  rig sensor (historian) - units from the tag mapping
  DERIVED   formula on measured values (on-bottom ROP, DOC, MSE, indicator indices)
  RECORD    manual record (bit / BHA record, IADC dull grade)
  APPROVED  approved programme range or configured limit
  OBSERVED  statistics of this well's comparable data (maps, sensitivity, best-quartile scenario) - association only
  SCENARIO  arithmetic with stated assumptions (cost & time) - not a validated prediction
  INDICATOR rule-based score 0-100 vs configured thresholds - not a probability

ROP definitions
  instantaneous ROP = ROP sensor reading (latest sample while drilling)
  interval-average ROP = all validated footage / covered (non-gap) time in the window
  on-bottom ROP = validated footage while drilling / drilling (rotary + slide) time
Depth steps faster than max_rop_mph, depth resets and data gaps are excluded (drilling_analytics.rop_analysis).
DOC [mm/rev] = on-bottom ROP [m/h] x 1000 / (RPM x 60), rotary drilling only (RPM >= rpm_on); slide/zero RPM excluded.
MSE (Teale) [MPa] = (4 WOB / (pi d^2) + 480 T RPM / (d^2 ROP)) [psi] x 0.00689476; needs a verified torque unit and the bit size
from the bit record (or configured fallback).
Nothing here writes to the PLC, equipment or set points.
"""
from __future__ import annotations

import bisect
import math
import re
import statistics
from typing import Any, Dict, List, Optional

from services.drilling_analytics import DRILLING, mse_psi, rop_analysis
from services.programme_schema import range_in, section_at

PSI_MPA = 0.00689476
PSI_BAR = 0.0689476
GPM_LPM = 3.78541
TQ = {"kNm": 1.0, "daNm": 0.01, "Nm": 0.001, "ft-lbf": 0.0013558179}
UNIT_TABLES = {"wob": {"t": 1.0, "klbf": 0.45359237, "kN": 0.1019716}, "rpm": {"rpm": 1.0},
               "discharge": {"gpm": 1.0, "lpm": 0.2641720524, "m3/min": 264.1720524, "bbl/min": 42.0},
               "spp": {"psi": 1.0, "bar": 14.5037738, "kg/cm2": 14.2233433, "kPa": 0.1450377, "MPa": 145.0377377}}
LEVEL_PTS = {"Normal": 0.0, "Watch": 50.0, "Alert": 100.0}
SCORE_METHOD = ("Dysfunction indicator score = highest indicator level (Normal 0, Watch 50, Alert 100) + 10 per additional raised indicator, max 100; "
                "needs at least 2 evaluable indicators. Not a probability.")
ROTARY = "DRILLING_ROTARY"


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(v, d=2):
    return None if v is None else round(v, d)


def _mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def _median(v):
    v = [x for x in v if x is not None]
    return statistics.median(v) if v else None


def doc_mm(rop, rpm, rpm_on=10.0):
    """Depth of cut [mm/rev]; None for zero/low RPM (slide) or missing inputs."""
    if rop is None or rpm is None or rpm < rpm_on or rop < 0:
        return None
    return rop * 1000.0 / (rpm * 60.0)


def mse_mpa(entry, cfg):
    v = mse_psi(entry, cfg)
    return None if v is None else v * PSI_MPA


# ------------------------------------------------------------------ bits
IADC_ROLLER = re.compile(r"^[1-8][1-4][1-9][A-Z]?$")
IADC_FIXED = re.compile(r"^[MS][1-8][1-4][1-4]$")


def iadc_check(code: Optional[str], bit_type: Optional[str]) -> Dict[str, Any]:
    """IADC classification code vs bit type: roller-cone = 3 digits (series 1-8, type 1-4, feature 1-9);
    fixed cutter (PDC / diamond) = body M|S, cutter density 1-8, size 1-4, profile 1-4 (e.g. M323)."""
    if not code:
        return {"code": None, "valid": None, "reason": "No IADC code in the bit record"}
    c = str(code).strip().upper().replace(" ", "")
    t = (bit_type or "").lower()
    fixed = any(k in t for k in ("pdc", "diamond", "fixed", "impreg"))
    roller = any(k in t for k in ("roller", "tricone", "cone", "tci", "mill"))
    if not fixed and not roller:
        return {"code": c, "valid": None, "reason": "Bit type not recorded - code applicability not checked"}
    ok = bool(IADC_FIXED.match(c)) if fixed else bool(IADC_ROLLER.match(c))
    return {"code": c, "valid": ok, "reason": None if ok else f"Code format is not a {'fixed-cutter' if fixed else 'roller-cone'} IADC code"}


def parse_dull(grade: Optional[str]) -> Optional[Dict[str, Any]]:
    """IADC dull grade I-O-DC-L-B-G-OC-RP. Wear % = max(inner, outer cutting-structure grade) / 8 x 100 (derived from the record)."""
    if not grade:
        return None
    parts = [p.strip().upper() for p in re.split(r"[-/ ]+", str(grade).strip()) if p.strip()]
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return {"grade": grade, "valid": False, "reason": "Not an IADC dull grade (I-O-DC-L-B-G-OC-RP)"}
    i, o = int(parts[0]), int(parts[1])
    if not (0 <= i <= 8 and 0 <= o <= 8):
        return {"grade": grade, "valid": False, "reason": "Inner/outer grade must be 0-8"}
    return {"grade": "-".join(parts), "valid": True, "inner": i, "outer": o, "dull_char": parts[2] if len(parts) > 2 else None,
            "gauge": parts[5] if len(parts) > 5 else None, "reason_pulled": parts[7] if len(parts) > 7 else None,
            "wear_pct": round(100 * max(i, o) / 8, 0)}


def bit_runs(records: List[Dict[str, Any]], now: float) -> List[Dict[str, Any]]:
    """Run boundaries from bit / BHA records: a run starts at the first record of a bit (bit run no. or serial);
    a later record of the same bit with an IADC dull grade ends it (pull-out); otherwise the next bit's first
    record ends it; the latest bit without a dull grade is in hole (end = now)."""
    eq = sorted((r for r in records if r.get("kind") == "equipment" and r.get("event_time") is not None), key=lambda r: r["event_time"])
    runs: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for r in eq:
        p = r.get("payload") or {}
        key = str(p.get("bit_run") or p.get("serial") or f"rec{r.get('id')}")
        if key not in runs:
            runs[key] = {"key": key, "start": r["event_time"], "md_in": r.get("md"), "info": dict(p), "dull": None, "end": None, "md_out": None,
                         "simulated": r.get("source") == "demo", "in_hole": True}
            order.append(key)
        else:
            run = runs[key]
            for k, v in p.items():
                if v not in (None, "") and k != "dull_grade":
                    run["info"].setdefault(k, v)
        if p.get("dull_grade"):
            run = runs[key]
            run["dull"] = parse_dull(p["dull_grade"])
            run["end"], run["md_out"], run["in_hole"] = r["event_time"], r.get("md"), False
    out = []
    for i, k in enumerate(order):
        run = runs[k]
        nxt = runs[order[i + 1]]["start"] if i + 1 < len(order) else None
        if run["end"] is None and nxt is not None:
            run["end"], run["in_hole"] = nxt, False
            run["end_basis"] = "next bit record (no dull grade recorded)"
        elif run["end"] is not None:
            run["end_basis"] = "dull-grade record (pull-out)"
        else:
            run["end"], run["end_basis"] = now, "in hole"
        info = run["info"]
        run["iadc"] = iadc_check(info.get("iadc_code"), info.get("bit_type"))
        run["label"] = f"Bit {info.get('bit_run') or k}" + (f" · {info.get('bit_size_in')}\"" if info.get("bit_size_in") else "")
        out.append(run)
    return out


def run_stats(rows, ops, cfg, tqf, a, b):
    """Footage, on-bottom hours and averages for rows of a run window [a, b] (same validation as rop_analysis)."""
    idx = [i for i, r in enumerate(rows) if a <= r["t"] <= b]
    if len(idx) < 3:
        return None
    sub, sops = [rows[i] for i in idx], [ops[i] for i in idx]
    ra = rop_analysis(sub, sops, cfg)
    dr = [r for r, o in zip(sub, sops) if o in DRILLING]
    bins = ra["by_depth"]
    mse = [mse_mpa(e, cfg) for e in bins]
    return {"footage_m": ra["footage_drilling_m"], "on_bottom_h": _r((ra["drilling_s"] or 0) / 3600, 2), "rop_mph": ra["on_bottom_rop_mph"],
            "wob_t": _r(_mean([r.get("wob") for r in dr]), 1), "rpm": _r(_mean([r.get("rpm") for r in dr]), 0),
            "torque_knm": _r(_mean([r["torque"] * tqf for r in dr if r.get("torque") is not None]), 1) if tqf else None,
            "mse_mpa": _r(_median(mse), 1), "depth_min": _r(min((r["depth"] for r in sub if r.get("depth") is not None), default=None), 1),
            "depth_max": _r(max((r["depth"] for r in sub if r.get("depth") is not None), default=None), 1), "bins": bins,
            "rejected_steps": ra["rejected_depth_steps"], "resets": len(ra["depth_resets"])}


# ------------------------------------------------------------------ time-binned drilling series
def time_bins(rows, ops, cfg, tqf, a, b, nb=72):
    """Per time bin: on-bottom ROP (footage while drilling / drilling time, >= 60 s drilling), parameter means over
    drilling samples, MSE and DOC from the bin means. Non-drilling bins are None (not zero)."""
    dt = (b - a) / nb
    times = [r["t"] for r in rows]
    out = []
    gap = cfg["gap_s"]
    max_rate = cfg["max_rop_mph"] / 3600.0
    for k in range(nb):
        t0, t1 = a + k * dt, a + (k + 1) * dt
        i0, i1 = bisect.bisect_left(times, t0), bisect.bisect_left(times, t1)
        foot = secs = 0.0
        for i in range(max(i0, 1), i1):
            d0, d1, step = rows[i - 1].get("depth"), rows[i].get("depth"), times[i] - times[i - 1]
            if ops[i - 1] in DRILLING and 0 < step <= gap:
                secs += step
                if d0 is not None and d1 is not None and 0 < d1 - d0 <= max_rate * step + 0.05:
                    foot += d1 - d0
        dr = [rows[i] for i in range(i0, i1) if ops[i] in DRILLING]
        rot = [rows[i] for i in range(i0, i1) if ops[i] == ROTARY]
        item = {"t": round(t0 + dt / 2)}
        if secs >= 60 and dr:
            rop = foot / (secs / 3600)
            e = {"t": t0, "wob": _mean([r.get("wob") for r in dr]), "rpm": _mean([r.get("rpm") for r in rot]) if rot else None,
                 "torque": _mean([r.get("torque") for r in rot]) if rot else None, "rop": rop}
            item.update({"rop": _r(rop, 2), "wob": _r(e["wob"], 2), "rpm": _r(e["rpm"], 1), "spp": _r(_mean([r.get("spp") for r in dr]), 0),
                         "flow": _r(_mean([r.get("flow_in") for r in dr]), 0), "torque_knm": _r(e["torque"] * tqf, 2) if (tqf and e["torque"] is not None) else None,
                         "mse_mpa": _r(mse_mpa(e, cfg), 1) if rot else None, "doc": _r(doc_mm(rop, e["rpm"], cfg.get("rpm_on") or 10), 2) if rot else None,
                         "sensor_rop": _r(_mean([r.get("rop") for r in dr]), 2), "drill_s": round(secs), "rotary_share": round(len(rot) / len(dr), 2)})
        out.append(item)
    return out


# ------------------------------------------------------------------ observed map, sensitivity, scenario
def comparable_bins(bins, cfg, tqf, hole_in=None):
    out = []
    for e in bins:
        if e.get("mode") != "rotary" or e.get("wob") is None or e.get("rpm") is None or e.get("rop") is None or (e.get("rpm") or 0) < (cfg.get("rpm_on") or 10):
            continue
        out.append({"md": e["depth"], "t": e["t"], "rop": e["rop"], "wob": e["wob"], "rpm": e["rpm"], "flow": e.get("flow_in"), "spp": e.get("spp"),
                    "torque_knm": e["torque"] * tqf if (tqf and e.get("torque") is not None) else None, "mse_mpa": _r(mse_mpa(e, cfg), 1),
                    "doc": _r(doc_mm(e["rop"], e["rpm"], cfg.get("rpm_on") or 10), 2)})
    return out


def observed_map(cb, min_n=30, grid=6, min_cell=3):
    if len(cb) < min_n:
        return {"available": False, "reason": f"Needs >= {min_n} comparable rotary-drilling depth intervals in the current section and bit run ({len(cb)} available)."}
    w = [x["wob"] for x in cb]
    r = [x["rpm"] for x in cb]
    w0, w1, r0, r1 = min(w), max(w), min(r), max(r)
    if w1 - w0 < 0.5 or r1 - r0 < 5:
        return {"available": False, "reason": "WOB/RPM barely varied in the comparable data - no map can be drawn."}
    dw, dr = (w1 - w0) / grid, (r1 - r0) / grid
    cells: Dict[tuple, List[float]] = {}
    for x in cb:
        i, j = min(grid - 1, int((x["wob"] - w0) / dw)), min(grid - 1, int((x["rpm"] - r0) / dr))
        cells.setdefault((i, j), []).append(x["rop"])
    out = [{"wob0": _r(w0 + i * dw), "wob1": _r(w0 + (i + 1) * dw), "rpm0": _r(r0 + j * dr, 1), "rpm1": _r(r0 + (j + 1) * dr, 1),
            "rop": _r(statistics.median(v), 1), "n": len(v)} for (i, j), v in cells.items() if len(v) >= min_cell]
    return {"available": bool(out), "cells": out, "n": len(cb), "wob": [_r(w0), _r(w1)], "rpm": [_r(r0, 0), _r(r1, 0)],
            "method": f"Median on-bottom ROP of 1-m rotary intervals per WOB x RPM cell (>= {min_cell} intervals per cell); observed association, not a prediction",
            "reason": None if out else "No cell has enough intervals."}


def sensitivity(cb, min_n=30):
    """Standardised OLS coefficients of ROP on WOB, RPM and flow (association). SPP (a response to flow) and DOC (derived
    from ROP) are excluded to avoid circularity."""
    import numpy as np
    keys = [("wob", "WOB"), ("rpm", "RPM"), ("flow", "Flow")]
    data = [x for x in cb if all(x.get(k) is not None for k, _ in keys)]
    excluded = [{"key": "spp", "label": "SPP", "reason": "pressure responds to flow and depth - not an independent control"},
                {"key": "doc", "label": "DOC", "reason": "derived from ROP - circular"}]
    if len(data) < min_n:
        return {"available": False, "reason": f"Needs >= {min_n} comparable rotary intervals with WOB, RPM and flow ({len(data)} available).", "excluded": excluded}
    X = np.array([[x[k] for k, _ in keys] for x in data], dtype=float)
    y = np.array([x["rop"] for x in data], dtype=float)
    sd = X.std(axis=0)
    usable = [i for i in range(len(keys)) if X[:, i].mean() and sd[i] / abs(X[:, i].mean()) >= 0.02]
    if not usable or y.std() == 0:
        return {"available": False, "reason": "Parameters did not vary enough (coefficient of variation < 2 %) to estimate associations.", "excluded": excluded}
    Z = (X[:, usable] - X[:, usable].mean(axis=0)) / sd[usable]
    zy = (y - y.mean()) / y.std()
    corr = np.corrcoef(Z, rowvar=False) if len(usable) > 1 else np.array([[1.0]])
    cond = float(np.linalg.cond(corr)) if len(usable) > 1 else 1.0
    beta, *_ = np.linalg.lstsq(np.c_[Z, np.ones(len(zy))], zy, rcond=None)
    pred = np.c_[Z, np.ones(len(zy))] @ beta
    r2 = 1 - float(((zy - pred) ** 2).sum()) / float((zy ** 2).sum())
    items = []
    for j, i in enumerate(usable):
        items.append({"key": keys[i][0], "label": keys[i][1], "beta": round(float(beta[j]), 3), "abs": round(abs(float(beta[j])), 3)})
    for i, (k, lab) in enumerate(keys):
        if i not in usable:
            items.append({"key": k, "label": lab, "beta": None, "abs": None, "reason": "did not vary (CV < 2 %)"})
    items.sort(key=lambda x: -(x["abs"] or -1))
    return {"available": True, "items": items, "r2": round(r2, 2), "n": len(data), "condition": round(cond, 1), "collinear": cond > 30, "excluded": excluded,
            "method": "Ordinary least squares on standardised variables (z-scores) of 1-m rotary intervals, current section and bit run; "
                      "|beta| = change in ROP (in SD) per 1 SD change of the parameter, others held constant. Association only - not causal."}


def scenario_setpoints(cb, env, cfg, min_n=20):
    if len(cb) < min_n:
        return {"available": False, "reason": f"Needs >= {min_n} comparable rotary intervals ({len(cb)} available)."}
    q = sorted(x["rop"] for x in cb)[int(0.75 * (len(cb) - 1))]
    top = [x for x in cb if x["rop"] >= q]
    items = []
    for key, lab, unit in (("wob", "WOB", "t"), ("rpm", "RPM", "rpm"), ("flow", "Flow", "gpm"), ("spp", "SPP", "psi"), ("doc", "DOC", "mm/rev")):
        v = _median([x.get(key) for x in top])
        rng = env.get({"flow": "flow_in"}.get(key, key)) or {}
        lo, hi = rng.get("min"), rng.get("max")
        clipped = v
        if v is not None:
            if lo is not None and v < lo:
                clipped = lo
            if hi is not None and v > hi:
                clipped = hi
        items.append({"key": key, "label": lab, "unit": unit, "observed": _r(v, 2), "scenario": _r(clipped, 2), "clipped": clipped != v,
                      "range": rng or None, "response": key in ("spp", "doc")})
    return {"available": True, "items": items, "scenario_rop": _r(_median([x["rop"] for x in top]), 1), "n_top": len(top), "n": len(cb), "q75_rop": _r(q, 1),
            "method": "Median parameters of the best-quartile on-bottom ROP intervals (comparable rotary data), limited to the approved envelope. "
                      "SPP and DOC are responses, shown for reference. Scenario values are observations, not a validated prediction."}


# ------------------------------------------------------------------ dysfunction
def _level(v, watch, alert):
    if v is None:
        return None, "Unknown"
    if watch is None and alert is None:
        return None, "No limit set"
    if alert is not None and v >= alert:
        return "Alert", "Alert"
    if watch is not None and v >= watch:
        return "Watch", "Watch"
    return "Normal", "Normal"


def window_indicators(hr_rows, ops_at, cfg, tqf, win_s):
    """Indicator values per window (rotary drilling for RPM/torque; steady pumping for SPP/flow)."""
    if not hr_rows:
        return []
    t0 = hr_rows[0]["t"]
    groups: Dict[int, List[Dict[str, Any]]] = {}
    for r in hr_rows:
        groups.setdefault(int((r["t"] - t0) // win_s), []).append(r)
    rpm_on, flow_on = cfg.get("rpm_on") or 10, cfg.get("flow_on") or 50
    out = []
    for k in sorted(groups):
        g = groups[k]
        if len(g) < 5:
            continue
        mid = g[len(g) // 2]["t"]
        op = ops_at(mid)
        item = {"t": round(t0 + (k + 0.5) * win_s, 1), "op": op, "n": len(g), "bit_md": g[-1].get("bit_depth")}
        rpm = [r["rpm"] for r in g if r.get("rpm") is not None]
        tq = [r["torque"] * tqf for r in g if r.get("torque") is not None] if tqf else []
        if op == ROTARY and len(rpm) >= 5 and min(rpm) >= 0 and statistics.mean(rpm) >= rpm_on:
            m = statistics.mean(rpm)
            item["ssi"] = round((max(rpm) - min(rpm)) / (2 * m), 3)
            if len(tq) >= 5 and statistics.mean(tq) > 0:
                item["tq_osc"] = round(100 * statistics.pstdev(tq) / statistics.mean(tq), 2)
            item["rpm_mean"], item["tq_mean"] = round(m, 1), round(statistics.mean(tq), 2) if tq else None
        fl = [r["flow_in"] for r in g if r.get("flow_in") is not None]
        sp = [r["spp"] for r in g if r.get("spp") is not None]
        if len(fl) >= 5 and min(fl) > flow_on:
            item["flow_inst"] = round(100 * statistics.pstdev(fl) / statistics.mean(fl), 2)
            if len(sp) >= 5 and (max(fl) - min(fl)) <= 0.05 * max(fl):
                med = statistics.median(sp)
                if med > 0:
                    item["surge"] = round((max(sp) - med) / med, 3)
        out.append(item)
    return out


IND = [("ssi", "Stick-Slip Index (surface)", "", "ssi_watch", "ssi_alert", 2),
       ("tq_osc", "Torque Oscillation", "%", "tqosc_watch", "tqosc_alert", 1),
       ("vib", "Vibration Level (RMS)", "g", "vib_watch", "vib_alert", 2),
       ("surge", "Pressure Surge Index", "", "surge_watch", "surge_alert", 2),
       ("flow_inst", "Flow Instability", "%", "flowinst_watch", "flowinst_alert", 1)]


def events_from(wins, cfg, win_s):
    """Persistence + hysteresis: open when >= watch for `persist` consecutive windows, close when < 0.8 x watch for
    `persist` windows, a data gap (> 2 windows) or a change out of the applicable operation closes the event."""
    persist = int(cfg.get("dysf_persist_windows") or 2)
    out = []
    for key, label, unit, wk, ak, _d in IND:
        watch, alert = cfg.get(wk), cfg.get(ak)
        if watch is None:
            continue
        ev, above, below, prev_t = None, 0, 0, None
        for w in wins:
            v = w.get(key)
            if prev_t is not None and w["t"] - prev_t > 2.5 * win_s and ev:
                ev["end"], ev["closed_by"] = prev_t, "data gap"
                out.append(ev)
                ev, above = None, 0
            prev_t = w["t"]
            if v is None:
                if ev:
                    ev["end"], ev["closed_by"] = w["t"], "operation changed / not applicable"
                    out.append(ev)
                    ev = None
                above = below = 0
                continue
            if ev is None:
                above = above + 1 if v >= watch else 0
                if above >= persist:
                    ev = {"key": key, "label": label, "unit": unit, "start": w["t"] - (persist - 0.5) * win_s, "end": None, "peak": v, "md": w.get("bit_md"),
                          "watch": watch, "alert": alert, "n": persist}
            else:
                ev["peak"] = max(ev["peak"], v)
                ev["n"] += 1
                below = below + 1 if v < 0.8 * watch else 0
                if below >= persist:
                    ev["end"], ev["closed_by"] = w["t"], "below clear level"
                    out.append(ev)
                    ev, above, below = None, 0, 0
        if ev:
            ev["status"] = "Active"
            out.append(ev)
    for e in out:
        e.setdefault("status", "Closed")
        e["severity"] = "High" if e["alert"] is not None and e["peak"] >= e["alert"] else "Medium"
        e["duration_s"] = round((e["end"] or (wins[-1]["t"] if wins else e["start"])) - e["start"])
        e["evidence"] = (f"{e['label']} peak {e['peak']}{(' ' + e['unit']) if e['unit'] else ''} vs watch {e['watch']}"
                         + (f" / alert {e['alert']}" if e["alert"] is not None else "") + f"; {e['n']} windows of {win_s:.0f} s")
        e["method"] = f"window index, persistence {persist} windows, hysteresis clear < 0.8 x watch"
    out.sort(key=lambda e: -e["start"])
    return out


def spectrum(wave):
    """Single-sided amplitude spectrum (g) of a uniformly sampled acceleration record, Hann window (coherent gain corrected)."""
    import numpy as np
    if not wave or not wave.get("g") or not wave.get("fs"):
        return None
    x = np.asarray(wave["g"], dtype=float)
    n = len(x)
    if n < 256:
        return None
    x = x - x.mean()
    w = np.hanning(n)
    amp = 2 * np.abs(np.fft.rfft(x * w)) / w.sum()
    f = np.fft.rfftfreq(n, 1 / wave["fs"])
    fmax = min(wave["fs"] / 2, wave.get("fmax") or wave["fs"] / 2)
    keep = f <= fmax
    f, amp = f[keep], amp[keep]
    step = max(1, len(f) // 400)
    pts = [{"f": round(float(f[i]), 2), "a": round(float(amp[i:i + step].max()), 4)} for i in range(0, len(f), step)]
    peaks = sorted(({"f": round(float(f[i]), 1), "a": round(float(amp[i]), 4)} for i in range(1, len(f) - 1) if amp[i] >= amp[i - 1] and amp[i] >= amp[i + 1]),
                   key=lambda p: -p["a"])[:5]
    return {"points": pts, "fs": wave["fs"], "n": n, "df": round(wave["fs"] / n, 3), "fmax": fmax, "window": "Hann", "rms_g": round(float(np.sqrt((x ** 2).mean())), 4),
            "peaks": peaks, "t": wave.get("t"), "sensor": wave.get("sensor"), "simulated": bool(wave.get("simulated"))}


# ------------------------------------------------------------------ main
def build(rows, ops, analysis, records, programme, cfg, anomaly, hr, wave, offsets, now, simulated, run_data=None):
    if not rows:
        return {"available": False, "reason": "No samples in the selected period."}
    start, stop = analysis["start"], analysis["stop"]
    tqf = TQ.get(cfg.get("torque_unit"))
    rpm_on = cfg.get("rpm_on") or 10
    latest = rows[-1]
    latest_age = None if simulated else max(0.0, now - latest["t"])
    stale = latest_age is not None and latest_age > (cfg.get("health_stale_s") or 60.0)
    rop = analysis.get("rop") or {}
    hole_md = latest.get("depth")
    sec = section_at(programme, hole_md) if programme else None
    env = {}
    if sec:
        for key, tbl, mkey in (("wob", "wob", "wob"), ("rpm", "rpm", "rpm"), ("discharge", "discharge", "flow_in"), ("spp", "spp", "spp")):
            env[mkey] = range_in(sec.get(key), UNIT_TABLES[tbl])
    if cfg.get("torque_limit_knm") is not None:
        env["torque"] = {"min": None, "max": cfg["torque_limit_knm"], "source": "configured torque limit"}
    if cfg.get("doc_min_mmrev") is not None or cfg.get("doc_max_mmrev") is not None:
        env["doc"] = {"min": cfg.get("doc_min_mmrev"), "max": cfg.get("doc_max_mmrev"), "source": "configured DOC limits"}
    tr = (cfg.get("targets") or {}).get("target_rop")
    if tr is not None:
        env["rop"] = {"min": tr, "max": None, "source": "approved target ROP"}

    # ---------------- current values (last 30 min of drilling)
    drill_idx = [i for i in range(len(rows)) if ops[i] in DRILLING]
    last_drill_t = rows[drill_idx[-1]]["t"] if drill_idx else None
    rec = [i for i in drill_idx if rows[i]["t"] >= last_drill_t - 1800] if drill_idx else []
    rec_rot = [i for i in rec if ops[i] == ROTARY]
    cur_ra = rop_analysis([rows[i] for i in range(len(rows)) if last_drill_t and rows[i]["t"] >= last_drill_t - 1800],
                          [ops[i] for i in range(len(rows)) if last_drill_t and rows[i]["t"] >= last_drill_t - 1800], cfg) if drill_idx else None
    m = lambda key, idx, f=1.0: _r(_mean([rows[i][key] * f for i in idx if rows[i].get(key) is not None]), 2)  # noqa: E731
    cur_bins = (cur_ra or {}).get("by_depth") or []
    cur = {"drilling_now": bool(ops) and ops[-1] in DRILLING, "op": ops[-1] if ops else None, "last_drill_t": last_drill_t,
           "rop_sensor": _r(latest.get("rop"), 1) if ops and ops[-1] in DRILLING else None,
           "rop_on_bottom_30": (cur_ra or {}).get("on_bottom_rop_mph"), "rop_on_bottom_period": rop.get("on_bottom_rop_mph"),
           "wob": m("wob", rec), "rpm": m("rpm", rec_rot), "torque_knm": m("torque", rec_rot, tqf) if tqf else None, "spp": m("spp", rec), "flow": m("flow_in", rec),
           "mse_mpa": _r(_median([mse_mpa(e, cfg) for e in cur_bins if e.get("mode") == "rotary"]), 1),
           "doc": _r(_median([doc_mm(e["rop"], e.get("rpm"), rpm_on) for e in cur_bins if e.get("mode") == "rotary"]), 2),
           "bit_md": latest.get("bit_depth"), "hole_md": hole_md}
    covered = (analysis.get("quality") or {}).get("covered_s")
    cur["rop_interval"] = _r(rop.get("footage_m") / (covered / 3600), 2) if covered and rop.get("footage_m") is not None else None
    cur["drill_share_pct"] = _r(100 * (rop.get("drilling_s") or 0) / covered, 1) if covered else None
    reasons = {}
    if not tqf:
        reasons["torque"] = "Torque tag unit not verified (Configure › Thresholds › Depth, ROP & MSE)."
    if cur["mse_mpa"] is None:
        reasons["mse"] = reasons.get("torque") or ("WOB and RPM units are not engineering-confirmed (Configure › Data source › Sensor unit verification)."
                                                    if cfg.get("_mse_units_ok") is False else "Needs rotary drilling with bit size (bit record) in the last 30 min of drilling.")
    if cur["doc"] is None:
        reasons["doc"] = "Needs rotary drilling (RPM >= threshold) in the last 30 min of drilling."
    # roadmap
    road = []
    for key, lab, unit, val in (("wob", "WOB", "t", cur["wob"]), ("rpm", "RPM", "rpm", cur["rpm"]), ("flow_in", "Flow", "gpm", cur["flow"]),
                                ("spp", "SPP", "psi", cur["spp"]), ("torque", "Torque", "kNm", cur["torque_knm"]), ("rop", "ROP (on-bottom, 30 min)", "m/hr", cur["rop_on_bottom_30"])):
        r = env.get(key)
        lo, hi = (r or {}).get("min"), (r or {}).get("max")
        # approved ranges apply to drilling: not judged when the last drilling was more than 15 min ago
        not_drilling = key != "rop" and (cur.get("last_drill_t") is None or (rows and rows[-1]["t"] - cur["last_drill_t"] > 900))
        st = ("Not drilling" if not_drilling and val is not None and (lo is not None or hi is not None) else
              "No data" if val is None else "No approved range" if (lo is None and hi is None)
              else "Below" if lo is not None and val < lo else "Above" if hi is not None and val > hi else "In range")
        road.append({"key": key, "label": lab, "unit": unit, "current": val, "min": lo, "max": hi, "status": st,
                     "source": (r or {}).get("source") or ("approved programme range" if r else None)})
    # envelope compliance over the period (drilling samples)
    comp = []
    for key in ("wob", "rpm", "flow_in"):
        r = env.get(key)
        if not r:
            continue
        vals = [rows[i][key] for i in drill_idx if rows[i].get(key) is not None and (key != "rpm" or ops[i] == ROTARY)]
        if vals:
            comp.append(sum(1 for v in vals if (r.get("min") is None or v >= r["min"]) and (r.get("max") is None or v <= r["max"])) / len(vals))
    # this well's section benchmark (75th percentile of 1-m on-bottom ROP in the section, current period's bins)
    bins_all = rop.get("by_depth") or []
    sec_bins = [e for e in bins_all if sec is None or ((_num(sec.get("md_from")) or 0) <= e["depth"] <= (_num(sec.get("md_to")) or 1e9))]
    p75 = sorted(e["rop"] for e in sec_bins)[int(0.75 * (len(sec_bins) - 1))] if len(sec_bins) >= 8 else None
    hyd = (run_data or {}).get("bit_share_pct")
    perf_ind = [
        {"key": "envelope", "label": "Time within approved envelope", "value": _r(100 * min(comp), 0) if comp else None,
         "basis": "share of drilling samples with WOB, RPM (rotary) and flow inside the approved section ranges (lowest of the three)",
         "reason": None if comp else "No approved section ranges"},
        {"key": "onbottom", "label": "On-bottom time share", "value": cur["drill_share_pct"], "basis": "drilling time ÷ covered time in the period",
         "reason": None if cur["drill_share_pct"] is not None else "No data"},
        {"key": "rop_p75", "label": "ROP vs section P75 (this well)", "value": _r(min(100.0, 100 * cur["rop_on_bottom_30"] / p75), 0) if (p75 and cur["rop_on_bottom_30"] is not None) else None,
         "basis": f"on-bottom ROP (30 min) ÷ 75th-percentile 1-m ROP in the section ({_r(p75, 1)} m/hr), capped at 100", "reason": None if p75 else "Needs >= 8 drilled 1-m intervals in the section"},
        {"key": "bit_share", "label": "Bit hydraulic share", "value": hyd, "basis": "modelled bit-nozzle loss ÷ measured SPP (hydraulics model)",
         "reason": None if hyd is not None else "Needs pumping with mud check and nozzle TFA"},
    ]

    # ---------------- series, comparable data, map, sensitivity, scenario
    series = time_bins(rows, ops, cfg, tqf, start, stop)
    raw = []
    step = max(1, len(rows) // 360)
    for i in range(0, len(rows), step):
        r = rows[i]
        raw.append({"t": r["t"], "wob": r.get("wob"), "rpm": r.get("rpm"), "spp": r.get("spp"), "flow": r.get("flow_in"), "rop_sensor": r.get("rop"),
                    "torque_knm": _r(r["torque"] * tqf, 2) if (tqf and r.get("torque") is not None) else None, "op": ops[i]})
    runs = (run_data or {}).get("runs") or []
    cur_run = next((r for r in runs if r["in_hole"]), runs[-1] if runs else None)
    comp_src = (cur_run or {}).get("stats", {}).get("bins") if cur_run and cur_run.get("stats") else bins_all
    hole_in = _num(((cur_run or {}).get("info") or {}).get("bit_size_in"))
    if sec:
        comp_src = [e for e in comp_src if (_num(sec.get("md_from")) or 0) <= e["depth"] <= (_num(sec.get("md_to")) or 1e9)]
    cb = comparable_bins(comp_src, cfg, tqf, hole_in)
    omap = observed_map(cb)
    sens = sensitivity(cb)
    scen = scenario_setpoints(cb, env, cfg)
    cost = None
    rem = (_num(sec.get("md_to")) - hole_md) if sec and hole_md is not None and _num(sec.get("md_to")) else None
    cpd, fpd = cfg.get("cost_per_day"), cfg.get("fuel_l_per_day")
    cost = {"remaining_m": _r(rem, 0), "rop_current": cur["rop_on_bottom_30"] or cur["rop_on_bottom_period"], "rop_scenario": scen.get("scenario_rop") if scen.get("available") else None,
            "cost_per_day": cpd, "fuel_l_per_day": fpd, "currency": cfg.get("cost_currency"),
            "assumptions": ["Constant ROP over the remaining section footage", "On-bottom drilling time only (connections, trips, NPT excluded)",
                            f"Cost = days × configured spread cost ({cpd if cpd is not None else 'not set'} per day)",
                            f"Fuel = days × configured fuel use ({fpd if fpd is not None else 'not set'} L per day)",
                            "Scenario ROP = median ROP of the best-quartile comparable intervals (observed, not predicted)"],
            "reason": None if rem else "Needs the current section end depth in the well programme."}

    # ---------------- bit
    bit = None
    if runs:
        for r in runs:
            r["wear"] = r["dull"]["wear_pct"] if r.get("dull") and r["dull"].get("valid") else None
        wear_pts = [{"label": r["label"], "t": r["end"], "md": r["md_out"], "wear_pct": r["wear"], "grade": (r.get("dull") or {}).get("grade")} for r in runs if r["wear"] is not None]
        health = None
        if cur_run and cur_run["in_hole"]:
            st = cur_run.get("stats") or {}
            b = st.get("bins") or []
            ms = [(e["depth"], mse_mpa(e, cfg)) for e in b if e.get("mode") == "rotary" and mse_mpa(e, cfg)]
            ratio = None
            if len(ms) >= 20:
                first, last = [v for _, v in ms[:10]], [v for _, v in ms[-10:]]
                ratio = _r(statistics.median(last) / statistics.median(first), 2)
            health = {"status": "Not assessed", "tone": "muted", "wear_pct": None,
                      "text": "Bit in hole: wear is recorded from the IADC dull grade at pull-out; no validated in-hole wear estimate.",
                      "mse_ratio": ratio, "mse_note": "MSE last 10 m ÷ first 10 m of the run (association with dulling, formation or parameters - not a wear measurement)" if ratio else None}
        elif cur_run and cur_run.get("dull"):
            d = cur_run["dull"]
            if d.get("valid"):
                w = d["wear_pct"]
                health = {"status": "Low wear" if w <= 25 else "Moderate wear" if w <= 50 else "High wear", "tone": "ok" if w <= 25 else "warn" if w <= 50 else "bad",
                          "wear_pct": w, "text": f"IADC dull grade {d['grade']} (cutting structure {max(d['inner'], d['outer'])}/8)."}
        events = []
        for r in runs:
            events.append({"t": r["start"], "md": r["md_in"], "event": f"{r['label']} in", "remarks": f"{r['info'].get('bit_type') or ''} {r['info'].get('serial') or ''}".strip(), "run": r["key"]})
            if r.get("dull"):
                events.append({"t": r["end"], "md": r["md_out"], "event": f"{r['label']} out - dull {r['dull']['grade']}", "remarks": r["dull"].get("reason") or f"reason pulled {r['dull'].get('reason_pulled') or '-'}", "run": r["key"]})
        if cur_run:
            for e in (anomaly or {}).get("events") or []:
                if cur_run["start"] <= e["start"] <= cur_run["end"] and e["key"] in ("torque", "wob", "spp", "rpm"):
                    events.append({"t": e["start"], "md": None, "event": f"{e['label']} {'rise' if e['direction'] == 'high' else 'drop'} ({e['level']})", "remarks": "ROBUST-Z anomaly - verify", "run": cur_run["key"]})
            for f in (programme or {}).get("formations") or []:
                top = _num(f.get("top_md"))
                st = cur_run.get("stats") or {}
                if top and st.get("depth_min") is not None and st["depth_min"] < top <= (st.get("depth_max") or 0):
                    events.append({"t": None, "md": top, "event": f"Formation top {f.get('name')}", "remarks": "planned top (programme)", "run": cur_run["key"]})
        events.sort(key=lambda e: -(e["t"] or 0))
        comp_rows = []
        if cur_run:
            ci = cur_run["info"]
            for r in runs:
                if r is cur_run or not r.get("stats"):
                    continue
                same = _num(r["info"].get("bit_size_in")) == _num(ci.get("bit_size_in")) and (r["info"].get("bit_type") or "").lower() == (ci.get("bit_type") or "").lower()
                comp_rows.append({"label": r["label"], "comparable": same, "reason": None if same else "different bit size or type",
                                  **{k: r["stats"].get(k) for k in ("rop_mph", "mse_mpa", "footage_m", "on_bottom_h")}, "source": "this well"})
            st = cur_run.get("stats") or {}
            if st.get("depth_min") is not None and offsets:
                a_, b_ = st["depth_min"], st["depth_max"]
                for o in offsets:
                    pts = [x for x in o["rows"] if a_ <= (x.get("md") or -1) <= b_ and x.get("rop") is not None]
                    same = pts and all(_num(x.get("hole_in")) == _num(ci.get("bit_size_in")) for x in pts) and all((x.get("bit_type") or "").lower() == (ci.get("bit_type") or "").lower() for x in pts)
                    comp_rows.append({"label": o["name"], "comparable": bool(same), "reason": None if same else ("no data over this interval" if not pts else "different bit size or type"),
                                      "rop_mph": _r(_mean([x["rop"] for x in pts]), 1) if pts else None, "mse_mpa": None, "footage_m": _r(b_ - a_, 0) if same else None,
                                      "on_bottom_h": None, "source": "offset (simulated)" if o.get("simulated") else "offset"})
        bit = {"runs": [{**{k: v for k, v in r.items() if k != "stats"}, "stats": {k: v for k, v in (r.get("stats") or {}).items() if k != "bins"}} for r in runs],
               "current": cur_run["key"] if cur_run else None, "wear_points": wear_pts, "health": health, "events": events[:20], "comparison": comp_rows,
               "trend": (run_data or {}).get("run_trend") or [], "scatter": [{"md": e["depth"], "rop": e["rop"], "wob": e.get("wob")} for e in ((cur_run or {}).get("stats") or {}).get("bins") or []][-400:],
               "fit": _fit([(e["wob"], e["rop"]) for e in ((cur_run or {}).get("stats") or {}).get("bins") or [] if e.get("wob") is not None and e.get("mode") == "rotary"]),
               "definitions": {"run_hours": "On-bottom hours = time classified as drilling (rotary + slide) between run start and end",
                               "in_hole_hours": "In-hole time = run end (or now) − run start (bit record time)",
                               "footage": "Validated hole-depth increase while drilling within the run",
                               "wear": "IADC dull grade cutting structure max(inner, outer) ÷ 8, recorded at pull-out"}}

    # ---------------- dysfunction
    dys = _dysfunction(hr, wave, rows, ops, cfg, tqf, stale, rop, env)

    recs = _recommendations(cur, road, perf_ind, dys, bit, scen, reasons, stale, sec)
    return {"available": True, "simulated": simulated, "status_note": "SIMULATED EXAMPLE - NOT VALIDATED" if simulated else None,
            "stale": stale, "latest_t": latest["t"], "start": start, "stop": stop, "section": (sec or {}).get("name"),
            "current": cur, "reasons": reasons, "roadmap": road, "performance": perf_ind, "series": series, "raw": raw,
            "comparable_n": len(cb), "comparable": cb[-400:], "map": omap, "sensitivity": sens, "scenario": scen, "cost": cost,
            "envelope": env, "bit": bit, "dysfunction": dys, "recommendations": recs,
            "goals": ["Maximize ROP within approved envelope", "Minimize MSE", "Stay within approved envelope"],
            "goal": cfg.get("optimization_goal") or "Maximize ROP within approved envelope",
            "definitions": DEFINITIONS}


def _fit(pairs):
    if len(pairs) < 10:
        return None
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in pairs) / sxx
    a = my - b * mx
    ss = sum((y - my) ** 2 for y in ys)
    r2 = 1 - sum((y - (a + b * x)) ** 2 for x, y in pairs) / ss if ss else None
    return {"a": round(a, 3), "b": round(b, 3), "r2": _r(r2, 2), "n": len(pairs), "x0": min(xs), "x1": max(xs),
            "note": "Least-squares line - association only, not a recommendation"}


def _dysfunction(hr, wave, rows, ops, cfg, tqf, stale, rop, env):
    win = cfg.get("dysf_window_s") or 30.0
    max_dt = cfg.get("dysf_max_interval_s") or 1.0
    out = {"window_s": win, "max_interval_s": max_dt, "source": (hr or {}).get("source"), "sample_s": (hr or {}).get("sample_s"),
           "simulated": bool((hr or {}).get("simulated")), "score_method": SCORE_METHOD}
    hr_rows = (hr or {}).get("rows") or []
    ok_rate = hr_rows and (hr.get("sample_s") or 99) <= max_dt
    times = [r["t"] for r in rows]

    def ops_at(t):
        i = bisect.bisect_right(times, t) - 1
        return ops[i] if 0 <= i < len(ops) else None
    wins = window_indicators(hr_rows, ops_at, cfg, tqf, win) if ok_rate else []
    if not ok_rate:
        out["rate_reason"] = (f"Needs torque/RPM/SPP/flow sampled at <= {max_dt:g} s; the historian provides "
                              f"{(hr or {}).get('sample_s') or 'no'} s samples for the last {((hr or {}).get('span_s') or 0) / 60:.0f} min. "
                              "Not computed from averaged data.")
    # vibration windows (demo waveform series) are attached to the windows when provided
    vib_series = (wave or {}).get("rms_series") or []
    if vib_series and wins:
        vt = [v["t"] for v in vib_series]
        for w in wins:
            j = bisect.bisect_left(vt, w["t"])
            for jj in (j - 1, j):
                if 0 <= jj < len(vt) and abs(vt[jj] - w["t"]) <= win:
                    w["vib"] = vib_series[jj]["g"]
    spec = spectrum(wave) if wave else None
    table = []
    for key, label, unit, wk, ak, d in IND:
        vals = [w[key] for w in wins if w.get(key) is not None]
        recent = [w[key] for w in wins[-10:] if w.get(key) is not None]
        cur_v = round(statistics.median(recent), d + 1) if recent else None
        lv, st = _level(cur_v, cfg.get(wk), cfg.get(ak))
        if stale:
            lv, st = None, "Stale"
        reason = None
        if cur_v is None:
            if key == "vib":
                reason = "No vibration sensor (accelerometer waveform) mapped" if not wave else "No waveform in the window"
            elif not ok_rate:
                reason = out.get("rate_reason")
            else:
                reason = "Not applicable now (needs rotary drilling)" if key in ("ssi", "tq_osc") else "Not applicable now (needs steady pumping)"
        table.append({"key": key, "label": label, "unit": unit, "current": cur_v, "watch": cfg.get(wk), "alert": cfg.get(ak), "level": lv, "status": st, "reason": reason, "n": len(vals)})
    table.append({"key": "bounce", "label": "Bit Bounce", "unit": "", "current": None, "level": None, "status": "Not evaluated",
                  "reason": "Needs downhole axial acceleration or high-rate downhole WOB; surface WOB averages cannot show bit bounce."})
    table.append({"key": "whirl", "label": "Whirl (lateral)", "unit": "", "current": None, "level": None, "status": "Not evaluated",
                  "reason": "Needs downhole lateral acceleration."})
    avail = [t for t in table if t["level"] in LEVEL_PTS]
    raised = sorted((LEVEL_PTS[t["level"]] for t in avail if LEVEL_PTS[t["level"]] > 0), reverse=True)
    score = min(100.0, (raised[0] if raised else 0.0) + 10.0 * max(0, len(raised) - 1)) if len(avail) >= 2 else None
    out.update({"windows": wins, "table": table, "score": score,
                "band": None if score is None else ("High" if score >= 60 else "Elevated" if score >= 25 else "Low"),
                "events": events_from(wins, cfg, win) if not stale else [], "spectrum": spec,
                "spectrum_reason": None if spec else ("Accelerometer record not taken: not rotating on bottom at the end of the window." if wave
                                                     else "No uniformly sampled accelerometer waveform is available - a spectrum is not computed from historian averages."),
                "scatter_tq_rpm": [{"rpm": w["rpm_mean"], "tq": w["tq_mean"]} for w in wins if w.get("rpm_mean") is not None and w.get("tq_mean") is not None],
                "hr_points": [{"rpm": r.get("rpm"), "tq": _r(r["torque"] * tqf, 2)} for r in hr_rows[:: max(1, len(hr_rows) // 1200)]
                              if tqf and r.get("rpm") is not None and r.get("torque") is not None and ops_at(r["t"]) == ROTARY] if ok_rate else [],
                "wob_rop": [{"wob": e["wob"], "rop": e["rop"]} for e in (rop.get("by_depth") or []) if e.get("wob") is not None and e.get("mode") == "rotary"][-500:],
                "wob_range": env.get("wob"),
                "definitions": {
                    "ssi": "Surface stick-slip index = (RPM max − RPM min) ÷ (2 × RPM mean) per window, rotary drilling only - surface RPM variability, not confirmed downhole stick-slip",
                    "tq_osc": "Torque oscillation = standard deviation ÷ mean of surface torque per window × 100 %, rotary drilling only",
                    "vib": "Vibration level = RMS acceleration (g) of the accelerometer waveform per window",
                    "surge": "Pressure surge index = (SPP max − SPP median) ÷ SPP median per window at steady flow (flow range <= 5 %, all samples above flow-on)",
                    "flow_inst": "Flow instability = standard deviation ÷ mean of flow in × 100 % per window while pumping (pump start/stop windows excluded)"}})
    return out


def _recommendations(cur, road, perf, dys, bit, scen, reasons, stale, sec):
    r = []
    add = lambda area, text, lvl="info": r.append({"area": area, "text": text, "level": lvl})  # noqa: E731
    if stale:
        add("Data", "Telemetry is stale - indicators are not evaluated.", "bad")
    for x in road:
        if x["status"] in ("Below", "Above") and x["key"] != "rop":
            add("Envelope", f"{x['label']} {x['current']} {x['unit']} is {x['status'].lower()} the approved range - confirm with the driller against the programme.", "warn")
        if x["status"] == "No approved range" and x["key"] in ("wob", "rpm", "flow_in"):
            add("Envelope", f"No approved {x['label']} range for the current section in the well programme.", "info")
    for t in dys.get("table") or []:
        if t["level"] in ("Watch", "Alert"):
            add("Dysfunction", f"{t['label']} at {t['level']} ({t['current']}{(' ' + t['unit']) if t['unit'] else ''}) - surface indicator; review per rig procedure.", "bad" if t["level"] == "Alert" else "warn")
        if t["status"] == "No limit set":
            add("Dysfunction", f"No approved thresholds for {t['label'].lower()}.", "info")
    for k, v in reasons.items():
        add("Inputs", v, "info")
    if bit and bit.get("health") and bit["health"].get("mse_ratio") and bit["health"]["mse_ratio"] >= 1.3:
        add("Bit", f"MSE is {bit['health']['mse_ratio']}× its run-start level - check formation change and parameters before assuming dulling.", "warn")
    if scen and not scen.get("available"):
        add("Optimization", scen["reason"], "info")
    if not [x for x in r if x["level"] in ("warn", "bad")]:
        add("General", "No indicator at Watch or Alert; continue monitoring within the approved envelope.", "ok")
    seen, out = set(), []
    for x in r:
        if x["text"] not in seen:
            seen.add(x["text"])
            out.append(x)
    return out[:12]


DEFINITIONS = {
    "rop_sensor": "Instantaneous ROP = ROP sensor reading at the latest sample (only while drilling)",
    "rop_interval": "Interval-average ROP = validated footage ÷ covered (non-gap) time in the selected period",
    "rop_on_bottom": "On-bottom ROP = validated footage while drilling ÷ drilling (rotary + slide) time",
    "doc": "DOC = on-bottom ROP × 1000 ÷ (RPM × 60) mm/rev, rotary drilling with RPM ≥ threshold (slide excluded)",
    "mse": "MSE (Teale) = 4·WOB/(π·d²) + 480·T·RPM/(d²·ROP) psi × 0.00689 = MPa; d from the bit record; rotary 1-m intervals",
    "current": "Current = last 30 min of drilling in the selected period (means of drilling samples; RPM/torque rotary only)",
    "exclusions": "Excluded: non-drilling states, depth steps faster than the max-ROP rule, depth resets and data gaps",
}
