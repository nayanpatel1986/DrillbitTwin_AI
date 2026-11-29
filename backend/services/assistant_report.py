"""Reports and file exports for Ask DrillBit Twin.

* report tool: shift / daily / any-period report as PDF (default) or CSV. Every figure comes from the same read-only analytics
  callables as the pages (ctx); nothing is estimated here. Sections without data say so.
* export_results: any other answer (trend, connections, trips, ...) saved as PDF or CSV.
* Files are written ONLY to data/assistant_files on this PC and deleted after the retention period. Nothing is sent anywhere.
"""
import csv
import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from services import pdf_lite as P
from services.assistant_period import parse_period

HERE = os.path.dirname(os.path.abspath(__file__))
FILES_DIR = os.path.join(HERE, "..", "..", "data", "assistant_files")
FILE_RETENTION_DAYS = 30
ID_RX = re.compile(r"^[0-9a-f]{32}$")
SIM_BANNER = "SIMULATED DATA - DEMO MODE - NOT REAL RIG DATA"
REPORT_SIGNALS = ["depth", "bit_depth", "hookload", "wob", "rpm", "torque", "spp", "flow_in", "spm", "rop", "total_vol", "trip_tank"]
CHARTS = [("depth", "#0891b2"), ("bit_depth", "#6366f1"), ("hookload", "#0ea5e9"), ("spp", "#ef4444"), ("rop", "#a855f7"), ("wob", "#22c55e"),
          ("rpm", "#f59e0b"), ("torque", "#14b8a6")]


class ReportError(Exception):
    def __init__(self, msg: str, options: Optional[List[str]] = None):
        super().__init__(msg)
        self.options = options or []


# ------------------------------------------------------------------ file store
def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_")[:120] or "report"


def save_file(name: str, data: bytes, meta: Dict[str, Any]) -> Dict[str, Any]:
    os.makedirs(FILES_DIR, exist_ok=True)
    fid = uuid.uuid4().hex
    name = _safe_name(name)
    with open(os.path.join(FILES_DIR, fid + ".bin"), "wb") as f:
        f.write(data)
    info = dict(meta, id=fid, name=name, bytes=len(data), created=time.time())
    with open(os.path.join(FILES_DIR, fid + ".json"), "w", encoding="utf-8") as f:
        json.dump(info, f)
    cleanup()
    return {k: info[k] for k in ("id", "name", "bytes", "format", "title", "created") if k in info}


