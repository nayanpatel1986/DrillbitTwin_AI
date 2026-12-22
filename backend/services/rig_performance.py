"""Rig Performance (page 5): Today / Shift / Connections / Trips / ILT-NPT.

Definitions (also returned to the UI in ``definitions``):

* Time base. Every second of a window is assigned to exactly one category, so category
  durations always add up to the window:
    1. sensor activity from the operation classifier (drilling, connection, trip, circulation,
       reaming, other = stationary, unknown) with each sample holding until the next one;
       stretches without samples longer than the gap limit are "no data";
    2. recorded NPT (crew event records with category NPT) overrides (1) - also inside data gaps;
    3. ILT overrides the remaining connection / trip time: for each connection, the time above the
       approved connection target; for each trip leg, the time above distance / approved trip rate.
       The excess is placed at the end of the event. NPT overlap is never counted as ILT.
* Covered time = window - no data.   Percentages use covered time unless stated.
* Rig efficiency = (covered - NPT - ILT) / covered.
* Connection efficiency = sum(min(duration, target)) / sum(duration)   (needs target).
* Trip efficiency = sum(min(actual, benchmark)) / sum(actual), benchmark = distance / trip rate target.
* Utilization = (covered - NPT - other - unknown) / covered.
* Equipment availability = 1 - NPT with an equipment-repair reason / covered.
* A connection FAILS when it is above target or overlaps recorded NPT; a trip leg FAILS when it
  overlaps recorded NPT or its string speed peak exceeds the configured limit. Legs still in
  progress or cut by the window start are not rated.
Mechanical efficiency, OEE and crew efficiency need methods / inputs that are not configured
and are reported as unavailable.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

from services import drillstring as dsm
from services.drilling_analytics import validated_footage

CAT_OF_OP = {"DRILLING_ROTARY": "drilling", "DRILLING_SLIDE": "drilling", "DRILLING_UNKNOWN": "drilling", "CONNECTION": "connection", "TRIP_IN": "trip",
             "TRIP_OUT": "trip", "CIRCULATING": "circulation", "REAMING": "reaming", "STATIONARY": "other", "UNKNOWN": "unknown"}
CAT_LABEL = {"drilling": "Drilling", "connection": "Connections", "trip": "Trips", "circulation": "Circulation", "reaming": "Reaming",
             "ilt": "ILT", "npt": "NPT", "other": "Other (stationary)", "unknown": "Unclassified", "no_data": "No data"}
CAT_ORDER = ["drilling", "connection", "trip", "circulation", "reaming", "ilt", "npt", "other", "unknown", "no_data"]
ACTIVE = ("drilling", "connection", "trip", "circulation", "reaming")


def _r(v, d=1):
    return None if v is None else round(v, d)


def _pct(a, b, d=1):
    return round(100.0 * a / b, d) if b else None


# ------------------------------------------------------------------ windows

def tz_of(name: Optional[str]):
    if ZoneInfo and name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return None


def today_window(now: float, tz) -> Tuple[float, float, str]:
    d = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    mid = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return mid.timestamp(), now, f"Today {mid.strftime('%d %b')} 00:00 – now"


def shift_window(now: float, tz, shifts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Current shift from the rig profile start times (HH:MM in the rig time zone)."""
    starts = []
    for s in shifts or []:
        try:
            hh, mm = [int(x) for x in str(s.get("start", "")).split(":")[:2]]
            starts.append((hh * 60 + mm, s.get("name") or str(s.get("start"))))
        except Exception:
            continue
    if not starts:
        return None
    starts.sort()
    d = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    cands = []
    for day in (-1, 0, 1):
        base = (d + timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
        for m, name in starts:
            cands.append(((base + timedelta(minutes=m)).timestamp(), name))
    cands.sort()
    cur = max((c for c in cands if c[0] <= now), key=lambda c: c[0])
    nxt = min((c for c in cands if c[0] > now), key=lambda c: c[0])
    f = (lambda t: datetime.fromtimestamp(t, tz).strftime("%H:%M")) if tz else (lambda t: datetime.fromtimestamp(t).strftime("%H:%M"))
    return {"start": cur[0], "end": nxt[0], "name": cur[1], "label": f"{cur[1]} shift ({f(cur[0])} – {f(nxt[0])})"}


# ------------------------------------------------------------------ interval helpers

def union(iv: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[List[float]] = []
    for a, b in sorted(x for x in iv if x[1] > x[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def overlap(a: float, b: float, iv: List[Tuple[float, float]]) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in iv)


def subtract(a: float, b: float, iv: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    parts = [(a, b)]
    for x, y in iv:
        nxt = []
        for p, q in parts:
            if y <= p or x >= q:
                nxt.append((p, q))
                continue
            if x > p:
                nxt.append((p, x))
            if y < q:
                nxt.append((y, q))
        parts = nxt
    return parts


def override(pieces: List[List[Any]], iv: List[Tuple[float, float]], cat: str, src: Optional[str] = None, only=None) -> List[List[Any]]:
    """Reassign the parts of ``pieces`` inside ``iv`` to ``cat`` (only from categories in ``only``)."""
    if not iv:
        return pieces
    out = []
    for p in pieces:
        a, b, c = p[0], p[1], p[2]
        if only is not None and c not in only:
            out.append(p)
            continue
        inside = [(max(a, x), min(b, y)) for x, y in iv if y > a and x < b]
        if not inside:
            out.append(p)
            continue
        for x, y in subtract(a, b, inside):
            out.append([x, y, c, p[3] if len(p) > 3 else None])
        for x, y in inside:
            out.append([x, y, cat, src])
    out.sort(key=lambda p: p[0])
    return out


def clip_pieces(pieces, a, b):
    return [[max(p[0], a), min(p[1], b), p[2], p[3] if len(p) > 3 else None] for p in pieces if p[1] > a and p[0] < b]


def merge(pieces):
    out = []
    for p in pieces:
        if out and out[-1][2] == p[2] and abs(out[-1][1] - p[0]) < 1e-6 and out[-1][3] == p[3]:
            out[-1][1] = p[1]
        else:
            out.append(list(p))
    return out


def totals(pieces) -> Dict[str, float]:
    t: Dict[str, float] = {}
    for p in pieces:
        t[p[2]] = t.get(p[2], 0.0) + (p[1] - p[0])
    return t


# ------------------------------------------------------------------ main

def build(rows: List[Dict[str, Any]], ops: List[str], analysis: Dict[str, Any], records: List[Dict[str, Any]],
          cfg: Dict[str, Any], kpi_win: Tuple[float, float, str], tl_win: Tuple[float, float, str], now: float,
          programme: Optional[Dict[str, Any]] = None, tz=None, wellbore: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    W0, W1, wlabel = kpi_win
    L0, L1, llabel = tl_win
    A0, A1 = min(W0, L0), max(W1, min(L1, now))
    gap = max(cfg.get("gap_s") or 30.0, 3 * (analysis.get("sample_s") or 0))
    times = [r["t"] for r in rows]
    n = len(rows)
    target_c = cfg.get("connection_target_min")
    target_c_s = target_c * 60 if target_c else None
    rate_t = cfg.get("trip_rate_target_mph")
    slimit = cfg.get("trip_speed_limit_mps")

    # ---- 1. sensor activity pieces (each sample holds until the next one)
    pieces: List[List[Any]] = []
    cursor = A0
    for i in range(n):
        t = times[i]
        if t < A0 or t > A1:
            continue
        if t - cursor > 1e-6:
            pieces.append([cursor, t, "no_data", None])
        nxt = times[i + 1] if i + 1 < n else None
        end = nxt if (nxt is not None and nxt - t <= gap) else t + min(gap, analysis.get("sample_s") or 5.0)
        end = min(end, A1)
        if end > t:
            pieces.append([t, end, CAT_OF_OP.get(ops[i], "unknown"), None])
        cursor = max(cursor, end)
    if A1 - cursor > 1e-6:
        pieces.append([cursor, A1, "no_data", None])
    pieces = merge(pieces)

    # ---- 2. recorded NPT overrides everything (incl. data gaps)
    npt_recs = []
    for r in records:
        p = r.get("payload") or {}
        if r.get("kind") == "event" and p.get("category") == "NPT" and r.get("event_time") is not None and (p.get("duration_s") or 0) > 0:
            a, b = r["event_time"], r["event_time"] + float(p["duration_s"])
            if b > A0 and a < A1:
                npt_recs.append({"start": a, "end": b, "duration_s": b - a, "reason": p.get("reason") or "Unspecified", "text": p.get("text") or "",
                                 "md": r.get("md"), "source": r.get("source")})
    npt_u = union([(x["start"], x["end"]) for x in npt_recs])
    for x in npt_recs:
        pieces = override(pieces, [(max(x["start"], A0), min(x["end"], A1))], "npt", x["reason"])

    def cat_iv(a, b, cat):
        return [(max(p[0], a), min(p[1], b)) for p in pieces if p[2] == cat and p[1] > a and p[0] < b]

    def carve(free, excess, src, a):
        need = excess
        for x, y in reversed(free):
            take = min(need, y - x)
            if take > 0:
                ilt_iv.append((y - take, y, src, a))
            need -= take
            if need <= 1e-6:
                break

    # ---- 3. ILT: excess above approved benchmarks, taken from the end of the event's own
    #         connection / trip time (NPT, circulation and long stationary periods excluded)
    conns = (analysis.get("connections") or {}).get("items") or []
    trips = (analysis.get("trips") or {}).get("items") or []
    ilt_iv: List[Tuple[float, float, str, float]] = []   # (a, b, source, t_event_start)
    conn_rows = []
    for c in conns:
        a, b = c["start"], c["end"]
        npt_s = overlap(a, b, npt_u)
        free = cat_iv(a, b, "connection")
        actual = sum(y - x for x, y in free)
        excess = max(0.0, actual - target_c_s) if target_c_s else None
        if excess:
            carve(free, excess, "connection", a)
        conn_rows.append({"start": a, "end": b, "duration_s": _r(b - a, 0), "actual_s": actual, "npt_s": npt_s, "excess_s": excess, "depth": c.get("depth"),
                          "phases": c.get("phases")})
    trip_rows = []
    sp, _bs, slips = dsm.kinematics(rows, cfg)
    for tr in trips:
        a, b = tr["start"], tr["end"]
        npt_s = overlap(a, b, npt_u)
        free = cat_iv(a, b, "trip")
        actual = sum(y - x for x, y in free)
        d_ = "in" if tr["direction"] == "TRIP_IN" else "out"
        rt_dir = cfg.get(f"trip_rate_target_{d_}_mph") or rate_t
        bench = (tr["distance_m"] / rt_dir * 3600.0) if (rt_dir and tr.get("distance_m")) else None
        # approved cased / open-hole benchmarks: split the bit travel at the installed shoe
        tb, shoe = (cfg.get("_trip_bm") or {}).get(d_) or {}, cfg.get("_shoe_md")
        if tb.get("cased") and tb.get("open") and shoe and tr.get("bit_start") is not None and tr.get("bit_end") is not None:
            lo, hi = sorted((float(tr["bit_start"]), float(tr["bit_end"])))
            cased_m = max(0.0, min(hi, shoe) - lo)
            open_m = max(0.0, hi - max(lo, shoe))
            if cased_m + open_m > 0:
                bench = cased_m / tb["cased"] * 3600.0 + open_m / tb["open"] * 3600.0
        excess = max(0.0, actual - bench) if bench is not None else None
        if excess:
            carve(free, excess, "trip", a)
        i0 = next((i for i in range(n) if times[i] >= a), n)
        peak = max((abs(sp[i]) for i in range(i0, n) if times[i] <= b and sp[i] is not None), default=None)
        trip_rows.append({"start": a, "end": b, "direction": tr["direction"], "distance_m": tr.get("distance_m"), "bit_start": tr.get("bit_start"),
                          "bit_end": tr.get("bit_end"), "duration_s": _r(b - a, 0), "actual_s": actual, "npt_s": npt_s, "benchmark_s": bench,
                          "excess_s": excess, "peak_speed_mps": _r(peak, 2), "stands": tr.get("stands"), "rate_mph": tr.get("trip_speed_mph")})
    for a, b, src, _t in ilt_iv:
        pieces = override(pieces, [(a, b)], "ilt", src, only=("connection", "trip"))
    pieces = merge(sorted(pieces, key=lambda p: p[0]))

    # ---- windows
    def window_block(a, b):
        pc = clip_pieces(pieces, a, b)
        tot = totals(pc)
        span = b - a
        covered = span - tot.get("no_data", 0.0)
        npt = tot.get("npt", 0.0)
        ilt = tot.get("ilt", 0.0)
        dist = [{"key": k, "label": CAT_LABEL[k], "s": _r(tot.get(k, 0.0), 0), "pct": _pct(tot.get(k, 0.0), span)} for k in CAT_ORDER if tot.get(k, 0.0) > 0.5]
        # same validated footage as the Drilling page (hole-depth high-water mark; rises across data gaps not counted)
        idx = [i for i in range(n) if a <= times[i] <= b]
        fcfg = {**cfg, "gap_s": gap}
        fcfg.setdefault("max_rop_mph", 250.0)
        fcfg.setdefault("depth_reset_m", 1.0)
        fp = validated_footage([rows[i] for i in idx], [ops[i] for i in idx], fcfg) if idx else None
        meters = (fp["drilling_m"] + fp["other_m"]) if fp else 0.0
        meters_gap = fp["gap_m"] if fp else None
        eq_npt = 0.0
        for x in npt_recs:
            if str(x["reason"]).lower().startswith("equipment"):
                eq_npt += overlap(max(x["start"], a), min(x["end"], b), [(a, b)])
        other = tot.get("other", 0.0) + tot.get("unknown", 0.0)
        # efficiency KPIs only when enough of the window is classified (not unknown and not without data)
        classified = max(0.0, span - tot.get("no_data", 0.0) - tot.get("unknown", 0.0))
        min_pct = cfg.get("kpi_min_classified_pct")
        min_pct = 80.0 if min_pct is None else float(min_pct)
        enough = span > 0 and 100.0 * classified / span >= min_pct
        eff_note = None if enough else (f"Insufficient data: {_pct(classified, span) or 0:g} % of the period is classified "
                                        f"(needs at least {min_pct:g} %; unknown {_r(tot.get('unknown', 0.0) / 60, 0)} min, no data {_r(tot.get('no_data', 0.0) / 60, 0)} min)")
        cw = [c for c in conn_rows if a <= c["start"] < b]
        tw = [t for t in trip_rows if a <= t["start"] < b or (t["start"] < a <= t["end"])]
        c_tot = sum(c["actual_s"] for c in cw)
        c_eff = _pct(sum(min(c["actual_s"], target_c_s) for c in cw), c_tot) if (target_c_s and c_tot) else None
        t_done = [t for t in tw if t["benchmark_s"] is not None and t["start"] >= a and t["end"] <= b and t["start"] > A0 + 60]
        t_tot = sum(t["actual_s"] for t in t_done)
        t_eff = _pct(sum(min(t["actual_s"], t["benchmark_s"]) for t in t_done), t_tot) if t_tot else None
        return {"start": a, "stop": b, "span_s": _r(span, 0), "covered_s": _r(covered, 0), "no_data_s": _r(tot.get("no_data", 0.0), 0),
                "npt_s": _r(npt, 0), "ilt_s": _r(ilt, 0), "meters": _r(meters, 1), "meters_gap_unattributed": _r(meters_gap, 1),
                "rig_efficiency_pct": _pct(covered - npt - ilt, covered) if covered > 0 and enough else None,
                "classified_pct": _pct(classified, span), "efficiency_note": eff_note,
                "connection_efficiency_pct": c_eff, "trip_efficiency_pct": t_eff,
                "utilization_pct": _pct(covered - npt - other, covered) if covered > 0 and enough else None,
                "equipment_availability_pct": _pct(covered - eq_npt, covered) if covered > 0 else None,
                "productive_pct": _pct(sum(tot.get(k, 0.0) for k in ACTIVE), covered) if covered > 0 else None,
                "npt_pct": _pct(npt, covered), "ilt_pct": _pct(ilt, covered), "distribution": dist,
                "ilt_events": len({(src, t0) for x, y, src, t0 in ilt_iv if y > a and x < b}),
                "ilt_by_source": {s: _r(sum(min(y, b) - max(x, a) for x, y, src, _ in ilt_iv if src == s and y > a and x < b), 0) for s in ("connection", "trip")}}

    W = window_block(W0, W1)
    timeline = [{"a": _r(p[0], 1), "b": _r(p[1], 1), "cat": p[2], "src": p[3]} for p in merge(clip_pieces(pieces, L0, min(L1, A1)))]

    # ---- NPT / losses (kpi window)
    def in_w(x):
        return x["end"] > W0 and x["start"] < W1
    npt_w = [x for x in npt_recs if in_w(x)]
    by_reason: Dict[str, float] = {}
    for x in npt_w:
        by_reason[x["reason"]] = by_reason.get(x["reason"], 0.0) + overlap(max(x["start"], W0), min(x["end"], W1), [(W0, W1)])
    top_npt = sorted(({"label": k, "s": _r(v, 0), "pct": _pct(v, sum(by_reason.values()))} for k, v in by_reason.items()), key=lambda x: -x["s"])
    major = max(npt_w, key=lambda x: x["duration_s"], default=None)
    losses = [{"label": f"NPT – {k}", "kind": "npt", "s": _r(v, 0)} for k, v in by_reason.items()]
    for s, lab in (("connection", "ILT – connections"), ("trip", "ILT – trips")):
        if W["ilt_by_source"].get(s):
            losses.append({"label": lab, "kind": "ilt", "s": W["ilt_by_source"][s]})
    tot_loss = sum(x["s"] for x in losses)
    for x in losses:
        x["pct"] = _pct(x["s"], tot_loss)
    losses.sort(key=lambda x: -x["s"])

    # cumulative loss trend over the kpi window
    cum = []
    steps = 96
    dt = max(60.0, (W1 - W0) / steps)
    t = W0
    while t <= W1 + 1e-6:
        pc = totals(clip_pieces(pieces, W0, t)) if t > W0 else {}
        cum.append({"t": _r(t, 0), "npt_h": _r(pc.get("npt", 0.0) / 3600, 3), "ilt_h": _r(pc.get("ilt", 0.0) / 3600, 3),
                    "total_h": _r((pc.get("npt", 0.0) + pc.get("ilt", 0.0)) / 3600, 3)})
        t += dt

    # ---- depth progress (actual vs planned)
    prog_pts = []
    stride = max(1, sum(1 for r in rows if W0 <= r["t"] <= W1) // 240)
    k = 0
    for r in rows:
        if W0 <= r["t"] <= W1 and r.get("depth") is not None:
            if k % stride == 0:
                prog_pts.append({"t": r["t"], "depth": _r(r["depth"], 1), "bit": _r(r.get("bit_depth"), 1)})
            k += 1
    plan_reason = None
    ms = (programme or {}).get("milestones") or {}
    items = sorted((m for m in ms.get("items") or [] if isinstance(m.get("day"), (int, float)) and isinstance(m.get("md"), (int, float))), key=lambda m: m["day"])
    day0 = None
    if ms.get("day_zero_date") and len(items) >= 2:
        try:
            d0 = datetime.fromisoformat(str(ms["day_zero_date"])[:10])
            day0 = (d0.replace(tzinfo=tz) if tz else d0).timestamp()
        except Exception:
            day0 = None
    if day0 is None:
        plan_reason = "Planned curve needs programme milestones (day, depth) and a day-zero date."
    else:
        for pnt in prog_pts:
            dd = (pnt["t"] - day0) / 86400.0
            if dd < items[0]["day"] or dd > items[-1]["day"]:
                continue
            for j in range(len(items) - 1):
                if items[j]["day"] <= dd <= items[j + 1]["day"]:
                    f = (dd - items[j]["day"]) / ((items[j + 1]["day"] - items[j]["day"]) or 1)
                    pnt["planned"] = _r(items[j]["md"] + f * (items[j + 1]["md"] - items[j]["md"]), 1)
                    break

    # ---- connections block (rated within kpi window, timeline over tl window)
    flow_on = cfg.get("flow_on") or 50

    def conn_phases(c):
        ph = c.get("phases")
        if not ph:
            return None
        s_in = c["start"] + ph["bottom_to_slips_s"]
        s_out = c["end"] - ph["slips_to_bottom_s"]
        i0 = next((i for i in range(n) if times[i] >= s_out), n)
        p_on = next((times[i] for i in range(i0, n) if times[i] <= c["end"] and (rows[i].get("flow_in") or 0) > flow_on), None)
        out = [("bottom_to_slips", c["start"], s_in), ("in_slips", s_in, s_out)]
        if p_on is not None:
            out += [("slips_to_pumps", s_out, p_on), ("pumps_to_bottom", p_on, c["end"])]
        else:
            out += [("slips_to_bottom", s_out, c["end"])]
        return [(k, a, b) for k, a, b in out if b > a]
    PH_LABEL = {"bottom_to_slips": "Off bottom → slips in", "in_slips": "In slips (slips-to-slips)", "slips_to_pumps": "Slips out → pumps on",
                "pumps_to_bottom": "Pumps on → on bottom", "slips_to_bottom": "Slips out → on bottom"}
    for c in conn_rows:
        c["phase_iv"] = conn_phases(c)
        c["failed"] = bool((c["excess_s"] or 0) > 0 or c["npt_s"] > 0) if (target_c_s or c["npt_s"] > 0) else None
        c["status"] = ("NPT overlap" if c["npt_s"] > 0 else "Above target" if (c["excess_s"] or 0) > 0 else "Within target") if target_c_s else ("NPT overlap" if c["npt_s"] > 0 else "No target")
    cw = [c for c in conn_rows if W0 <= c["start"] < W1]
    cl = [c for c in conn_rows if L0 <= c["start"] < L1]
    durs = [c["actual_s"] for c in cw]
    ph_tot: Dict[str, float] = {}
    ph_vals: Dict[str, List[float]] = {}
    for c in cw:
        for k2, a, b in c["phase_iv"] or []:
            ph_tot[k2] = ph_tot.get(k2, 0.0) + (b - a)
    for c in cl:   # baseline: median phase time over the timeline window (last 24 h / shift)
        for k2, a, b in c["phase_iv"] or []:
            ph_vals.setdefault(k2, []).append(b - a)
    med = {k2: statistics.median(v) for k2, v in ph_vals.items() if v}
    delays: Dict[str, float] = {}
    for c in cw:
        if (c["excess_s"] or 0) > 0:
            got = 0.0
            for k2, a, b in c["phase_iv"] or []:
                ex = (b - a) - med.get(k2, b - a)
                if ex > 0:
                    delays[PH_LABEL[k2]] = delays.get(PH_LABEL[k2], 0.0) + ex
                    got += ex
            if got <= 0:
                delays["Above target, no single phase above median"] = delays.get("Above target, no single phase above median", 0.0) + c["excess_s"]
        if c["npt_s"] > 0:
            delays["Recorded NPT during connection"] = delays.get("Recorded NPT during connection", 0.0) + c["npt_s"]
    dsum = sum(delays.values())
    mean = sum(durs) / len(durs) if durs else None
    sd = statistics.pstdev(durs) if len(durs) > 1 else None
    rated = [c for c in cw if c["failed"] is not None]
    connections = {
        "count": len(cw), "efficiency_pct": W["connection_efficiency_pct"], "mean_s": _r(mean, 0), "min_s": _r(min(durs), 0) if durs else None,
        "max_s": _r(max(durs), 0) if durs else None, "target_s": target_c_s,
        "failed": sum(1 for c in rated if c["failed"]) if rated else None, "successful": sum(1 for c in rated if not c["failed"]) if rated else None,
        "npt_s": _r(sum(c["npt_s"] for c in cw), 0), "ilt_s": W["ilt_by_source"].get("connection"),
        "phase_source": (analysis.get("connections") or {}).get("phase_source"),
        "phase_dist": [{"key": k2, "label": PH_LABEL[k2], "s": _r(v, 0), "pct": _pct(v, sum(ph_tot.values()))} for k2, v in ph_tot.items()],
        "delays": sorted(({"label": k2, "s": _r(v, 0), "pct": _pct(v, dsum)} for k2, v in delays.items()), key=lambda x: -x["s"]),
        "timeline": [{"start": c["start"], "end": c["end"], "phases": [{"k": k2, "a": a, "b": b} for k2, a, b in c["phase_iv"] or []],
                      "npt": [(max(x, c["start"]), min(y, c["end"])) for x, y in npt_u if y > c["start"] and x < c["end"]],
                      "status": c["status"]} for c in cl],
        "trend": [{"t": c["start"], "min": _r(c["actual_s"] / 60, 2), "status": c["status"], "depth": c["depth"]} for c in cl],
        "indicators": {
            "within_target_pct": _pct(sum(1 for c in cw if (c["excess_s"] or 0) <= 0 and c["npt_s"] == 0), len(cw)) if (target_c_s and cw) else None,
            "avg_vs_target_pct": _r(min(100.0, 100.0 * target_c_s / mean), 1) if (target_c_s and mean) else None,
            "consistency_pct": _r(max(0.0, 100.0 * (1 - sd / mean)), 1) if (sd is not None and mean) else None,
            "phase_coverage_pct": _pct(sum(1 for c in cw if c["phase_iv"]), len(cw)) if cw else None},
    }

    # ---- trips block
    def trip_activity(tr):
        """Per-trip activity intervals from samples: out / in / slips / circ / stationary / npt."""
        segs = []
        i0 = next((i for i in range(n) if times[i] >= tr["start"]), n)
        for i in range(i0, n):
            t0 = times[i]
            if t0 > tr["end"]:
                break
            t1 = min(times[i + 1] if i + 1 < n and times[i + 1] - t0 <= gap else t0 + 5, tr["end"])
            if t1 <= t0:
                continue
            if overlap(t0, t1, npt_u) > 0.5 * (t1 - t0):
                cat = "npt"
            elif ops[i] in ("CIRCULATING", "REAMING"):
                cat = "circ"
            elif slips[i]:
                cat = "slips"
            elif sp[i] is not None and sp[i] > 0.03:
                cat = "out"
            elif sp[i] is not None and sp[i] < -0.03:
                cat = "in"
            else:
                cat = "stationary"
            if segs and segs[-1][2] == cat and abs(segs[-1][1] - t0) < 1e-6:
                segs[-1][1] = t1
            else:
                segs.append([t0, t1, cat])
        # circulation before the first / after the last string movement belongs to the hole, not the trip
        while segs and segs[0][2] in ("circ", "stationary"):
            segs.pop(0)
        while segs and segs[-1][2] in ("circ", "stationary"):
            segs.pop()
        return segs
    TA_LABEL = {"out": "Pulling out", "in": "Running in", "slips": "In slips", "circ": "Circulating / reaming", "stationary": "Stationary (out of slips)", "npt": "NPT"}
    for tr in trip_rows:
        tr["activity"] = trip_activity(tr)
        ongoing = abs(tr["end"] - analysis.get("latest_t", tr["end"])) < 120 and ops and ops[-1] in ("TRIP_IN", "TRIP_OUT")
        clipped = tr["start"] <= A0 + 60
        tr["rated"] = not ongoing and not clipped
        over = slimit is not None and tr["peak_speed_mps"] is not None and tr["peak_speed_mps"] > slimit
        reasons = []
        if tr["npt_s"] > 0:
            reasons.append("NPT overlap")
        if over:
            reasons.append(f"speed peak {tr['peak_speed_mps']} m/s > {slimit} m/s")
        tr["failed"] = bool(reasons) if tr["rated"] else None
        tr["status"] = "In progress" if ongoing else "Cut by window start" if clipped else ("Failed: " + ", ".join(reasons) if reasons else "Successful")
    tw = [t for t in trip_rows if W0 <= t["start"] < W1]
    tl = [t for t in trip_rows if t["end"] > L0 and t["start"] < L1]
    done = [t for t in tw if t["rated"]]
    ta_tot: Dict[str, float] = {}
    for t in tw:
        for a, b, cat in t["activity"]:
            ta_tot[cat] = ta_tot.get(cat, 0.0) + (b - a)
    ttot = sum(ta_tot.values())
    slip_durs = [b - a for t in done for a, b, cat in t["activity"] if cat == "slips"]
    smed = statistics.median(slip_durs) if slip_durs else None
    tdel = {"Stationary out of slips": ta_tot.get("stationary", 0.0), "Circulating / reaming during trip": ta_tot.get("circ", 0.0),
            "Recorded NPT during trip": ta_tot.get("npt", 0.0),
            "In slips above median": sum(max(0.0, d - smed) for d in slip_durs) if smed else 0.0}
    tdsum = sum(tdel.values())
    best = max((t for t in done if t["rate_mph"]), key=lambda t: t["rate_mph"], default=None)
    longest = max(done, key=lambda t: t["actual_s"], default=None)
    rated_t = [t for t in tw if t["rated"]]
    trips_blk = {
        "count": len(tw), "rated": len(rated_t), "successful": sum(1 for t in rated_t if not t["failed"]), "failed": sum(1 for t in rated_t if t["failed"]),
        "efficiency_pct": W["trip_efficiency_pct"], "rate_target_mph": rate_t, "speed_limit_mps": slimit,
        "mean_s": _r(sum(t["actual_s"] for t in done) / len(done), 0) if done else None,
        "best": {"s": _r(best["actual_s"], 0), "rate_mph": best["rate_mph"], "distance_m": best["distance_m"]} if best else None,
        "longest": {"s": _r(longest["actual_s"], 0), "distance_m": longest["distance_m"]} if longest else None,
        "ilt_s": W["ilt_by_source"].get("trip"),
        "activity_dist": [{"key": k2, "label": TA_LABEL[k2], "s": _r(v, 0), "pct": _pct(v, ttot)} for k2, v in sorted(ta_tot.items(), key=lambda x: -x[1])],
        "delays": sorted(({"label": k2, "s": _r(v, 0), "pct": _pct(v, tdsum)} for k2, v in tdel.items() if v > 0.5), key=lambda x: -x["s"]),
        "timeline": [{"start": t["start"], "end": t["end"], "direction": t["direction"], "acts": [{"a": _r(a, 1), "b": _r(b, 1), "k": c} for a, b, c in t["activity"]]} for t in tl],
        "items": [{k2: t[k2] for k2 in ("start", "end", "direction", "distance_m", "bit_start", "bit_end", "duration_s", "actual_s", "benchmark_s", "excess_s",
                                         "npt_s", "peak_speed_mps", "stands", "rate_mph", "status", "failed")} for t in tw],
        "indicators": {
            "efficiency_pct": W["trip_efficiency_pct"],
            "moving_pct": _pct(ta_tot.get("out", 0.0) + ta_tot.get("in", 0.0), ttot),
            "speed_compliance_pct": _pct(sum(1 for t in tw if t["peak_speed_mps"] is not None and t["peak_speed_mps"] <= slimit), sum(1 for t in tw if t["peak_speed_mps"] is not None)) if slimit is not None else None,
            "slips_consistency_pct": _r(max(0.0, 100 * (1 - statistics.pstdev(slip_durs) / statistics.mean(slip_durs))), 1) if len(slip_durs) > 2 else None,
            "no_npt_pct": _pct(sum(1 for t in rated_t if t["npt_s"] == 0), len(rated_t)) if rated_t else None},
    }

    # ---- shift-summary style extras
    hyd = None
    if wellbore and wellbore.get("available"):
        cur = wellbore.get("current") or {}
        if cur.get("bit_hhp_pct") is not None:
            hyd = {"pct": cur["bit_hhp_pct"], "basis": "bit hydraulic power / pump hydraulic power (API RP 13D model) at the last pumping sample"}

    return {
        "window": {"start": W0, "stop": W1, "label": wlabel}, "timeline_window": {"start": L0, "stop": L1, "label": llabel},
        "kpi": W, "timeline": timeline,
        "npt": {"events": [{**x, "start": _r(x["start"], 0), "end": _r(x["end"], 0)} for x in sorted(npt_w, key=lambda x: -x["start"])],
                "top": top_npt, "major": {"reason": major["reason"], "text": major["text"], "s": _r(major["duration_s"], 0), "start": major["start"]} if major else None,
                "count": len(npt_w)},
        "losses": losses, "loss_total_s": _r(tot_loss, 0), "cumulative": cum,
        "progress": {"points": prog_pts, "planned_reason": plan_reason},
        "connections": connections, "trips": trips_blk,
        "indicators": {
            "mechanical": {"pct": None, "reason": "Needs formation rock strength (CCS) and an approved MSE method."},
            "hydraulic": {"pct": _r(hyd["pct"], 1) if hyd else None, "basis": hyd["basis"] if hyd else None,
                          "reason": None if hyd else "Needs mud check, string, nozzles and pumping data."},
            "oee": {"pct": None, "reason": "Needs approved availability × performance × quality definitions."},
            "utilization": {"pct": W["utilization_pct"], "basis": "(covered − NPT − stationary/unclassified) / covered"},
            "crew": {"pct": None, "reason": "Needs approved crew task benchmarks."},
        },
        "ilt_reason": None if (target_c_s or rate_t or cfg.get("trip_rate_target_in_mph") or cfg.get("trip_rate_target_out_mph")) else "ILT needs an approved connection target and/or trip rate target (Configure › Targets & limits).",
        "definitions": {
            "time_base": "Each second is assigned once: recorded NPT > ILT (excess above benchmark) > sensor activity; gaps without data are 'No data'.",
            "covered": "Covered time = window − no data. Percentages of time use covered time.",
            "rig_efficiency": "(covered − NPT − ILT) / covered",
            "connection_efficiency": "Σ min(duration, target) / Σ duration (NPT excluded)",
            "trip_efficiency": "Σ min(actual, distance / target trip rate) / Σ actual (completed legs, NPT excluded)",
            "utilization": "(covered − NPT − stationary − unclassified) / covered",
            "equipment_availability": "1 − NPT with an 'Equipment repair' reason / covered",
            "connection_failed": "Above target time or overlapping recorded NPT",
            "trip_failed": "Overlapping recorded NPT or string-speed peak above the configured limit (completed legs only)",
            "ilt": "Excess above approved benchmarks: connection target; trip distance / target trip rate",
            "npt": "Only crew-recorded NPT events (category NPT) with their reasons; never inferred from sensors",
            "meters": "Sum of positive hole-depth increments within ROP plausibility (resets excluded)",
        },
    }
