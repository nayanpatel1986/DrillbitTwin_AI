"""Read-only tools for Ask DrillBit Twin.

Every tool takes validated arguments, reads through the same analytics code as the pages (via the ctx callables supplied
by the API layer, which are permission-checked and read-only) and returns:
    text      deterministic answer sentence(s) built from calculated values
    facts     compact calculated values (the only numbers the local model may use)
    blocks    tables / charts for the panel
    evidence  rig, well, period, timezone, units, source, coverage, tags
Adding a tool = one function + one entry in TOOLS. Nothing here writes to the database or the PLC; the only file output is a
report/export written to data/assistant_files on this PC (services/assistant_report.py).
"""
import math
import time
from typing import Any, Callable, Dict, List, Optional

from services.assistant_period import parse_period
from services import assistant_docs as docs

SIGNAL_ALIASES = {
    "spp": ["standpipe pressure", "stand pipe pressure", "standpipe", "spp", "pump pressure", "stp"],
    "hookload": ["hook load", "hookload", "woh", "weight on hook", "string weight"],
    "wob": ["weight on bit", "wob", "bit weight"],
    "rpm": ["rpm", "rotary speed", "rotation", "top drive speed", "rotary rpm", "string rpm"],
    "torque": ["torque", "rotary torque", "top drive torque"],
    "flow_in": ["flow in", "flow rate", "flowrate", "pump rate", "pump output", "gpm", "flow"],
    "flow_out_pct": ["flow out", "return flow", "paddle", "returns"],
    "rop": ["rop", "rate of penetration", "penetration rate", "drilling rate"],
    "bit_depth": ["bit depth", "bit position"],
    "depth": ["hole depth", "measured depth", "total depth", "md", "depth"],
    "block": ["block position", "block height", "travelling block"],
    "trip_tank": ["trip tank"],
    "tank1": ["tank 1", "tank1", "pit 1"], "tank2": ["tank 2", "tank2", "pit 2"], "tank3": ["tank 3", "tank3", "pit 3"],
    "spm1": ["pump 1", "spm1", "mud pump 1"], "spm2": ["pump 2", "spm2", "mud pump 2"],
    "spm": ["spm", "strokes", "stroke rate", "total spm"],
    "total_vol": ["total volume", "active volume", "pit volume", "total pit volume"],
}
COMPARE_METRICS = {
    "signal_mean": "mean of a signal", "on_bottom_rop": "on-bottom ROP (m/hr)", "interval_rop": "interval ROP (m/hr)", "footage": "validated footage (m)",
    "drilling_time": "drilling time (h)", "connection_median": "median connection time (min)", "connection_count": "number of connections",
    "trip_in_speed": "trip-in speed (m/hr)", "trip_out_speed": "trip-out speed (m/hr)", "activity_time": "time in an activity (h)",
}
ACTIVITIES = {"drilling": ["DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN"], "rotary": ["DRILLING_ROTARY"], "slide": ["DRILLING_SLIDE"], "connection": ["CONNECTION"],
              "trip in": ["TRIP_IN"], "trip out": ["TRIP_OUT"], "tripping": ["TRIP_IN", "TRIP_OUT"], "reaming": ["REAMING"], "circulating": ["CIRCULATING"],
              "stationary": ["STATIONARY"], "no data": ["NO_DATA"]}


def r(v, d=1):
    return None if v is None else round(float(v), d)