def get_file(fid: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    if not ID_RX.match(fid or ""):
        return None
    p, m = os.path.join(FILES_DIR, fid + ".bin"), os.path.join(FILES_DIR, fid + ".json")
    if not (os.path.isfile(p) and os.path.isfile(m)):
        return None
    with open(m, encoding="utf-8") as f:
        return p, json.load(f)


def cleanup(days: int = FILE_RETENTION_DAYS):
    try:
        cutoff = time.time() - days * 86400
        for fn in os.listdir(FILES_DIR):
            p = os.path.join(FILES_DIR, fn)
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
    except OSError:
        pass


# ------------------------------------------------------------------ periods (shift / day / free text)
def _shift_starts(shifts) -> List[Tuple[int, str]]:
    out = []
    for s in shifts or []:
        try:
            hh, mm = [int(x) for x in str(s.get("start", "")).split(":")[:2]]
            out.append((hh * 60 + mm, str(s.get("name") or s.get("start"))))
        except (ValueError, AttributeError):
            continue
    return sorted(set(out))


def _shift_candidates(now: float, tz, shifts) -> List[Tuple[float, float, str]]:
    st = _shift_starts(shifts)
    if not st:
        return []
    d = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    starts = []
    for day in range(-3, 2):
        base = (d + timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
        for m, name in st:
            starts.append(((base + timedelta(minutes=m)).timestamp(), name))
    starts.sort()
    return [(a, b, name) for (a, name), (b, _n) in zip(starts, starts[1:])]


def resolve_window(ctx, kind: str, shift: str, period: str, q: str = "") -> Tuple[float, float, str, str]:
    """Returns (start, stop, label, kind). kind: shift | daily | period."""
    now, tz = ctx["now"], ctx.get("tz")
    t = (q or "").lower()
    fmt = lambda x: (datetime.fromtimestamp(x, tz) if tz else datetime.fromtimestamp(x)).strftime("%d %b %H:%M")  # noqa: E731
    if kind == "shift":
        cands = _shift_candidates(now, tz, ctx.get("shifts"))
        if not cands:
            raise ReportError("No shift start times are set in the rig profile, so I cannot tell when a shift starts. Enter them in "
                              "Configure › Rig profile (Shift 1 starts / Shift 2 starts). Meanwhile I can make a daily report or a report for a set period.",
                              ["Daily report for today as PDF", "Report for the last 12 hours as PDF"])
        done = [c for c in cands if c[1] <= now]
        cur = next((c for c in cands if c[0] <= now < c[1]), None)
        sel = (shift or "current").lower()
        names = {c[2].lower() for c in cands}
        if sel in ("previous", "last") and done:
            c = done[-1]
        elif sel in names:
            started = [c for c in cands if c[2].lower() == sel and c[0] <= now]
            c = started[-1] if started else None
            if c is None:
                raise ReportError(f"No {sel} shift has started yet.", [])
        else:
            c = cur or (done[-1] if done else None)
        if c is None:
            raise ReportError("Could not determine the shift window.", [])
        b = min(c[1], now)
        running = c[1] > now
        return c[0], b, f"{c[2]} shift {fmt(c[0])} - {fmt(c[1])}" + (" (in progress, up to now)" if running else ""), "shift"
    if kind == "daily" and not period:
        period = "yesterday" if re.search(r"\byesterday\b", t) else "today"
    per = parse_period(period or q, now, tz, None) if (period or q) else None
    if not per:
        if kind == "daily":
            per = parse_period("today", now, tz, None)
        else:
            per = parse_period("last 12 hours", now, tz, None)
    a, b, lab = per
    if kind == "daily" and lab in ("today", "yesterday"):
        d0 = datetime.fromtimestamp(a, tz) if tz else datetime.fromtimestamp(a)
        lab = f"{'Today' if lab == 'today' else 'Yesterday'} {d0.strftime('%d %b %Y')} 00:00 - " + ("now" if lab == "today" else "24:00")
    return a, b, lab, ("daily" if kind == "daily" else "period")


# ------------------------------------------------------------------ data collection (read-only)
def _r(v, d=1):
    return None if v is None else round(float(v), d)


def collect(ctx, a: float, b: float) -> Dict[str, Any]:
    from services import assistant_tools as T
    rows, tag_sources, ok, err = ctx["rows"](a, b)
    an = ctx["analysis"](a, b)
    k = dict(ctx["kpis"](a, b))
    ds = ctx["data_status"](a, b)
    rop = an.get("rop") or {}
    k["drilling"] = k.get("drilling") or {"footage_m": rop.get("footage_m"), "on_bottom_rop_mph": rop.get("on_bottom_rop_mph"),
                                          "interval_rop_mph": rop.get("interval_rop_mph"), "drilling_s": rop.get("drilling_s")}
    c0 = an.get("connections") or {}
    k["connections"] = dict({"count": c0.get("count", 0), "median_s": c0.get("median_s"), "target_min": c0.get("target_min")}, **(k.get("connections") or {}))
    k["connections"].setdefault("median_s", c0.get("median_s"))
    trs = dict(k.get("trips") or {})
    for d in ("TRIP_IN", "TRIP_OUT"):
        ts = [t for t in ((an.get("trips") or {}).get("items") or []) if t["direction"] == d]
        dist = sum(t.get("distance_m") or 0 for t in ts)
        mv = sum((t.get("moving_s") or 0) + (t.get("stationary_s") or 0) for t in ts)
        base = {"count": len(ts), "distance_m": round(dist, 1), "speed_mph": round(dist / (mv / 3600), 1) if mv > 0 and dist else None}
        trs[d] = dict(base, **(trs.get(d) or {}))
        for kk, vv in base.items():
            trs[d].setdefault(kk, vv)
    k["trips"] = trs
    sig = {}
    for key in REPORT_SIGNALS:
        lab, unit = ctx["labels"].get(key, (key, ""))
        pts = [(x["t"], x[key]) for x in rows if isinstance(x.get(key), (int, float))]
        st = T.stats([v for _t, v in pts])
        sig[key] = {"label": lab, "unit": unit, "n": st["n"], "first": _r(st.get("first"), 2), "last": _r(st.get("last"), 2), "mean": _r(st.get("mean"), 2),
                    "min": _r(st.get("min"), 2), "max": _r(st.get("max"), 2), "points": pts}
    tot = an.get("operation_totals") or []
    span = sum(o["duration_s"] for o in tot) or 0
    conns = (an.get("connections") or {})
    trips = (an.get("trips") or {}).get("items") or []
    recs = [x for x in (an.get("records") or []) if x.get("kind") == "event"]
    auto = an.get("events") or []
    npt_h = sum(((x.get("payload") or {}).get("duration_h") or 0) for x in recs if str((x.get("payload") or {}).get("category")).upper() == "NPT")
    return {"rows_n": len(rows), "db_ok": ok, "db_error": err, "signals": sig, "activity": tot, "activity_span_s": span, "kpis": k,
            "connections": conns, "trips": trips, "records": recs, "auto_events": auto, "npt_h": _r(npt_h, 2) if recs else None,
            "quality": an.get("quality") or {}, "status": ds, "latest_t": an.get("latest_t"), "tags": sorted({t_ for v in tag_sources.values() for t_ in v})}


# ------------------------------------------------------------------ report rendering
def _fmt_factory(ctx):
    tz = ctx.get("tz")
    # no rig time zone -> server local time, the same clock the shift/day windows use
    short = lambda t: (datetime.fromtimestamp(t, tz) if tz else datetime.fromtimestamp(t)).strftime("%H:%M") if t else "-"  # noqa: E731
    full = lambda t: (datetime.fromtimestamp(t, tz) if tz else datetime.fromtimestamp(t)).strftime("%d %b %Y %H:%M") if t else "-"  # noqa: E731
    return short, full


def _tzlab(ctx) -> str:
    return ctx.get("tz_name") if ctx.get("tz") else "server local time"


def _v(x, unit="", d=1):
    if x is None:
        return "n/a"
    s = f"{x:,.{d}f}" if isinstance(x, (int, float)) else str(x)
    return f"{s} {unit}".strip()


def summary_rows(data) -> List[List[Any]]:
    k = data["kpis"]
    c, dr, tr = k["connections"], k["drilling"], k["trips"]
    s = data["signals"]
    rows = [
        ["Hole depth at start / end", f"{_v(s['depth']['first'], 'm', 2)} / {_v(s['depth']['last'], 'm', 2)}", "Depth tag, first and last sample"],
        ["Drilled footage", _v(dr.get("footage_m"), "m"), "Validated hole-depth increase"],
        ["On-bottom ROP", _v(dr.get("on_bottom_rop_mph"), "m/hr"), "Footage while drilling ÷ drilling time"],
        ["Drilling time", _v((dr.get("drilling_s") or 0) / 3600 if dr.get("drilling_s") is not None else None, "h", 2), "On bottom, WOB, pumps on"],
        ["Connections", _v(c.get("count"), "", 0), "Bottom-to-bottom, rule-based detection"],
        ["Median connection time", _v(c["median_s"] / 60 if c.get("median_s") else None, "min"), (f"Approved target {c['target_min']:g} min" if c.get("target_min") else "No approved target set")],
        ["Trip in speed", _v(tr["TRIP_IN"].get("speed_mph"), "m/hr", 0), f"{tr['TRIP_IN']['count']} trip part(s), {_v(tr['TRIP_IN'].get('distance_m'), 'm', 0)}"],
        ["Trip out speed", _v(tr["TRIP_OUT"].get("speed_mph"), "m/hr", 0), f"{tr['TRIP_OUT']['count']} trip part(s), {_v(tr['TRIP_OUT'].get('distance_m'), 'm', 0)}"],
        ["NPT recorded", _v(data["npt_h"], "h", 2) if data["npt_h"] is not None else "none recorded", "From NPT records entered in Configure"],
        ["Data coverage", _v(data["quality"].get("coverage_pct"), "%", 0), f"{data['rows_n']} samples; status: {data['status'].get('label')}"],
    ]
    return rows


def render_report_pdf(ctx, data, a, b, label, kind) -> bytes:
    short, full = _fmt_factory(ctx)
    sim = bool(ctx["source"]().get("simulated"))
    title = {"shift": "Shift report", "daily": "Daily drilling report", "period": "Drilling report"}[kind]
    doc = P.Doc(f"{title} - {ctx.get('rig') or ''} {ctx.get('well') or ''}")
    fl = P.Flow(doc, f"DrillBit Twin  ·  {title}  ·  Rig {ctx.get('rig') or '-'}  ·  Well {ctx.get('well') or '-'}",
                f"Generated {full(time.time())} ({_tzlab(ctx)}) on this PC by Ask DrillBit Twin. Read-only; calculated from the historian, nothing estimated.",
                SIM_BANNER if sim else None)
    p = fl.page
    # title block
    p.rect(fl.m, fl.y, fl.width, 64, fill=P.hexc("#0f172a"))
    p.rect(fl.m, fl.y, 5, 64, fill=P.hexc("#22d3ee"))
    p.text(fl.m + 16, fl.y + 24, title.upper(), 17, True, (1, 1, 1))
    p.text(fl.m + 16, fl.y + 42, P.fit(label, 10, fl.width - 30), 10, False, P.hexc("#a5f3fc"))
    p.text(fl.m + 16, fl.y + 56, P.fit(f"Rig {ctx.get('rig') or '-'}   ·   Well {ctx.get('well') or '-'}   ·   Time zone {_tzlab(ctx)}   ·   "
                                       f"{full(a)} to {full(b)}", 8, fl.width - 30), 8, False, P.hexc("#cbd5e1"))
    fl.y += 74
    k = data["kpis"]
    s = data["signals"]
    if not data["rows_n"]:
        fl.para(f"No historian samples in this period. Data status: {data['status'].get('label')} - {data['status'].get('detail')}", 10, P.hexc("#b91c1c"), True)
    fl.kpis([
        ("Hole depth (end)", _v(s["depth"]["last"], "m", 2), f"start {_v(s['depth']['first'], 'm', 2)}"),
        ("Drilled footage", _v(k["drilling"].get("footage_m"), "m"), "validated"),
        ("On-bottom ROP", _v(k["drilling"].get("on_bottom_rop_mph"), "m/hr"), _v((k["drilling"].get("drilling_s") or 0) / 3600, "h drilling", 2) if k["drilling"].get("drilling_s") is not None else ""),
        ("Connections", _v(k["connections"].get("count"), "", 0), ("median " + _v(k["connections"]["median_s"] / 60, "min")) if k["connections"].get("median_s") else "no median"),
        ("Trip in speed", _v(k["trips"]["TRIP_IN"].get("speed_mph"), "m/hr", 0), f"{k['trips']['TRIP_IN']['count']} part(s)"),
        ("Trip out speed", _v(k["trips"]["TRIP_OUT"].get("speed_mph"), "m/hr", 0), f"{k['trips']['TRIP_OUT']['count']} part(s)"),
        ("NPT recorded", _v(data["npt_h"], "h", 2) if data["npt_h"] is not None else "none", "from records"),
        ("Data coverage", _v(data["quality"].get("coverage_pct"), "%", 0), str(data["status"].get("label") or "")),
    ])
    fl.heading("Summary")
    fl.table(["Item", "Value", "Basis"], summary_rows(data), [150, 110, 260], align=["left", "right", "left"])
    fl.heading("Time by activity")
    act = data["activity"]
    span = data["activity_span_s"] or 1
    if act:
        fl.bars([(o["label"], o["duration_s"] / 3600, f"{o['duration_s'] / 3600:.2f} h  ({100 * o['duration_s'] / span:.0f} %)") for o in act])
    else:
        fl.para("No classified activity in this period.", 9, P.hexc("#64748b"))
    fl.heading("Drilling parameters")
    prow = [[v["label"], v["unit"], v["first"], v["last"], v["mean"], v["min"], v["max"], v["n"]] for key, v in s.items() if v["n"]]
    if prow:
        fl.table(["Parameter", "Unit", "Start", "End", "Mean", "Min", "Max", "Samples"], prow, [120, 45, 60, 60, 60, 60, 60, 55])
    else:
        fl.para("No parameter samples in this period.", 9, P.hexc("#64748b"))
    charts = [(key, col) for key, col in CHARTS if s.get(key, {}).get("n")]
    if charts:
        fl.heading("Trends")
        for i in range(0, len(charts), 2):
            pair = charts[i:i + 2]
            for j, (key, col) in enumerate(pair):
                v = s[key]
                fl.chart(v["label"], v["points"], v["unit"], col, 98, short, half=("left" if j == 0 else "right") if len(pair) == 2 else None)
    fl.heading("Connections")
    items = data["connections"].get("items") or []
    tgt = data["connections"].get("target_min")
    if items:
        fl.table(["Start", "MD (m)", "Duration (min)", "Above target (min)" if tgt else "Target", "Status"],
                 [[full(x["start"]), _r(x.get("depth")), _r(x["duration_s"] / 60), (_r(max(0, x["duration_s"] - tgt * 60) / 60) if tgt else "not set"), x.get("status") or "-"] for x in items],
                 [130, 70, 80, 90, 120])
    else:
        fl.para("No connections detected in this period.", 9, P.hexc("#64748b"))
    fl.heading("Trips")
    if data["trips"]:
        fl.table(["Direction", "Start", "End", "Distance (m)", "Time (h)", "Speed (m/hr)"],
                 [[("Trip in" if t["direction"] == "TRIP_IN" else "Trip out"), full(t.get("start")), full(t.get("end") or t.get("stop")), _r(t.get("distance_m"), 0),
                   _r(((t.get("moving_s") or 0) + (t.get("stationary_s") or 0)) / 3600, 2),
                   _r((t.get("distance_m") or 0) / ((((t.get("moving_s") or 0) + (t.get("stationary_s") or 0)) / 3600) or 1), 0) if (t.get("distance_m") and ((t.get("moving_s") or 0) + (t.get("stationary_s") or 0))) else None]
                  for t in data["trips"]], [70, 110, 110, 70, 60, 70])
    else:
        fl.para("No trips detected in this period.", 9, P.hexc("#64748b"))
    fl.heading("Events and NPT")
    ev_rows = [[full(x.get("event_time")), (x.get("payload") or {}).get("category") or "-", (x.get("payload") or {}).get("text") or "-", "record", _r((x.get("payload") or {}).get("duration_h"), 2)] for x in data["records"]]
    ev_rows += [[full(x.get("t") or x.get("start")), x.get("type") or x.get("kind") or "-", x.get("message") or x.get("text") or x.get("evidence") or "-", "detected",
                 _r((x.get("duration_s") or 0) / 3600, 2) if x.get("duration_s") else None] for x in data["auto_events"]]
    if ev_rows:
        fl.table(["Time", "Category / type", "Description", "Source", "Duration (h)"], ev_rows, [105, 90, 210, 55, 60])
    else:
        fl.para("No events recorded or detected in this period.", 9, P.hexc("#64748b"))
    fl.heading("Data and method notes")
    st = data["status"]
    fl.para(f"Data status: {st.get('label')} - {st.get('detail')}", 8.5)
    fl.para("All values are calculated by the DrillBit Twin analytics backend from the historian (read-only). Activities, connections and trips are "
            "detected by the rule-based classifier used on the Rig Analytics pages. Values shown as n/a had no data or no approved input; nothing is estimated "
            "or filled in. Targets and benchmarks are shown only when approved values are configured.", 8.5)
    if data["tags"]:
        fl.para("Tags used: " + ", ".join(data["tags"][:40]), 7.5, P.hexc("#64748b"))
    fl.finish()
    return doc.render()


def render_report_csv(ctx, data, a, b, label, kind) -> bytes:
    short, full = _fmt_factory(ctx)
    buf = io.StringIO()
    w = csv.writer(buf)
    if ctx["source"]().get("simulated"):
        w.writerow([f"# {SIM_BANNER}"])
    w.writerow(["# report", {"shift": "Shift report", "daily": "Daily drilling report", "period": "Drilling report"}[kind]])
    w.writerow(["# period", label]); w.writerow(["# from", full(a), "to", full(b), "time zone", _tzlab(ctx)])
    w.writerow(["# rig", ctx.get("rig"), "well", ctx.get("well")])
    w.writerow([]); w.writerow(["Summary", "Value", "Basis"])
    for r_ in summary_rows(data):
        w.writerow(r_)
    w.writerow([]); w.writerow(["Activity", "Hours", "% of period"])
    span = data["activity_span_s"] or 1
    for o in data["activity"]:
        w.writerow([o["label"], round(o["duration_s"] / 3600, 2), round(100 * o["duration_s"] / span, 1)])
    w.writerow([]); w.writerow(["Parameter", "Unit", "Start", "End", "Mean", "Min", "Max", "Samples"])
    for v in data["signals"].values():
        if v["n"]:
            w.writerow([v["label"], v["unit"], v["first"], v["last"], v["mean"], v["min"], v["max"], v["n"]])
    w.writerow([]); w.writerow(["Connection start", "MD (m)", "Duration (min)", "Status"])
    for x in data["connections"].get("items") or []:
        w.writerow([full(x["start"]), _r(x.get("depth")), _r(x["duration_s"] / 60), x.get("status") or ""])
    w.writerow([]); w.writerow(["Trip direction", "Start", "Distance (m)", "Moving + stand time (h)"])
    for t in data["trips"]:
        w.writerow([t["direction"], full(t.get("start")), _r(t.get("distance_m"), 0), _r(((t.get("moving_s") or 0) + (t.get("stationary_s") or 0)) / 3600, 2)])
    w.writerow([]); w.writerow(["Event time", "Category", "Description", "Source", "Duration (h)"])
    for x in data["records"]:
        pl = x.get("payload") or {}
        w.writerow([full(x.get("event_time")), pl.get("category"), pl.get("text"), "record", pl.get("duration_h")])
    for x in data["auto_events"]:
        w.writerow([full(x.get("t") or x.get("start")), x.get("type") or x.get("kind"), x.get("message") or x.get("text") or x.get("evidence"), "detected",
                    _r((x.get("duration_s") or 0) / 3600, 2) if x.get("duration_s") else ""])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def make_report(ctx, args: Dict[str, Any], q: str = "") -> Dict[str, Any]:
    kind = (args.get("kind") or "").lower()
    if kind not in ("shift", "daily", "period"):
        kind = "shift" if "shift" in q.lower() else ("daily" if re.search(r"\b(daily|day report|ddr|today|yesterday)\b", q.lower()) else "period")
    fmt = (args.get("format") or "pdf").lower()
    fmt = "csv" if fmt in ("csv", "excel", "xlsx", "xls", "spreadsheet") else "pdf"
    a, b, label, kind = resolve_window(ctx, kind, args.get("shift") or "", args.get("period") or "", q)
    data = collect(ctx, a, b)
    sim = bool(ctx["source"]().get("simulated"))
    title = {"shift": "Shift report", "daily": "Daily drilling report", "period": "Drilling report"}[kind]
    stamp = (datetime.fromtimestamp(a, ctx.get("tz")) if ctx.get("tz") else datetime.fromtimestamp(a)).strftime("%Y%m%d_%H%M")
    name = f"{'SIMULATED_' if sim else ''}{title.replace(' ', '_')}_{ctx.get('rig') or 'rig'}_{stamp}.{fmt}"
    blob = render_report_pdf(ctx, data, a, b, label, kind) if fmt == "pdf" else render_report_csv(ctx, data, a, b, label, kind)
    f = save_file(name, blob, {"format": fmt, "title": f"{title} - {label}", "kind": kind, "start": a, "stop": b, "simulated": sim,
                               "rig": ctx.get("rig"), "well": ctx.get("well"), "user": ctx.get("user")})
    k = data["kpis"]
    parts = []
    if data["signals"]["depth"]["last"] is not None:
        parts.append(f"hole depth {data['signals']['depth']['last']:.2f} m")
    if k["drilling"].get("footage_m") is not None:
        parts.append(f"footage {k['drilling']['footage_m']} m")
    if k["drilling"].get("on_bottom_rop_mph") is not None:
        parts.append(f"on-bottom ROP {k['drilling']['on_bottom_rop_mph']} m/hr")
    parts.append(f"{k['connections'].get('count', 0)} connection(s)")
    if data["npt_h"]:
        parts.append(f"NPT {data['npt_h']} h")
    simtxt = " (SIMULATED)" if sim else ""
    txt = (f"{title}{simtxt} ready ({fmt.upper()}): {label}. " + (_cap("; ".join(parts)) + ". " if data["rows_n"] else "There were no historian samples in this period, so the report shows the data status only. ")
           + "Download it below.")
    return {"text": txt, "facts": {"report": title, "period": label, "format": fmt, "summary": {r_[0]: r_[1] for r_ in summary_rows(data)}},
            "blocks": [{"type": "table", "columns": ["Item", "Value", "Basis"], "time_cols": [], "rows": summary_rows(data)}],
            "files": [f], "window": (a, b)}


# ------------------------------------------------------------------ generic export of any answer
def export_results(ctx, results: List[Dict[str, Any]], fmt: str, question: str) -> Optional[Dict[str, Any]]:
    fmt = "csv" if fmt in ("csv", "excel", "xlsx", "xls", "spreadsheet") else "pdf"
    blocks = [b_ for r_ in results for b_ in (r_.get("blocks") or [])]
    texts = [r_.get("text") or "" for r_ in results]
    if not blocks and not any(texts):
        return None
    sim = bool(ctx["source"]().get("simulated"))
    short, full = _fmt_factory(ctx)
    ev = next((r_.get("evidence") for r_ in results if r_.get("evidence")), None) or {}
    title = re.sub(r"\b(as|in|to|into)?\s*(a\s+)?(pdf|csv|excel|xlsx|spreadsheet|file)\b", "", question, flags=re.I)
    title = re.sub(r"\b(export|download|generate|give me|create|make|save|send)\b", "", title, flags=re.I).strip(" ,.?") or "Ask DrillBit Twin result"
    title = title[:1].upper() + title[1:]
    cell = lambda b_, j, c: (full(c) if (j in (b_.get("time_cols") or []) and isinstance(c, (int, float))) else c)  # noqa: E731
    if fmt == "pdf":
        doc = P.Doc(title)
        fl = P.Flow(doc, f"DrillBit Twin  ·  Ask DrillBit Twin export  ·  Rig {ctx.get('rig') or '-'}  ·  Well {ctx.get('well') or '-'}",
                    f"Generated {full(time.time())} ({_tzlab(ctx)}) on this PC by Ask DrillBit Twin. Read-only; calculated from the historian, nothing estimated.",
                    SIM_BANNER if sim else None)
        p = fl.page
        p.rect(fl.m, fl.y, fl.width, 52, fill=P.hexc("#0f172a"))
        p.rect(fl.m, fl.y, 5, 52, fill=P.hexc("#22d3ee"))
        p.text(fl.m + 16, fl.y + 22, P.fit(title, 14, fl.width - 30, True), 14, True, (1, 1, 1))
        if ev.get("start"):
            p.text(fl.m + 16, fl.y + 40, P.fit(f"{full(ev['start'])} to {full(ev['stop'])} ({_tzlab(ctx)})  ·  {ev.get('source') or ''}", 8.5, fl.width - 30), 8.5, False, P.hexc("#a5f3fc"))
        fl.y += 62
        fl.heading("Answer")
        for t_ in texts:
            if t_:
                fl.para(t_, 9.5)
        for b_ in blocks:
            if b_.get("type") == "multichart":
                for sr in b_.get("series") or []:
                    fl.chart(sr["label"], [(x[0], x[1]) for x in sr.get("points") or []], sr.get("unit") or "", sr.get("color") or "#0891b2", 110, short)
            elif b_.get("type") == "chart":
                fl.chart(b_.get("title") or "", [(x[0], x[1]) for x in b_.get("points") or []], "", "#0891b2", 150, short)
            elif b_.get("type") == "table" and b_.get("rows"):
                fl.table(b_["columns"], [[cell(b_, j, c) for j, c in enumerate(r_)] for r_ in b_["rows"]])
            elif b_.get("type") == "kv":
                fl.table(["Item", "Value"], b_["rows"])
        if ev:
            fl.heading("Evidence")
            fl.table(["Item", "Value"], [["Source", ev.get("source")], ["Rig / well", f"{ev.get('rig') or '-'} / {ev.get('well') or '-'}"],
                                         ["Period", f"{full(ev.get('start'))} to {full(ev.get('stop'))}" if ev.get("start") else "-"], ["Units", ev.get("units") or "-"],
                                         ["Coverage", ev.get("coverage") or "-"], ["Tags", ", ".join(ev.get("tags") or []) or "-"]], [120, 400])
        fl.finish()
        blob = doc.render()
    else:
        buf = io.StringIO()
        w = csv.writer(buf)
        if sim:
            w.writerow([f"# {SIM_BANNER}"])
        w.writerow(["# question", question]); w.writerow(["# rig", ctx.get("rig"), "well", ctx.get("well")])
        if ev.get("start"):
            w.writerow(["# period", full(ev["start"]), full(ev["stop"]), _tzlab(ctx)])
        for t_ in texts:
            if t_:
                w.writerow(["# answer", t_])
        for b_ in blocks:
            w.writerow([])
            if b_.get("type") == "multichart":
                ser = b_.get("series") or []
                w.writerow([f"time ({_tzlab(ctx)})"] + [f"{sr['label']} ({sr.get('unit') or ''})" for sr in ser])
                times = sorted({x[0] for sr in ser for x in sr.get("points") or []})
                look = [{x[0]: x[1] for x in sr.get("points") or []} for sr in ser]
                for t_ in times:
                    w.writerow([full(t_)] + [lk.get(t_, "") for lk in look])
            elif b_.get("type") == "chart":
                w.writerow([f"time ({_tzlab(ctx)})", b_.get("title") or "value"])
                for x in b_.get("points") or []:
                    w.writerow([full(x[0]), x[1]])
            elif b_.get("type") == "table":
                w.writerow(b_["columns"])
                for r_ in b_["rows"]:
                    w.writerow([cell(b_, j, c) for j, c in enumerate(r_)])
        blob = ("﻿" + buf.getvalue()).encode("utf-8")
    stamp = datetime.now(ctx.get("tz")).strftime("%Y%m%d_%H%M") if ctx.get("tz") else time.strftime("%Y%m%d_%H%M")
    name = f"{'SIMULATED_' if sim else ''}{_safe_name(title)[:60]}_{stamp}.{fmt}"
    return save_file(name, blob, {"format": fmt, "title": title, "kind": "export", "simulated": sim, "rig": ctx.get("rig"), "well": ctx.get("well"),
                                  "user": ctx.get("user")})