def stats(vals: List[Any]) -> Dict[str, Any]:
    v = [x for x in vals if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)]
    if not v:
        return {"n": 0}
    s = sorted(v)
    mean = sum(v) / len(v)
    sd = math.sqrt(sum((x - mean) ** 2 for x in v) / len(v))
    return {"n": len(v), "min": s[0], "max": s[-1], "mean": mean, "median": s[len(s) // 2], "std": sd, "last": v[-1], "first": v[0]}


def resolve_signal(name: Any) -> Optional[str]:
    if not name:
        return None
    n = str(name).lower().strip().replace("_", " ")
    for k, al in SIGNAL_ALIASES.items():
        if n == k.replace("_", " ") or n in al:
            return k
    for k, al in SIGNAL_ALIASES.items():
        if any(a in n for a in al):
            return k
    return None


class ToolError(Exception):
    """Argument problem the user can fix (returned as a clarification)."""

    def __init__(self, msg: str, options: Optional[List[str]] = None):
        super().__init__(msg)
        self.options = options or []


def _period(ctx, txt: Optional[str], default_s: float = 3600.0):
    p = parse_period(txt or "", ctx["now"], ctx.get("tz"), default_s)
    if not p:
        raise ToolError(f"I could not understand the period '{txt}'.", ["last 1 hour", "today", "yesterday", "last 24 hours"])
    return p


def _ev(ctx, a, b, units, last_t, coverage, tags) -> Dict[str, Any]:
    src = ctx["source"]()
    if src.get("simulated"):
        kind = "Demo (simulated data)"
    elif b >= ctx["now"] - 120:
        kind = "Real (live historian)"
    else:
        kind = "Real (historical record)"
    return {"source": kind, "simulated": bool(src.get("simulated")), "rig": ctx.get("rig"), "well": ctx.get("well"), "start": a, "stop": b,
            "timezone": ctx.get("tz_name") or "UTC", "units": units, "last_sample_t": last_t, "coverage": coverage, "tags": tags}


def _sim(ctx) -> str:
    return " (SIMULATED)" if ctx["source"]().get("simulated") else ""


def _no_data(ctx, what, a, b, wl, units="", tags=None):
    ds = ctx["data_status"](a, b)
    return {"text": f"No {what} data in the {wl}. Data status: {ds['label']} - {ds['detail']}", "facts": {"status": ds["label"]}, "blocks": [],
            "evidence": _ev(ctx, a, b, units, ds.get("last_sample_t"), "0 samples", tags or []), "unavailable": True}


# ------------------------------------------------------------------ tools
SERIES_COLORS = ["#38bdf8", "#f97316", "#4ade80", "#e879f9"]


def t_trend(ctx, args, q=""):
    sigs = [resolve_signal(s) for s in (args.get("signals") or [])]
    bad = [s for s, k in zip(args.get("signals") or [], sigs) if not k]
    sigs = [s for s in dict.fromkeys(sigs) if s][:4]
    if not sigs:
        raise ToolError("Which parameter should I show?" + (f" ('{bad[0]}' is not an available signal.)" if bad else ""),
                        ["standpipe pressure", "hook load", "WOB", "RPM", "torque", "flow in", "ROP"])
    a, b, wl = _period(ctx, args.get("period"))
    rows, tag_sources, ok, err = ctx["rows"](a, b)
    if not ok:
        return {"text": f"The historian database is unavailable: {err}", "facts": {}, "blocks": [], "evidence": _ev(ctx, a, b, "", None, "none", []), "unavailable": True}
    blocks, facts, parts, tags = [], {}, [], []
    last_t = None
    for k in sigs:
        label, unit = ctx["labels"].get(k, (k, ""))
        pts = [(x["t"], x.get(k)) for x in rows if isinstance(x.get(k), (int, float))]
        st = stats([v for _t, v in pts])
        tags += tag_sources.get(k, [])
        if not st["n"]:
            parts.append(f"{label}: no samples")
            facts[k] = {"samples": 0}
            continue
        last_t = max(last_t or 0, pts[-1][0])
        step = max(1, len(pts) // 300)
        blocks.append({"type": "chart", "title": f"{label} ({unit})", "unit": unit, "points": [[t, r(v, 2)] for t, v in pts[::step]]})
        f = {"unit": unit, "last": r(st["last"]), "mean": r(st["mean"]), "median": r(st["median"]), "min": r(st["min"]), "max": r(st["max"]),
             "std": r(st["std"], 2), "change_first_to_last": r(st["last"] - st["first"]), "samples": st["n"]}
        facts[k] = f
        parts.append(f"{label}{_sim(ctx)}: last {f['last']} {unit}, mean {f['mean']} {unit}, range {f['min']}–{f['max']} {unit} ({st['n']} samples)")
    if not blocks:
        return _no_data(ctx, ", ".join(ctx["labels"].get(k, (k,))[0] for k in sigs), a, b, wl, tags=tags)
    if args.get("combine") and len(blocks) >= 2:          # all signals on one chart, each on its own scale
        blocks = [{"type": "multichart", "title": " + ".join(b_["title"] for b_ in blocks),
                   "series": [{"label": b_["title"].rsplit(" (", 1)[0], "unit": b_["unit"], "color": SERIES_COLORS[i % len(SERIES_COLORS)], "points": b_["points"]}
                              for i, b_ in enumerate(blocks)]}]
    rows_t = [[ctx["labels"].get(k, (k, ""))[0], f["unit"], f["last"], f["mean"], f["median"], f["min"], f["max"], f["std"], f["samples"]]
              for k, f in facts.items() if f.get("samples")]
    blocks.append({"type": "table", "columns": ["Signal", "Unit", "Last", "Mean", "Median", "Min", "Max", "Std dev", "Samples"], "time_cols": [], "rows": rows_t})
    exp = max(1, int((b - a) / max(1, ctx.get("sample_s") or 5)))
    cov = f"{max(f.get('samples', 0) for f in facts.values())} samples (~{min(100, round(100 * max(f.get('samples', 0) for f in facts.values()) / exp))} % of the period)"
    return {"text": f"{wl.capitalize()}: " + "; ".join(parts) + ".", "facts": {"period": wl, "signals": facts}, "blocks": blocks,
            "evidence": _ev(ctx, a, b, ", ".join(sorted({f['unit'] for f in facts.values() if f.get('unit')})), last_t, cov, sorted(set(tags)))}


def _metric(ctx, metric, a, b, signal=None, activity=None):
    if metric == "signal_mean":
        rows = ctx["rows"](a, b)[0]
        st = stats([x.get(signal) for x in rows])
        return (r(st.get("mean"), 2) if st["n"] else None), st["n"]
    an = ctx["analysis"](a, b)
    rop = an.get("rop") or {}
    c = an.get("connections") or {}
    trips = (an.get("trips") or {}).get("items") or []
    if metric == "on_bottom_rop":
        return r(rop.get("on_bottom_rop_mph")), r((rop.get("drilling_s") or 0) / 3600, 2)
    if metric == "interval_rop":
        return r(rop.get("interval_rop_mph")), None
    if metric == "footage":
        return r(rop.get("footage_m")), None
    if metric == "drilling_time":
        return r((rop.get("drilling_s") or 0) / 3600, 2), None
    if metric == "connection_median":
        return (r(c["median_s"] / 60, 2) if c.get("median_s") else None), c.get("count", 0)
    if metric == "connection_count":
        return c.get("count", 0), None
    if metric in ("trip_in_speed", "trip_out_speed"):
        d = "TRIP_IN" if metric == "trip_in_speed" else "TRIP_OUT"
        ts = [t for t in trips if t["direction"] == d]
        dist = sum(t.get("distance_m") or 0 for t in ts)
        tt = sum((t.get("moving_s") or 0) + (t.get("stationary_s") or 0) for t in ts)
        return (r(dist / (tt / 3600), 0) if tt and dist else None), len(ts)
    if metric == "activity_time":
        ops = ACTIVITIES.get((activity or "drilling").lower(), ACTIVITIES["drilling"])
        return r(sum(o["duration_s"] for o in an.get("operation_totals") or [] if o["op"] in ops) / 3600, 2), None
    raise ToolError(f"Unsupported comparison metric '{metric}'.", list(COMPARE_METRICS))


def t_compare(ctx, args, q=""):
    metric = (args.get("metric") or "").strip()
    sig = resolve_signal(args.get("signal"))
    if metric not in COMPARE_METRICS:
        if sig:
            metric = "signal_mean"
        else:
            raise ToolError("What should I compare?", ["on-bottom ROP", "connection time", "trip speed", "footage", "mean standpipe pressure"])
    if metric == "signal_mean" and not sig:
        raise ToolError("Which signal should I compare?", ["standpipe pressure", "hook load", "WOB", "RPM", "torque"])
    pa = _period(ctx, args.get("period_a") or "yesterday")
    pb = _period(ctx, args.get("period_b") or "today")
    va, na = _metric(ctx, metric, pa[0], pa[1], sig, args.get("activity"))
    vb, nb = _metric(ctx, metric, pb[0], pb[1], sig, args.get("activity"))
    label = COMPARE_METRICS[metric] if metric != "signal_mean" else "mean " + " ".join(ctx["labels"].get(sig, (sig, ""))) .strip()
    if metric == "activity_time":
        label = f"time in {args.get('activity') or 'drilling'} (h)"
    diff = r(vb - va, 2) if (va is not None and vb is not None) else None
    pct = r(100 * diff / va, 0) if (diff is not None and va) else None
    unit = ctx["labels"].get(sig, ("", ""))[1] if metric == "signal_mean" else ""
    if va is None or vb is None:
        txt = f"Cannot compare {label}{_sim(ctx)}: {pa[2]} = {va if va is not None else 'not available'}, {pb[2]} = {vb if vb is not None else 'not available'}."
    else:
        txt = f"{label.capitalize()}{_sim(ctx)}: {pb[2]} {vb}{(' ' + unit) if unit else ''} vs {pa[2]} {va}{(' ' + unit) if unit else ''} (difference {'+' if diff >= 0 else ''}{diff}" + (f", {'+' if pct >= 0 else ''}{pct} %" if pct is not None else "") + ")."
    if metric in ("on_bottom_rop", "interval_rop", "footage"):
        txt += " Different depths, formations or bit runs can explain differences; compare within the same section and bit run before drawing conclusions."
    return {"text": txt, "facts": {"metric": label, pa[2]: va, pb[2]: vb, "difference": diff, "difference_pct": pct},
            "blocks": [{"type": "table", "columns": ["Period", label, "Basis"], "time_cols": [],
                        "rows": [[pa[2], va, na if na is not None else "-"], [pb[2], vb, nb if nb is not None else "-"], ["Difference", diff, f"{pct} %" if pct is not None else "-"]]}],
            "evidence": _ev(ctx, min(pa[0], pb[0]), max(pa[1], pb[1]), unit or label, None, f"{pa[2]} and {pb[2]}", [sig.upper()] if sig else [])}


def t_activity(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), 86400.0 if not args.get("period") else 3600.0)
    an = ctx["analysis"](a, b)
    tot = an.get("operation_totals") or []
    if not tot:
        return _no_data(ctx, "activity", a, b, wl)
    span = sum(o["duration_s"] for o in tot) or 1
    rows = [[o["label"], r(o["duration_s"] / 3600, 2), r(100 * o["duration_s"] / span, 1)] for o in tot]
    act = (args.get("activity") or "").lower()
    focus = [o for o in tot if o["op"] in ACTIVITIES.get(act, [])] if act else []
    txt = (f"Time by activity{_sim(ctx)}, {wl}: " + ", ".join(f"{x[0]} {x[1]} h ({x[2]} %)" for x in rows[:6]) + ".")
    if focus:
        h = r(sum(o["duration_s"] for o in focus) / 3600, 2)
        txt = f"{act.capitalize()} time{_sim(ctx)}, {wl}: {h} h ({r(100 * h * 3600 / span, 1)} % of the period). " + txt
    return {"text": txt, "facts": {"period": wl, "hours_by_activity": {x[0]: x[1] for x in rows}},
            "blocks": [{"type": "table", "columns": ["Activity", "Hours", "% of period"], "time_cols": [], "rows": rows}],
            "evidence": _ev(ctx, a, b, "h", an.get("latest_t"), f"{r(span / 3600, 1)} h classified (rule-based operation classifier)", ["DEPTH", "BITDEPTH", "WOB", "RPM", "FLOW_IN", "STP_PRS"])}


def t_connections(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), max(3600.0, ctx["now"] - ctx["today"]()[0]))
    an = ctx["analysis"](a, b)
    c = an.get("connections") or {}
    items = c.get("items") or []
    tgt = c.get("target_min")
    excl = c.get("excluded") or []
    ev = _ev(ctx, a, b, "min", an.get("latest_t"), f"{len(items)} connections counted, {len(excl)} excluded/incomplete", ["DEPTH", "BITDEPTH", "WOB", "SLIPS_STAT", "WOH"])
    if not items:
        res = _no_data(ctx, "connection", a, b, wl) if not an.get("latest_t") else {"text": f"No connections detected{_sim(ctx)} in the {wl}.", "facts": {"count": 0}, "blocks": [], "evidence": ev}
        return res
    facts = {"period": wl, "count": len(items), "median_min": r(c.get("median_s", 0) / 60, 1), "p10_min": r((c.get("p10_s") or 0) / 60, 1),
             "p90_min": r((c.get("p90_s") or 0) / 60, 1), "approved_target_min": tgt, "above_target": c.get("above_target"), "excluded": len(excl)}
    if args.get("only_above_target"):
        if not tgt:
            return {"text": f"{len(items)} connection(s){_sim(ctx)} in the {wl}, but no approved connection target or benchmark is set, so 'above target' cannot be judged. "
                    "Enter an approved benchmark in Configure › Well management › Benchmarks (metric connection_s) or a target in Configure › Targets & limits.",
                    "facts": facts, "blocks": [], "evidence": ev, "unavailable": True}
        over = [x for x in items if x["duration_s"] > tgt * 60]
        facts["total_excess_min"] = r(sum(x["duration_s"] - tgt * 60 for x in over) / 60, 1)
        txt = f"{len(over)} of {len(items)} connection(s){_sim(ctx)} in the {wl} exceeded the approved target of {r(tgt)} min; total time above target {facts['total_excess_min']} min (an estimate of excess time, not a saving)."
        rows = [[x["start"], r(x.get("depth")), r(x["duration_s"] / 60, 1), r((x["duration_s"] - tgt * 60) / 60, 1)] for x in over]
        return {"text": txt, "facts": facts, "evidence": ev, "blocks": [{"type": "table", "columns": ["Start", "MD (m)", "Duration (min)", "Above target (min)"], "time_cols": [0], "rows": rows}]}
    txt = (f"{len(items)} connection(s){_sim(ctx)} in the {wl}: median {facts['median_min']} min, P10 {facts['p10_min']} min, P90 {facts['p90_min']} min"
           + (f"; {c.get('above_target')} above the approved {r(tgt)} min target." if tgt else "; no approved target set.") + (f" {len(excl)} event(s) excluded or incomplete." if excl else ""))
    return {"text": txt, "facts": facts, "evidence": ev,
            "blocks": [{"type": "table", "columns": ["Start", "MD (m)", "Duration (min)", "Status"], "time_cols": [0],
                        "rows": [[x["start"], r(x.get("depth")), r(x["duration_s"] / 60, 1), x.get("status") or "-"] for x in items[-40:]]}]}


def t_trips(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), 3 * 86400.0)
    an = ctx["analysis"](a, b)
    trips = (an.get("trips") or {}).get("items") or []
    cfg = an.get("config") or {}
    ev = _ev(ctx, a, b, "m/hr", an.get("latest_t"), f"{len(trips)} trip part(s)", ["BITDEPTH", "BH", "WOH"])
    if not trips:
        return {"text": f"No trips detected{_sim(ctx)} in the {wl}.", "facts": {"trips": 0}, "blocks": [], "evidence": ev}
    rows, facts = [], {"period": wl}
    for d, lab, tk in (("TRIP_IN", "Trip in", "trip_rate_target_in_mph"), ("TRIP_OUT", "Trip out", "trip_rate_target_out_mph")):
        ts = [t for t in trips if t["direction"] == d]
        dist = sum(t.get("distance_m") or 0 for t in ts)
        tt = sum((t.get("moving_s") or 0) + (t.get("stationary_s") or 0) for t in ts)
        sp = r(dist / (tt / 3600), 0) if tt and dist else None
        bm = cfg.get(tk) or cfg.get("trip_rate_target_mph")
        rows.append([lab, len(ts), r(dist, 0), r(tt / 3600, 2), sp, bm, r(stats([t.get("moving_speed_mpm") for t in ts]).get("median"), 1),
                     r(stats([t.get("median_stand_cycle_s") for t in ts]).get("median"), 0)])
        facts[lab] = {"count": len(ts), "distance_m": r(dist, 0), "trip_time_h": r(tt / 3600, 2), "speed_mph": sp, "approved_rate_mph": bm}
    txt = (f"Trips{_sim(ctx)}, {wl}: " + "; ".join(f"{x[0]} {x[4] if x[4] is not None else 'n/a'} m/hr over {x[2]} m" + (f" (approved rate {x[5]} m/hr)" if x[5] else "") for x in rows)
           + ". Trip speed = net bit-depth change ÷ (moving + stand-connection time); circulating, reaming and long stops are excluded.")
    return {"text": txt, "facts": facts, "evidence": ev,
            "blocks": [{"type": "table", "columns": ["Direction", "Trips", "Distance (m)", "Trip time (h)", "Speed (m/hr)", "Approved rate (m/hr)", "Moving speed (m/min)", "Median stand cycle (s)"],
                        "time_cols": [], "rows": rows}]}


def t_events(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), 86400.0)
    an = ctx["analysis"](a, b)
    cat = (args.get("category") or "").lower()
    recs = [x for x in (an.get("records") or []) if x.get("kind") == "event"]
    auto = an.get("events") or []
    if cat:
        recs = [x for x in recs if cat in str((x.get("payload") or {}).get("category", "")).lower() or cat in str((x.get("payload") or {}).get("text", "")).lower()]
        auto = [x for x in auto if cat in str(x.get("type") or x.get("kind") or "").lower() or cat in str(x.get("message") or x.get("text") or "").lower()]
    rows = [[x.get("event_time"), (x.get("payload") or {}).get("category") or "-", (x.get("payload") or {}).get("text") or "-", "record", r((x.get("payload") or {}).get("duration_h"), 2)] for x in recs]
    rows += [[x.get("t") or x.get("start"), x.get("type") or x.get("kind") or "-", x.get("message") or x.get("text") or "-", "detected", r((x.get("duration_s") or 0) / 3600, 2) if x.get("duration_s") else None] for x in auto]
    rows.sort(key=lambda x: x[0] or 0)
    ev = _ev(ctx, a, b, "", an.get("latest_t"), f"{len(recs)} recorded event(s), {len(auto)} detected event(s)", [])
    if not rows:
        return {"text": f"No {cat + ' ' if cat else ''}events{_sim(ctx)} recorded or detected in the {wl}.", "facts": {"events": 0}, "blocks": [], "evidence": ev}
    npt_h = r(sum((x.get("payload") or {}).get("duration_h") or 0 for x in recs if str((x.get("payload") or {}).get("category")).upper() == "NPT"), 2)
    return {"text": f"{len(rows)} event(s){_sim(ctx)} in the {wl} ({len(recs)} entered as records, {len(auto)} detected by the analytics)" + (f"; NPT recorded {npt_h} h." if npt_h else "."),
            "facts": {"period": wl, "events": len(rows), "recorded": len(recs), "detected": len(auto), "npt_h": npt_h}, "evidence": ev,
            "blocks": [{"type": "table", "columns": ["Time", "Category / type", "Description", "Source", "Duration (h)"], "time_cols": [0], "rows": rows[-40:]}]}


def t_benchmarks(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), max(3600.0, ctx["now"] - ctx["today"]()[0]))
    k = ctx["kpis"](a, b)
    c, tr, src = k["connections"], k["trips"], k.get("benchmark_sources") or {}
    rows = [["Connections", f"{c['target_min']} min" if c.get("target_min") else "none", c["count"], c.get("above_target"), r((c.get("excess_s") or 0) / 60, 1) if c.get("excess_s") is not None else None,
             src.get("connection_target_min") or ("Targets & limits" if c.get("target_min") else "-")]]
    for d, lab in (("TRIP_IN", "Trips in"), ("TRIP_OUT", "Trips out")):
        t = tr[d]
        rows.append([lab, f"{t['benchmark_mph']} m/hr" if t.get("benchmark_mph") else "none", t["count"], None, r((t.get("excess_s") or 0) / 60, 1) if t.get("excess_s") is not None else None,
                     "approved rate" if t.get("benchmark_mph") else "-"])
    missing = [x[0] for x in rows if x[1] == "none"]
    txt = (f"Benchmark adherence{_sim(ctx)}, {wl}: " + "; ".join(f"{x[0]}: {x[2]} event(s)" + (f", {x[3]} above target" if x[3] is not None else "") + (f", {x[4]} min above benchmark" if x[4] is not None else "") for x in rows if x[1] != "none")
           + ("." if len(missing) < 3 else "no approved benchmarks.") + (f" No approved benchmark for: {', '.join(missing)} (Configure › Well management › Benchmarks)." if missing else "")
           + " Time above benchmark is an estimate of excess time, not a saving.")
    return {"text": txt, "facts": {"period": wl, "rows": rows}, "evidence": _ev(ctx, a, b, "min", None, f"{c['count']} connections, {tr['TRIP_IN']['count'] + tr['TRIP_OUT']['count']} trip parts", []),
            "blocks": [{"type": "table", "columns": ["Area", "Approved benchmark", "Events", "Above target", "Time above benchmark (min)", "Benchmark source"], "time_cols": [], "rows": rows}]}


def t_explain_change(ctx, args, q=""):
    sig = resolve_signal(args.get("signal")) or "rop"
    direction = "increase" if str(args.get("direction") or "").lower().startswith(("inc", "rise", "up", "high")) else "decrease"
    a, b, wl = _period(ctx, args.get("period"), 6 * 3600.0)
    rows, ops = ctx["classified"](a, b)
    drilling_only = sig in ("rop", "wob", "rpm", "torque")
    sel = [x for x, o in zip(rows, ops) if isinstance(x.get(sig), (int, float)) and (not drilling_only or str(o).startswith("DRILLING"))]
    label, unit = ctx["labels"].get(sig, (sig, ""))
    ev = _ev(ctx, a, b, unit, rows[-1]["t"] if rows else None, "", ["ROP", "WOB", "RPM", "TORQUE", "STP_PRS", "FLOW_IN"])
    if len(sel) < 20:
        return {"text": f"Not enough {'drilling ' if drilling_only else ''}samples{_sim(ctx)} in the {wl} to locate a change in {label}.", "facts": {}, "blocks": [], "evidence": ev, "unavailable": True}
    n = len(sel)
    w = max(5, n // 12)
    best = None
    for i in range(w, n - w):
        pre, post = stats([x[sig] for x in sel[i - w:i]]), stats([x[sig] for x in sel[i:i + w]])
        d = post["median"] - pre["median"]
        d = -d if direction == "decrease" else d
        if best is None or d > best[0]:
            best = (d, i)
    if not best or best[0] <= 0:
        return {"text": f"No {direction} in {label} found{_sim(ctx)} in the {wl}.", "facts": {}, "blocks": [], "evidence": ev}
    _d, i = best
    pre, post = sel[i - w:i], sel[i:i + w]
    t_chg = sel[i]["t"]
    table, movers = [], []
    for k in ("rop", "wob", "rpm", "torque", "spp", "flow_in", "hookload", "depth"):
        sa, sb = stats([x.get(k) for x in pre]), stats([x.get(k) for x in post])
        lab, un = ctx["labels"].get(k, (k, ""))
        if sa["n"] and sb["n"]:
            ch = sb["median"] - sa["median"]
            pct = 100 * ch / sa["median"] if sa["median"] else None
            table.append([f"{lab} ({un})", r(sa["median"], 2), r(sb["median"], 2), r(ch, 2), r(pct, 0)])
            if k not in (sig, "depth") and pct is not None and abs(pct) >= 10:
                movers.append(f"{lab} {'+' if pct > 0 else ''}{r(pct, 0)} %")
    recs = [x for x in (ctx["analysis"](max(a, t_chg - 3600), min(b, t_chg + 3600)).get("records") or []) if x.get("event_time") and abs(x["event_time"] - t_chg) <= 3600]
    ft = ctx.get("fmt_t") or (lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)))
    sa, sb = stats([x[sig] for x in pre]), stats([x[sig] for x in post])
    poss = []
    if movers:
        poss.append(f"drilling parameters changed at the same time ({', '.join(movers)})")
    if any(x.get("kind") == "equipment" for x in recs):
        poss.append("a bit/BHA record was entered within an hour")
    if not movers:
        poss.append("no drilling parameter changed by 10 % or more, so formation change or bit condition are possibilities to check")
    ev["coverage"] = f"{w} samples before and after {ft(t_chg)}"
    txt = (f"The largest {label} {direction}{_sim(ctx)} in the {wl} was at about {ft(t_chg)} (median {r(sa['median'])} → {r(sb['median'])} {unit}). "
           f"Possible explanations (associations in time, NOT confirmed causes): {'; '.join(poss)}. "
           "Confirm with formation tops, the bit run record and the driller's log; this analysis does not establish a cause.")
    blocks = [{"type": "table", "columns": ["Parameter", "Before (median)", "After (median)", "Change", "Change %"], "time_cols": [], "rows": table}]
    if recs:
        blocks.append({"type": "table", "columns": ["Record time", "Kind", "Details"], "time_cols": [0],
                       "rows": [[x["event_time"], x["kind"], ", ".join(f"{k2}={v2}" for k2, v2 in list((x.get("payload") or {}).items())[:4])] for x in recs[:10]]})
    return {"text": txt, "facts": {"signal": label, "unit": unit, "time": ft(t_chg), "before_median": r(sa["median"]), "after_median": r(sb["median"]),
                                   "parameter_changes": table, "confirmed_cause": None}, "blocks": blocks, "evidence": ev}


FEATURE_HINTS = [
    (r"ecd|equivalent circulating|well balance|overbalance|mud weight window", "Well Balance"), (r"hydraulic|bit pressure|hsi|nozzle|pressure loss", "Hydraulics"),
    (r"mse|specific energy|depth of cut|doc\b", "MSE"), (r"torque (and|&) drag|t&d|pick.?up|slack.?off|friction", "Torque & Drag"),
    (r"hole cleaning|cuttings|annular velocity|cci", "Hole Cleaning"), (r"trip sheet|displacement|hole fill", "Trip"), (r"flowback|pump.?stop", "flowback"),
    (r"connection", "Connection"), (r"bit run|bit performance", "Bit Performance"), (r"ilt|efficienc|benchmark", "ILT"), (r"risk", "Risk"),
    (r"survey|dogleg|inclination|azimuth", "Survey"), (r"kick|loss|gain", "Well Balance"), (r"stick.?slip|vibration|dysfunction", "Dysfunction"),
]


def t_missing(ctx, args, q=""):
    import re
    rq = ctx["requirements"]()
    topic = str(args.get("feature") or "").strip()
    for pat, f in FEATURE_HINTS:
        if topic and re.search(pat, topic.lower()):
            topic = f
            break
    feats = rq["features"]
    if topic:
        feats = [f for f in feats if topic.lower() in (f["feature"] + " " + f["subpage"] + " " + f["page"]).lower()]
    if not feats and topic:
        hits = docs.search(topic + " input enter", 3, ["builtin"])
        return {"text": f"No feature named '{topic}' in the requirements catalogue. Related help: " + "; ".join(h["title"] for h in hits),
                "facts": {}, "blocks": [], "citations": hits, "evidence": None, "unavailable": True}
    if not topic:
        feats = [f for f in feats if f["status"] != "Available"][:12]
    by = {i["label"]: i for i in rq["inputs"]}
    rows = []
    for f in feats:
        for lab in list(f.get("missing_required") or []) + list(f.get("unverified_required") or []):
            i = by.get(lab, {})
            rows.append([f"{f['page']} › {f['feature']}", lab, i.get("status") or "missing", i.get("unit") or "-", i.get("where") or "-", i.get("when") or "-"])
    opt = sorted({o for f in feats for o in (f.get("missing_optional") or [])})
    scope = "Demo configuration (simulated)" if rq.get("simulated") else "Real configuration"
    status = ", ".join(sorted({f"{f['feature']}: {f['status']}" for f in feats}))[:400]
    txt = (f"{scope} - {topic or 'features that are not fully available'}: " + (f"{len(rows)} required input(s) missing or unconfirmed." if rows else "all required inputs are present.")
           + (f" Feature status: {status}." if status else "") + (f" Optional inputs that would add detail: {', '.join(opt[:8])}." if opt else "") + " Full list: Configure › Requirements.")
    return {"text": txt, "facts": {"scope": scope, "missing": rows, "optional": opt[:8]}, "evidence": {"source": scope, "simulated": bool(rq.get("simulated")), "rig": ctx.get("rig"), "well": ctx.get("well"),
            "start": None, "stop": None, "timezone": ctx.get("tz_name"), "units": "", "last_sample_t": None, "coverage": f"{len(feats)} feature(s) checked", "tags": []},
            "blocks": [{"type": "table", "columns": ["Feature", "Input", "Status", "Unit", "Where to enter", "When"], "time_cols": [], "rows": rows}] if rows else []}


def t_status(ctx, args, q=""):
    a, b, wl = _period(ctx, args.get("period"), 3600.0)
    ds = ctx["data_status"](a, b)
    rows = [[s["label"], ", ".join(s["tags"]) or "-", s["status"], s["note"]] for s in ds.get("signals") or []]
    return {"text": f"{ds['label']} ({wl}): {ds['detail']}", "facts": {"status": ds["label"], "detail": ds["detail"], "samples": ds.get("samples")},
            "evidence": _ev(ctx, a, b, "", ds.get("last_sample_t"), f"{ds.get('samples')} samples", []),
            "blocks": [{"type": "table", "columns": ["Signal", "Tag", "Status", "Note"], "time_cols": [], "rows": rows}]}


def t_docs(ctx, args, q=""):
    query = str(args.get("query") or q or "").strip()
    if not query:
        raise ToolError("What should I look up in the application guide or approved documents?")
    hits = docs.search(query, 4)
    if not hits:
        return {"text": "Nothing relevant was found in the application guide or the approved local documents.", "facts": {}, "blocks": [], "citations": [], "unavailable": True}
    best = hits[0]
    return {"text": f"From {best['source']} - {best['title']}: " + best["text"][:600].replace("\n", " ") + (" …" if len(best["text"]) > 600 else ""),
            "facts": {"excerpts": [{"source": h["source"], "title": h["title"], "text": h["text"][:900]} for h in hits[:3]]}, "blocks": [], "citations": hits,
            "evidence": None}


def t_report(ctx, args, q=""):
    from services import assistant_report as R
    try:
        return R.make_report(ctx, args, q)
    except R.ReportError as exc:
        raise ToolError(str(exc), exc.options)


TOOLS: Dict[str, Dict[str, Any]] = {
    "trend": {"fn": t_trend, "desc": "Trend and statistics (last, mean, median, min, max, std) of one to four signals over a period. Use for 'show', 'plot', 'what was', 'average', 'max' of a parameter.",
              "params": {"signals": {"type": "array", "items": {"type": "string"}, "description": "signal names: " + ", ".join(SIGNAL_ALIASES)}, "period": {"type": "string"},
                         "combine": {"type": "boolean", "description": "true when the user wants the signals together in one graph"}}},
    "compare": {"fn": t_compare, "desc": "Compare one metric between two periods. metric one of: " + ", ".join(COMPARE_METRICS) + ". signal is needed for signal_mean; activity (drilling, connection, trip in, trip out, tripping, reaming, circulating, stationary) for activity_time.",
                "params": {"metric": {"type": "string"}, "signal": {"type": "string"}, "activity": {"type": "string"}, "period_a": {"type": "string", "description": "earlier/baseline period"}, "period_b": {"type": "string"}}},
    "activity_durations": {"fn": t_activity, "desc": "Hours and % of a period spent drilling (rotary/slide), in connections, tripping in/out, reaming, circulating, stationary or with no data.",
                           "params": {"period": {"type": "string"}, "activity": {"type": "string"}}},
    "connections": {"fn": t_connections, "desc": "Connections in a period: count, median, P10/P90, approved target, which exceeded the target and by how much.",
                    "params": {"period": {"type": "string"}, "only_above_target": {"type": "boolean"}}},
    "trips": {"fn": t_trips, "desc": "Trip in versus trip out: distance, trip time, speed, approved rates, moving speed, stand cycle.", "params": {"period": {"type": "string"}}},
    "events": {"fn": t_events, "desc": "Recorded events/NPT and analytics-detected events in a period, optionally filtered by a category word.", "params": {"period": {"type": "string"}, "category": {"type": "string"}}},
    "benchmark_adherence": {"fn": t_benchmarks, "desc": "Adherence to approved connection and trip benchmarks and time above benchmark in a period.", "params": {"period": {"type": "string"}}},
    "explain_change": {"fn": t_explain_change, "desc": "Find the largest increase or decrease of a signal (default ROP) in a period and list parameters and records that changed at the same time (possible explanations, not causes).",
                       "params": {"signal": {"type": "string"}, "direction": {"type": "string", "enum": ["decrease", "increase"]}, "period": {"type": "string"}}},
    "missing_inputs": {"fn": t_missing, "desc": "Which inputs are missing or unconfirmed for a feature (e.g. ECD, hydraulics, MSE, torque and drag, trip sheet), their units and exactly where to enter them.",
                       "params": {"feature": {"type": "string"}}},
    "data_status": {"fn": t_status, "desc": "Why data is missing or present: PLC connection, stale, unmapped tags, database status, per-signal status.", "params": {"period": {"type": "string"}}},
    "report": {"fn": t_report, "desc": "Generate a downloadable report file (PDF by default, or CSV for Excel): kind 'shift' (current, previous or a named shift from the rig profile), "
                          "'daily' (today / yesterday) or 'period' (any period). Contains depth, footage, ROP, connections, trips, activity time, NPT, parameter statistics and trend charts.",
               "params": {"kind": {"type": "string", "enum": ["shift", "daily", "period"]}, "shift": {"type": "string", "description": "current, previous or a shift name e.g. day / night"},
                          "period": {"type": "string"}, "format": {"type": "string", "enum": ["pdf", "csv"]}}},
    "search_docs": {"fn": t_docs, "desc": "Search the application guide, calculation methods, requirements catalogue and approved local documents. Use for 'what is', 'how do I', 'where is', 'explain' questions about the application or procedures.",
                    "params": {"query": {"type": "string"}}},
}


def run(tool: str, args: Dict[str, Any], ctx: Dict[str, Callable], q: str = "") -> Dict[str, Any]:
    if tool not in TOOLS:
        raise ToolError(f"Unknown tool {tool}")
    clean = {k: v for k, v in (args or {}).items() if k in TOOLS[tool]["params"]}
    for k, v in list(clean.items()):
        if isinstance(v, str):
            clean[k] = v[:200]
        elif isinstance(v, list):
            clean[k] = [str(x)[:60] for x in v[:6]]
        elif not isinstance(v, (bool, int, float)) and v is not None:
            clean.pop(k)
    out = TOOLS[tool]["fn"](ctx, clean, q)
    out["tool"], out["args"] = tool, clean
    return out


def schema_text() -> str:
    lines = []
    for n, t in TOOLS.items():
        ps = ", ".join(f"{k}: {v.get('type')}" for k, v in t["params"].items())
        lines.append(f"- {n}({ps}): {t['desc']}")
    return "\n".join(lines)
