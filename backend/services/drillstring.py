"""Drillstring & operations analytics: connections, trips, string speed, torque & drag, BHA.

Measured values come from telemetry. Estimated values come from published models with the
inputs the engineer entered (string components, surveys, mud checks, friction factors):

* Torque & drag: soft-string model (Johancsik et al., 1984), buoyed weights, friction factors
  from the rig configuration (cased / open hole). Not calculated without friction factors.
* Pick-up / slack-off / rotating-off-bottom weights are measured at connections from hook load
  while the string moves up / down / rotates off bottom.

Nothing is assumed: missing inputs are reported per panel. No probabilities or condition scores.
"""
from __future__ import annotations

import bisect
import math
import statistics
from typing import Any, Dict, List, Optional, Tuple

G = 9.80665
STEEL_KGM3 = 7850.0
TORQUE_TO_KNM = {"kNm": 1.0, "daNm": 0.01, "Nm": 0.001, "ft-lbf": 0.0013558179}
DRILLING = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
TRIPS = ("TRIP_IN", "TRIP_OUT")
KIND_LABEL = {"bit": "Bit", "bha": "BHA tools", "dc": "Drill collars", "hwdp": "HWDP", "dp": "Drill pipe"}


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(v, d=2):
    return None if v is None else round(v, d)


def _med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def _latest(records, kind, t):
    best = None
    for r in records:
        if r.get("kind") == kind and r.get("event_time") is not None and r["event_time"] <= t:
            if best is None or r["event_time"] > best["event_time"]:
                best = r
    return best


# ------------------------------------------------------------------ string components

def steel_kgpm(od_in, id_in) -> Optional[float]:
    od, idd = _num(od_in), _num(id_in)
    if od is None or idd is None or idd >= od:
        return None
    return STEEL_KGM3 * math.pi / 4 * ((od * 0.0254) ** 2 - (idd * 0.0254) ** 2)


def string_components(eq: Dict[str, Any], bit_md: Optional[float]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Components from the bit upward with top/bottom depths at the given bit depth.

    Uses the bit/BHA record's ``components`` list when entered; otherwise the flat fields
    (BHA/collar OD/ID + length, drill pipe OD/ID). Drill pipe fills the remainder to surface."""
    notes: List[str] = []
    items: List[Dict[str, Any]] = []
    comps = eq.get("components") if isinstance(eq.get("components"), list) else None
    if comps:
        for c in comps:
            items.append({"name": c.get("name") or KIND_LABEL.get(c.get("kind"), "Component"), "kind": c.get("kind") or "bha",
                          "od_in": _num(c.get("od_in")), "id_in": _num(c.get("id_in")), "length_m": _num(c.get("length_m")),
                          "weight_kgpm": _num(c.get("weight_kgpm")), "blade_od_in": _num(c.get("blade_od_in"))})
    else:
        if _num(eq.get("bit_size_in")):
            items.append({"name": "Bit", "kind": "bit", "od_in": _num(eq.get("bit_size_in")), "id_in": None, "length_m": None, "weight_kgpm": None})
        if _num(eq.get("bha_length_m")):
            items.append({"name": "BHA / collars", "kind": "dc", "od_in": _num(eq.get("dc_od_in")), "id_in": _num(eq.get("dc_id_in")),
                          "length_m": _num(eq.get("bha_length_m")), "weight_kgpm": None})
        notes.append("Component list not entered; using BHA length and collar OD/ID from the bit/BHA record.")
    for c in items:
        if c["weight_kgpm"] is None:
            w = steel_kgpm(c["od_in"], c["id_in"])
            c["weight_kgpm"] = _r(w, 1) if w else None
            c["weight_basis"] = "steel, plain-end (calc.)" if w else None
        else:
            c["weight_basis"] = "entered"
    below = sum(c["length_m"] or 0 for c in items)
    dp_od, dp_id = _num(eq.get("dp_od_in")), _num(eq.get("dp_id_in"))
    if bit_md is not None and dp_od:
        dp_len = max(0.0, bit_md - below)
        w = steel_kgpm(dp_od, dp_id)
        items.append({"name": f"Drill pipe {dp_od:g}\"", "kind": "dp", "od_in": dp_od, "id_in": dp_id, "length_m": _r(dp_len, 1),
                      "weight_kgpm": _r(w, 1) if w else None, "weight_basis": "steel, plain-end (calc.)" if w else None})
    elif not dp_od:
        notes.append("Drill pipe OD/ID not entered.")
    # depths
    if bit_md is not None:
        bottom = bit_md
        for c in items:
            ln = c["length_m"] or 0.0
            c["bottom_md"] = _r(bottom, 1)
            c["top_md"] = _r(max(0.0, bottom - ln), 1)
            bottom = max(0.0, bottom - ln)
    if any(c["length_m"] is None for c in items):
        notes.append("Length missing for: " + ", ".join(c["name"] for c in items if c["length_m"] is None) + ".")
    return items, notes


# ------------------------------------------------------------------ trajectory

def _stations(surveys: List[Dict[str, Any]]):
    pts = sorted((s["md"], s["inc"], s.get("azi") or 0.0) for s in surveys
                 if _num(s.get("md")) is not None and _num(s.get("inc")) is not None)
    if not pts:
        return [(0.0, 0.0, 0.0), (1e6, 0.0, 0.0)]
    if pts[0][0] > 0:
        pts.insert(0, (0.0, 0.0, pts[0][2]))
    pts.append((1e6, pts[-1][1], pts[-1][2]))
    return pts


def _interp(st, md):
    for k in range(len(st) - 1):
        a, b = st[k], st[k + 1]
        if a[0] <= md <= b[0]:
            f = 0 if b[0] == a[0] else (md - a[0]) / (b[0] - a[0])
            da = (b[2] - a[2] + 180) % 360 - 180
            return math.radians(a[1] + (b[1] - a[1]) * f), math.radians(a[2] + da * f)
    return math.radians(st[-1][1]), math.radians(st[-1][2])


# ------------------------------------------------------------------ soft-string model

def soft_string(components, stations, bit_md, mw_sg, ff_cased, ff_open, shoe_md, mode, wob_t=0.0, step=30.0):
    """Johancsik soft-string. mode: 'hoist' | 'lower' | 'rotate'. Returns surface tension (t),
    off-bottom/string torque (kNm) and per-component drag (t) / torque (kNm)."""
    bf = 1.0 - mw_sg * 1000.0 / STEEL_KGM3
    T = -wob_t * 1000.0 * G
    M = 0.0
    md = bit_md
    by: Dict[str, Dict[str, float]] = {}
    profile = []
    # component lookup from bottom
    bounds = [(c["top_md"], c["bottom_md"], c) for c in components if c.get("top_md") is not None]
    edges = sorted({c[0] for c in bounds} | {c[1] for c in bounds})
    while md > 1e-6:
        top = max(0.0, md - step)
        # never let one element straddle two components
        inner = [e for e in edges if top + 1e-6 < e < md - 1e-6]
        if inner:
            top = max(inner)
        mid = (md + top) / 2
        comp = next((c for a, b, c in bounds if a - 1e-6 <= mid <= b + 1e-6), None)
        ds = md - top
        if comp is None or comp.get("weight_kgpm") is None:
            md = top
            continue
        w = comp["weight_kgpm"] * G * bf * ds
        ib, ab = _interp(stations, md)
        it, at = _interp(stations, top)
        im = (ib + it) / 2
        dinc, dazi = ib - it, (ab - at + math.pi) % (2 * math.pi) - math.pi
        n = math.sqrt((T * dazi * math.sin(im)) ** 2 + (T * dinc + w * math.sin(im)) ** 2)
        mu = ff_cased if (shoe_md is not None and mid <= shoe_md) else ff_open
        fr = mu * n
        T += w * math.cos(im) + (fr if mode == "hoist" else -fr if mode == "lower" else 0.0)
        r = (comp.get("od_in") or 5.0) * 0.0254 / 2
        dm = fr * r if mode == "rotate" else 0.0
        M += dm
        key = comp["kind"]
        slot = by.setdefault(key, {"drag_t": 0.0, "torque_knm": 0.0, "name": KIND_LABEL.get(key, key)})
        slot["drag_t"] += fr / G / 1000.0
        slot["torque_knm"] += dm / 1000.0
        profile.append((top, T / G / 1000.0, M / 1000.0))
        md = top
    return {"tension_t": T / G / 1000.0, "torque_knm": M / 1000.0, "by": by, "profile": profile, "bf": bf}


class TDModel:
    """Caches soft-string runs for one set of inputs."""

    def __init__(self, components_fn, stations, mw_sg, ff_cased, ff_open, shoe_md):
        self.components_fn, self.st, self.mw = components_fn, stations, mw_sg
        self.ffc, self.ffo, self.shoe = ff_cased, ff_open, shoe_md
        self.cache: Dict[Tuple, Dict[str, Any]] = {}

    def run(self, bit_md, mode, wob_t=0.0):
        key = (round(bit_md / 10.0), mode, round(wob_t or 0.0))
        hit = self.cache.get(key)
        if hit is None:
            md = key[0] * 10.0
            comps = self.components_fn(md)
            hit = soft_string(comps, self.st, md, self.mw, self.ffc, self.ffo, self.shoe, mode, wob_t=key[2])
            self.cache[key] = hit
        return hit


# ------------------------------------------------------------------ per-sample kinematics

def kinematics(rows, cfg):
    """Signed string speed (m/s, + = upward / pulling out), block speed (+ = up), slips flags."""
    gap = cfg.get("gap_s") or 30.0
    n = len(rows)
    sp = [None] * n
    bs = [None] * n
    for i in range(n):
        a, b = max(0, i - 1), min(n - 1, i + 1)
        if a == b:
            continue
        dt = rows[b]["t"] - rows[a]["t"]
        if dt <= 0 or dt > 2 * gap:
            continue
        b0, b1 = rows[a].get("bit_depth"), rows[b].get("bit_depth")
        if b0 is not None and b1 is not None and abs(b1 - b0) < 60:  # skip depth resets
            sp[i] = -(b1 - b0) / dt
        k0, k1 = rows[a].get("block"), rows[b].get("block")
        if k0 is not None and k1 is not None:
            bs[i] = (k1 - k0) / dt
    codes = cfg.get("slips_in_codes")
    hl = cfg.get("slips_hookload_t")
    if codes:
        slips = [None if r.get("slips") is None else r["slips"] in codes for r in rows]
    elif hl is not None:
        slips = [None if r.get("hookload") is None else r["hookload"] < hl for r in rows]
    else:
        slips = [None] * n
    return sp, bs, slips


# ------------------------------------------------------------------ helpers for panels

def _bins(t0, t1, n):
    w = max(1.0, (t1 - t0) / n)
    return w


def _hist(values, nb=16, lo=None, hi=None):
    vals = [v for v in values if v is not None]
    if not vals:
        return []
    lo = min(vals) if lo is None else lo
    hi = max(vals) if hi is None else hi
    if hi <= lo:
        hi = lo + 1
    w = (hi - lo) / nb
    out = [{"x": _r(lo + (k + 0.5) * w, 2), "from": _r(lo + k * w, 2), "to": _r(lo + (k + 1) * w, 2), "count": 0} for k in range(nb)]
    for v in vals:
        k = min(nb - 1, max(0, int((v - lo) / w)))
        out[k]["count"] += 1
    return out


def _check(ok, text, level=None):
    return {"ok": ok, "text": text, "level": level or ("ok" if ok else "warn")}


# ------------------------------------------------------------------ main

def build(rows: List[Dict[str, Any]], ops: List[str], records: List[Dict[str, Any]], programme: Optional[Dict[str, Any]],
          cfg: Dict[str, Any], analysis: Dict[str, Any]) -> Dict[str, Any]:
    if not rows:
        return {"available": False, "reason": "No samples in the selected period."}
    n = len(rows)
    last = rows[-1]
    t_end = last["t"]
    speed, bspeed, slips = kinematics(rows, cfg)
    tq_f = TORQUE_TO_KNM.get(cfg.get("torque_unit"))
    tq = (lambda v: None if v is None else v * tq_f) if tq_f else (lambda v: None)
    rpm_on = cfg.get("rpm_on") or 10
    off_ent = cfg.get("on_bottom_exit_m") or 1.5

    def off_bottom(r):
        if r.get("depth") is None or r.get("bit_depth") is None:
            return None
        return r["depth"] - r["bit_depth"] > off_ent

    # ---------------- inputs for the model
    from services.wellbore import active_bit_record
    eq_rec = active_bit_record(records, t_end)
    eq = (eq_rec or {}).get("payload") or {}
    mud_rec = _latest(records, "mud_check", t_end)
    mud = (mud_rec or {}).get("payload") or {}
    mw = _num(mud.get("mud_weight_sg")) or (_num(mud.get("mud_weight_ppg")) / 8.33 if _num(mud.get("mud_weight_ppg")) else None)
    sv = [{"md": r.get("md"), "inc": r["payload"].get("inc"), "azi": r["payload"].get("azi")} for r in records if r.get("kind") == "survey" and r.get("md") is not None]
    traj = "accepted surveys"
    if not sv:
        sv = [p for p in (programme or {}).get("deviation_plan") or [] if _num(p.get("md")) is not None]
        traj = "planned trajectory (no accepted surveys)" if sv else "vertical assumed (no surveys)"
    stations = _stations(sv)
    shoe = None
    for s in (programme or {}).get("sections") or []:
        sh = _num(s.get("casing_shoe_md"))
        if sh is not None and last.get("depth") is not None and sh < last["depth"] - 5:
            shoe = sh if shoe is None else max(shoe, sh)
    ffo, ffc = _num(cfg.get("ff_open")), _num(cfg.get("ff_cased"))
    bw = _num(cfg.get("block_weight_t"))
    bit_now = last.get("bit_depth")
    comps, comp_notes = string_components(eq, bit_now)
    missing = []
    if not eq_rec:
        missing.append("bit/BHA record")
    if mw is None:
        missing.append("mud weight (mud check)")
    if ffo is None:
        missing.append("open-hole friction factor (Configure › Targets & limits)")
    if not any(c["kind"] == "dp" for c in comps):
        missing.append("drill pipe OD/ID")
    if not tq_f:
        missing.append("torque unit")
    model = None
    if mw is not None and ffo is not None and comps and any(c["kind"] == "dp" for c in comps):
        model = TDModel(lambda md: string_components(eq, md)[0], stations, mw, ffc if ffc is not None else ffo, ffo, shoe)
    model_info = {"available": model is not None, "missing": missing, "trajectory": traj, "ff_open": ffo,
                  "ff_cased": ffc if ffc is not None else ffo, "casing_shoe_md": shoe, "mud_weight_sg": _r(mw, 2),
                  "block_weight_t": bw, "method": "Soft-string torque & drag (Johancsik), buoyed plain-end weights",
                  "notes": comp_notes + ([] if ffc is not None or ffo is None else ["Cased-hole friction factor not set; open-hole value used."])}

    # ---------------- connections (measured PU / SO / ROB, phases, steps)
    conns = (analysis.get("connections") or {}).get("items") or []
    times = [r["t"] for r in rows]

    def irange(a, b):
        return bisect.bisect_left(times, a), bisect.bisect_right(times, b) - 1

    flow_on = cfg.get("flow_on") or 50
    conn_out = []
    for c in conns:
        i0, i1 = irange(c["start"], c["end"])
        pu = [rows[i]["hookload"] for i in range(i0, i1 + 1) if speed[i] is not None and speed[i] > 0.03 and not slips[i] and (rows[i].get("rpm") or 0) < rpm_on and rows[i].get("hookload") is not None]
        so = [rows[i]["hookload"] for i in range(i0, i1 + 1) if speed[i] is not None and speed[i] < -0.03 and not slips[i] and (rows[i].get("rpm") or 0) < rpm_on and rows[i].get("hookload") is not None]
        rob_i = [i for i in range(i0, i1 + 1) if (rows[i].get("rpm") or 0) >= rpm_on and off_bottom(rows[i]) and speed[i] is not None and abs(speed[i]) < 0.02 and not slips[i]]
        rob = _med([rows[i].get("hookload") for i in rob_i])
        rob_tq = _med([tq(rows[i].get("torque")) for i in rob_i]) if tq_f else None
        pu_m, so_m = _med(pu), _med(so)
        drag, method = None, None
        if pu_m is not None and rob is not None:
            drag, method = pu_m - rob, "PU − ROB"
        elif pu_m is not None and so_m is not None:
            drag, method = (pu_m - so_m) / 2, "(PU − SO) / 2"
        ph = c.get("phases")
        breakdown = None
        if ph:
            s_out = c["end"] - ph["slips_to_bottom_s"]
            pumps = next((rows[i]["t"] for i in range(*irange(s_out, c["end"])) if (rows[i].get("flow_in") or 0) > flow_on), None)
            breakdown = [{"key": "bottom_to_slips", "label": "Off bottom → slips in", "s": _r(ph["bottom_to_slips_s"], 0)},
                         {"key": "in_slips", "label": "In slips (slips-to-slips)", "s": _r(ph["in_slips_s"], 0)}]
            if pumps is not None:
                breakdown += [{"key": "slips_to_pumps", "label": "Slips out → pumps on", "s": _r(pumps - s_out, 0)},
                              {"key": "pumps_to_bottom", "label": "Pumps on → on bottom", "s": _r(c["end"] - pumps, 0)}]
            else:
                breakdown += [{"key": "slips_to_bottom", "label": "Slips out → on bottom", "s": _r(ph["slips_to_bottom_s"], 0)}]
        conn_out.append({"start": c["start"], "end": c["end"], "duration_s": c["duration_s"], "depth": _r(c.get("depth"), 1),
                         "status": c.get("status"), "pu_t": _r(pu_m, 1), "so_t": _r(so_m, 1), "rob_t": _r(rob, 1),
                         "rob_torque_knm": _r(rob_tq, 1), "drag_t": _r(drag, 1), "drag_method": method, "breakdown": breakdown})
    durs = [c["duration_s"] for c in conn_out]
    target = cfg.get("connection_target_min")
    stats = {"count": len(durs), "mean_s": _r(sum(durs) / len(durs), 0) if durs else None, "min_s": _r(min(durs), 0) if durs else None,
             "max_s": _r(max(durs), 0) if durs else None, "last_s": _r(durs[-1], 0) if durs else None, "target_s": target * 60 if target else None,
             "within": sum(1 for d in durs if d <= target * 60) if target else None,
             "above": sum(1 for d in durs if d > target * 60) if target else None}
    phase_source = (analysis.get("connections") or {}).get("phase_source")

    # current connection state (in progress after the last drilling sample)
    steps = None
    i_d = max((i for i in range(n) if ops[i] in DRILLING), default=None)
    if i_d is not None and i_d < n - 1:
        after = range(i_d + 1, n)
        offs = [rows[i]["depth"] - rows[i]["bit_depth"] for i in after if rows[i].get("depth") is not None and rows[i].get("bit_depth") is not None]
        if offs and max(offs) <= cfg["connection_max_offbottom_m"] and t_end - rows[i_d]["t"] <= cfg["connection_max_s"]:
            fl = [slips[i] for i in after]
            s_in = next((k for k, f in enumerate(fl) if f), None)
            s_out = next((k for k in range(s_in + 1, len(fl)) if fl[k] is False), None) if s_in is not None else None
            p_on = next((k for k in range(s_out, len(fl)) if (rows[i_d + 1 + k].get("flow_in") or 0) > flow_on), None) if s_out is not None else None
            done = [True, s_in is not None, s_out is not None, p_on is not None, False]
            steps = {"in_progress": True, "start": rows[i_d]["t"], "elapsed_s": _r(t_end - rows[i_d]["t"], 0), "done": done,
                     "slips_known": phase_source is not None}
    if steps is None and conn_out:
        c = conn_out[-1]
        steps = {"in_progress": False, "start": c["start"], "elapsed_s": c["duration_s"], "done": [True] * 5,
                 "slips_known": phase_source is not None, "last": True}
    connections = {"items": conn_out[-60:], "stats": stats, "phase_source": phase_source, "steps": steps,
                   "latest_breakdown": next((c["breakdown"] for c in reversed(conn_out) if c["breakdown"]), None)}

    # ---------------- string speed
    t0, t1 = analysis["start"], analysis["stop"]
    nb = 200
    w = _bins(t0, t1, nb)
    sbins = [{"t": t0 + (k + 0.5) * w, "sum": 0.0, "n": 0, "up": None, "down": None, "msum": 0.0, "mn": 0} for k in range(nb)]
    moving_up, moving_dn = [], []
    for i, r in enumerate(rows):
        v = speed[i]
        if v is None:
            continue
        k = min(nb - 1, max(0, int((r["t"] - t0) / w)))
        b = sbins[k]
        b["sum"] += v
        b["n"] += 1
        if abs(v) > 0.03:
            b["msum"] += v
            b["mn"] += 1
        if v > 0.03:
            b["up"] = v if b["up"] is None else max(b["up"], v)
            moving_up.append((r.get("bit_depth"), v, r["t"]))
        elif v < -0.03:
            b["down"] = v if b["down"] is None else min(b["down"], v)
            moving_dn.append((r.get("bit_depth"), v, r["t"]))
    speed_series = [{"t": b["t"], "speed": _r(b["sum"] / b["n"], 3) if b["n"] else None, "up": _r(b["up"], 3), "down": _r(b["down"], 3),
                     "moving": _r(b["msum"] / b["mn"], 3) if b["mn"] else (0.0 if b["n"] else None)} for b in sbins]
    allv = [v for _, v, _ in moving_up] + [v for _, v, _ in moving_dn]
    vmax = max([abs(v) for v in allv], default=1.0)
    lim = math.ceil(max(0.2, vmax) * 10) / 10
    hist = _hist(allv, nb=20, lo=-lim, hi=lim)
    for h in hist:
        h["up"] = h["count"] if h["x"] > 0 else 0
        h["down"] = h["count"] if h["x"] < 0 else 0
    # vs depth
    dmax = max([r.get("bit_depth") or 0 for r in rows] + [1])
    step = max(25.0, math.ceil(dmax / 20 / 25) * 25)
    vd: Dict[int, Dict[str, List[float]]] = {}
    for d, v, _ in moving_up + moving_dn:
        if d is None:
            continue
        slot = vd.setdefault(int(d // step), {"up": [], "down": []})
        slot["up" if v > 0 else "down"].append(v)
    vs_depth = [{"md": _r((k + 0.5) * step, 0), "up": _r(_med(s["up"]), 3), "down": _r(_med(s["down"]), 3)} for k, s in sorted(vd.items())]
    # legs (continuous movement in one direction)
    legs = []
    i = 0
    while i < n:
        v = speed[i]
        if v is None or abs(v) <= 0.05:
            i += 1
            continue
        sgn = 1 if v > 0 else -1
        j = i
        while j + 1 < n and speed[j + 1] is not None and speed[j + 1] * sgn > 0.03 and rows[j + 1]["t"] - rows[j]["t"] <= 3 * (cfg.get("gap_s") or 30):
            j += 1
        b0, b1 = rows[i].get("bit_depth"), rows[j].get("bit_depth")
        dist = abs(b1 - b0) if b0 is not None and b1 is not None else 0
        if dist >= 3:
            seg = [speed[k] for k in range(i, j + 1) if speed[k] is not None]
            mid_op = ops[(i + j) // 2]
            legs.append({"t": rows[i]["t"], "end": rows[j]["t"], "md": _r(b1, 1), "dir": "up" if sgn > 0 else "down",
                         "op": mid_op, "mean_mps": _r(sum(seg) / len(seg), 3), "peak_mps": _r(max(seg) if sgn > 0 else min(seg), 3), "distance_m": _r(dist, 1)})
        i = j + 1
    slimit, starget = _num(cfg.get("trip_speed_limit_mps")), _num(cfg.get("trip_speed_target_mps"))
    up_last = next((l for l in reversed(legs) if l["dir"] == "up"), None)
    dn_last = next((l for l in reversed(legs) if l["dir"] == "down"), None)
    over = [l for l in legs if slimit is not None and abs(l["peak_mps"]) > slimit]
    string_speed = {"series": speed_series, "hist": hist, "vs_depth": vs_depth, "legs": legs[-40:],
                    "current_mps": _r(speed[-1], 3) if speed[-1] is not None else _r(next((s for s in reversed(speed) if s is not None), None), 3),
                    "up_mps": up_last and up_last["mean_mps"], "down_mps": dn_last and dn_last["mean_mps"],
                    "max_up_mps": _r(max([v for _, v, _ in moving_up], default=None), 3) if moving_up else None,
                    "max_down_mps": _r(min([v for _, v, _ in moving_dn], default=None), 3) if moving_dn else None,
                    "max_abs_mps": _r(max([abs(v) for v in allv], default=None), 3) if allv else None,
                    "limit_mps": slimit, "target_mps": starget, "over_limit": len(over) if slimit is not None else None,
                    "basis": "d(bit depth)/dt, + = upward (pulling out), − = downward"}

    # ---------------- trips
    trips = (analysis.get("trips") or {}).get("items") or []
    cur_trip = trips[-1] if trips else None
    nb2 = 12
    w2 = _bins(t0, t1, nb2)
    strokes = [{"t": t0 + (k + 0.5) * w2, "up": 0, "down": 0} for k in range(nb2)]
    # block legs >= 10 m
    i = 0
    blk = [(r["t"], r.get("block")) for r in rows]
    while i < n:
        if blk[i][1] is None or bspeed[i] is None or abs(bspeed[i]) < 0.02:
            i += 1
            continue
        sgn = 1 if bspeed[i] > 0 else -1
        j = i
        while j + 1 < n and bspeed[j + 1] is not None and bspeed[j + 1] * sgn > 0.005 and blk[j + 1][1] is not None:
            j += 1
        if blk[j][1] is not None and abs(blk[j][1] - blk[i][1]) >= 10:
            k = min(nb2 - 1, max(0, int((rows[i]["t"] - t0) / w2)))
            strokes[k]["up" if sgn > 0 else "down"] += 1
        i = j + 1
    trip_hl = [rows[i]["hookload"] for i in range(n) if ops[i] in TRIPS and not slips[i] and rows[i].get("hookload") is not None]
    trip_events = []
    for tr in trips:
        trip_events.append({"t": tr["start"], "md": tr.get("bit_start"), "event": f"{'Trip out' if tr['direction'] == 'TRIP_OUT' else 'Trip in'} started", "remarks": ""})
        trip_events.append({"t": tr["end"], "md": tr.get("bit_end"), "event": f"{'Trip out' if tr['direction'] == 'TRIP_OUT' else 'Trip in'} ended",
                            "remarks": f"{tr.get('stands') or '--'} stands, {tr.get('trip_speed_mph') or '--'} m/hr"})
    # stops inside trips (stationary, not in slips, >= 5 min)
    i = 0
    while i < n:
        if ops[i] in TRIPS or (ops[i] == "STATIONARY" and i > 0 and ops[i - 1] in TRIPS):
            if speed[i] is not None and abs(speed[i]) < 0.01 and not slips[i]:
                j = i
                while j + 1 < n and speed[j + 1] is not None and abs(speed[j + 1]) < 0.01 and not slips[j + 1]:
                    j += 1
                if rows[j]["t"] - rows[i]["t"] >= 300:
                    trip_events.append({"t": rows[i]["t"], "md": _r(rows[i].get("bit_depth"), 1), "event": "Stop", "remarks": f"{round((rows[j]['t'] - rows[i]['t']) / 60)} min, not in slips"})
                    trip_events.append({"t": rows[j]["t"], "md": _r(rows[j].get("bit_depth"), 1), "event": "Resume tripping", "remarks": ""})
                i = j + 1
                continue
        i += 1
    for l in over:
        if l["op"] in TRIPS:
            trip_events.append({"t": l["t"], "md": l["md"], "event": "Speed above limit", "remarks": f"peak {abs(l['peak_mps']):.2f} m/s > {slimit} m/s"})
    trip_events.sort(key=lambda e: e["t"], reverse=True)
    trip_summary = None
    if cur_trip:
        ongoing = ops[-1] in TRIPS and abs(cur_trip["end"] - t_end) < 120
        trip_summary = {**cur_trip, "ongoing": ongoing, "elapsed_s": _r((t_end if ongoing else cur_trip["end"]) - cur_trip["start"], 0),
                        "current_bit": _r(bit_now, 1), "avg_speed_mps": _r(cur_trip["trip_speed_mph"] / 3600, 3) if cur_trip.get("trip_speed_mph") else None}
    trip = {"summary": trip_summary, "count": len(trips), "strokes": strokes, "hookload_hist": _hist(trip_hl, nb=14),
            "events": trip_events[:30], "block_speed_mps": _r(bspeed[-1], 3) if bspeed[-1] is not None else None}

    # ---------------- torque & drag
    td: Dict[str, Any] = {"model": model_info}
    td["surface_torque_knm"] = _r(tq(last.get("torque")), 1) if tq_f else None
    td["torque_unit_ok"] = bool(tq_f)
    bit_tq = None
    est_series = []
    if model and tq_f:
        stride = max(1, n // 400)
        for i in range(0, n, stride):
            r = rows[i]
            if ops[i] == "DRILLING_ROTARY" and r.get("bit_depth") and r.get("torque") is not None and (r.get("rpm") or 0) >= rpm_on:
                m = model.run(r["bit_depth"], "rotate", r.get("wob") or 0)
                dhv = tq(r["torque"]) - m["torque_knm"]
                if dhv >= 0 and (r.get("wob") or 0) >= (cfg.get("wob_on") or 1.0):
                    est_series.append({"t": r["t"], "dh": _r(dhv, 2), "loss": _r(m["torque_knm"], 2)})
        wob_on = cfg.get("wob_on") or 1.0
        good = [i for i in range(n) if ops[i] == "DRILLING_ROTARY" and (rows[i].get("rpm") or 0) >= rpm_on and (rows[i].get("wob") or 0) >= wob_on
                and rows[i].get("torque") is not None and rows[i].get("bit_depth")][-20:]
        if good:
            r = rows[good[-1]]
            surf = _med([tq(rows[i]["torque"]) for i in good])
            m = model.run(r["bit_depth"], "rotate", _med([rows[i]["wob"] for i in good]) or 0)
            dh = surf - m["torque_knm"]
            bit_tq = {"t": r["t"], "surface_knm": _r(surf, 1), "string_loss_knm": _r(m["torque_knm"], 1),
                      "downhole_knm": _r(dh, 1) if dh >= 0 else None,
                      "note": None if dh >= 0 else "Model string torque exceeds measured surface torque; check friction factors and torque calibration.",
                      "basis": "median of the last 20 rotary on-bottom samples minus modelled string torque"}
    td["downhole_est"] = bit_tq
    td["downhole_series"] = est_series
    # measured drag at connections
    cd = [c for c in conn_out if c["drag_t"] is not None]
    td["drag_series"] = [{"t": c["start"], "md": c["depth"], "drag_t": c["drag_t"], "pu_t": c["pu_t"], "so_t": c["so_t"], "rob_t": c["rob_t"],
                          "rob_torque_knm": c["rob_torque_knm"], "method": c["drag_method"]} for c in cd]
    td["drag_t"] = cd[-1]["drag_t"] if cd else None
    td["drag_method"] = cd[-1]["drag_method"] if cd else None
    rob_list = [c for c in conn_out if c["rob_torque_knm"] is not None]
    td["rob_torque_knm"] = rob_list[-1]["rob_torque_knm"] if rob_list else None
    td["torque_per_1000m"] = _r(rob_list[-1]["rob_torque_knm"] / rob_list[-1]["depth"] * 1000, 2) if rob_list and rob_list[-1]["depth"] else None
    td["torque_limit_knm"] = _num(cfg.get("torque_limit_knm"))
    td["drag_limit_t"] = _num(cfg.get("drag_max_t"))
    # model at current depth + vs depth
    if model and bit_now:
        hoist, lower, rot = model.run(bit_now, "hoist"), model.run(bit_now, "lower"), model.run(bit_now, "rotate")
        by = {}
        for k, v in rot["by"].items():
            by[k] = {"name": v["name"], "torque_knm": _r(v["torque_knm"], 2), "drag_t": _r(hoist["by"].get(k, {}).get("drag_t"), 2)}
        tot_tq = sum(v["torque_knm"] or 0 for v in by.values())
        tot_dr = sum(v["drag_t"] or 0 for v in by.values())
        tot_tq = tot_tq if tot_tq >= 0.1 else None   # near-vertical string: shares are not meaningful
        tot_dr = tot_dr if tot_dr >= 0.1 else None
        order = ["bit", "bha", "dc", "hwdp", "dp"]
        td["by_component"] = [{"kind": k, **by[k], "torque_pct": _r(100 * (by[k]["torque_knm"] or 0) / tot_tq, 0) if tot_tq else None,
                               "drag_pct": _r(100 * (by[k]["drag_t"] or 0) / tot_dr, 0) if tot_dr else None} for k in order if k in by]
        td["model_now"] = {"pu_t": _r(hoist["tension_t"] + (bw or 0), 1) if bw is not None else None, "so_t": _r(lower["tension_t"] + bw, 1) if bw is not None else None,
                           "rot_t": _r(rot["tension_t"] + bw, 1) if bw is not None else None, "drag_t": _r(hoist["tension_t"] - rot["tension_t"], 1),
                           "rob_torque_knm": _r(rot["torque_knm"], 1), "string_tension_rot_t": _r(rot["tension_t"], 1), "buoyancy_factor": _r(rot["bf"], 3)}
        if bw is not None:   # model rotating-off-bottom hook load at each connection depth (for model evaluation)
            for d in td["drag_series"]:
                if d.get("md"):
                    d["model_rob_t"] = _r(model.run(d["md"], "rotate")["tension_t"] + bw, 1)
        prof = []
        top = max(rows, key=lambda r: r.get("bit_depth") or 0).get("bit_depth") or bit_now
        dstep = max(50.0, math.ceil(top / 25 / 50) * 50)
        md = dstep
        while md <= top + 1e-6:
            h, rt = model.run(md, "hoist"), model.run(md, "rotate")
            prof.append({"md": _r(md, 0), "drag_t": _r(h["tension_t"] - rt["tension_t"], 2), "torque_knm": _r(rt["torque_knm"], 2)})
            md += dstep
        td["vs_depth_model"] = prof
    else:
        td["by_component"] = None
        td["model_now"] = None
        td["vs_depth_model"] = []
    # torque vs WOB (drilling rotary, measured)
    pts = [(r.get("wob"), tq(r.get("torque"))) for i, r in enumerate(rows) if ops[i] == "DRILLING_ROTARY" and r.get("wob") is not None and r.get("torque") is not None] if tq_f else []
    stride = max(1, len(pts) // 300)
    pts = pts[::stride]
    fit = None
    if len(pts) >= 10:
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        if sxx > 1e-9:
            slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
            ss_tot = sum((p[1] - my) ** 2 for p in pts)
            ss_res = sum((p[1] - (my + slope * (p[0] - mx))) ** 2 for p in pts)
            fit = {"slope": _r(slope, 3), "intercept": _r(my - slope * mx, 2), "r2": _r(1 - ss_res / ss_tot, 2) if ss_tot > 0 else None}
    td["torque_vs_wob"] = {"points": [{"wob": _r(a, 2), "torque": _r(b, 2)} for a, b in pts], "fit": fit}
    # events
    ev = []
    lim_t = td["torque_limit_knm"]
    chg = _num(cfg.get("torque_change_max_pct"))
    if tq_f:
        rot_vals = [(r["t"], tq(r.get("torque")), r.get("bit_depth")) for i, r in enumerate(rows) if ops[i] == "DRILLING_ROTARY" and r.get("torque") is not None]
        if len(rot_vals) > 20 and chg is not None:
            base = statistics.median(v for _, v, _ in rot_vals)
            thr = base * (1 + chg / 100)
            i = 0
            while i < len(rot_vals):
                if rot_vals[i][1] > thr:
                    j = i
                    while j + 1 < len(rot_vals) and rot_vals[j + 1][1] > thr:
                        j += 1
                    peak = max(v for _, v, _ in rot_vals[i:j + 1])
                    ev.append({"t": rot_vals[i][0], "md": _r(rot_vals[i][2], 1), "event": "Torque spike", "remarks": f"{peak:.1f} kNm (> {thr:.1f} = median +{chg:g}%)"})
                    i = j + 1
                else:
                    i += 1
        if lim_t is not None:
            for t, v, d in [(r["t"], tq(r.get("torque")), r.get("bit_depth")) for r in rows]:
                if v is not None and v > lim_t:
                    ev.append({"t": t, "md": _r(d, 1), "event": "Torque above limit", "remarks": f"{v:.1f} > {lim_t:g} kNm"})
                    break
    dl = td["drag_limit_t"]
    for k in range(1, len(cd)):
        dd = cd[k]["drag_t"] - cd[k - 1]["drag_t"]
        if dl is not None and cd[k]["drag_t"] > dl:
            ev.append({"t": cd[k]["start"], "md": cd[k]["depth"], "event": "Drag above limit", "remarks": f"{cd[k]['drag_t']:.1f} t > {dl:g} t"})
        elif abs(dd) >= 3:
            ev.append({"t": cd[k]["start"], "md": cd[k]["depth"], "event": "Drag increase" if dd > 0 else "Drag decrease", "remarks": f"{dd:+.1f} t vs previous connection"})
    ev.sort(key=lambda e: e["t"], reverse=True)
    td["events"] = ev[:30]
    td["wob_t"] = _r(last.get("wob"), 1)

    # ---------------- BHA
    bha_events = []
    for r in records:
        if r.get("kind") == "equipment" and r.get("event_time") is not None and t0 - 7 * 86400 <= r["event_time"] <= t_end:
            p = r["payload"]
            bha_events.append({"t": r["event_time"], "md": r.get("md"), "event": f"Bit run {p.get('bit_run', '')} / BHA in".strip(), "remarks": f"{p.get('bit_size_in', '--')}\" {p.get('bit_type') or ''}".strip()})
    segs = analysis.get("segments") or []
    names = {"DRILLING_SLIDE": "Slide drilling", "REAMING": "Ream / wash", "TRIP_IN": "Trip in", "TRIP_OUT": "Trip out", "DRILLING_ROTARY": "On bottom (rotary)"}
    prev = None
    for s in segs:
        op = s["op"]
        if op in names and op != prev and not (op == "DRILLING_ROTARY" and prev in ("CONNECTION", "DRILLING_SLIDE")):
            k = bisect.bisect_left(times, s["start"])
            md = rows[min(k, n - 1)].get("bit_depth")
            bha_events.append({"t": s["start"], "md": _r(md, 1), "event": names[op], "remarks": f"{round(s['duration_s'] / 60)} min"})
        prev = op if op != "CONNECTION" else prev
    bha_events.sort(key=lambda e: e["t"], reverse=True)
    total_len = sum(c["length_m"] or 0 for c in comps)
    air = sum((c["length_m"] or 0) * (c["weight_kgpm"] or 0) for c in comps) / 1000 if comps else None
    bf = 1 - mw * 1000 / STEEL_KGM3 if mw else None
    by_kind = {}
    for c in comps:
        by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + (c["length_m"] or 0)
    run_h = (t_end - eq_rec["event_time"]) / 3600 if eq_rec else None
    rot_h = None
    if eq_rec:
        dts = [(rows[i + 1]["t"] - rows[i]["t"]) for i in range(n - 1) if ops[i] in DRILLING and rows[i]["t"] >= eq_rec["event_time"] and rows[i + 1]["t"] - rows[i]["t"] <= 3 * (cfg.get("gap_s") or 30)]
        rot_h = sum(dts) / 3600 if dts else 0.0
    stab = [c for c in comps if "stab" in (c.get("name") or "").lower()]
    bha = {"record": {"t": eq_rec["event_time"], "md": eq_rec.get("md"), **{k: eq.get(k) for k in ("bit_run", "bit_size_in", "bit_type", "serial", "bha", "dull_grade")}} if eq_rec else None,
           "components": comps, "notes": comp_notes, "components_entered": bool(eq.get("components")),
           "params": {"total_length_m": _r(total_len, 1), "dp_m": _r(by_kind.get("dp"), 1), "hwdp_m": _r(by_kind.get("hwdp"), 1), "dc_m": _r(by_kind.get("dc"), 1),
                      "bha_m": _r((by_kind.get("bha") or 0) + (by_kind.get("bit") or 0), 1), "weight_air_t": _r(air, 1) if air and all(c["weight_kgpm"] for c in comps if (c["length_m"] or 0) > 0) else None,
                      "buoyancy_factor": _r(bf, 3), "weight_buoyed_t": _r(air * bf, 1) if air and bf and all(c["weight_kgpm"] for c in comps if (c["length_m"] or 0) > 0) else None,
                      "stabilizers": len(stab) if eq.get("components") else None, "run_hours": _r(run_h, 1), "drilling_hours_in_period": _r(rot_h, 1)},
           "composition": [{"kind": k, "name": KIND_LABEL.get(k, k), "length_m": _r(v, 1)} for k, v in by_kind.items() if v],
           "events": bha_events[:20], "mud_weight_sg": _r(mw, 2), "mud_check_t": mud_rec["event_time"] if mud_rec else None}

    # condition & alerts (no inference without data)
    tq_now_high = None
    if tq_f and lim_t is not None:
        tq_now_high = any((tq(r.get("torque")) or 0) > lim_t for r in rows[-max(1, n // 10):])
    drag_high = (td["drag_t"] > dl) if (td["drag_t"] is not None and dl is not None) else None
    bha["condition"] = [
        {"name": "Bit condition", "value": eq.get("dull_grade") or "Not assessed", "tone": "info" if eq.get("dull_grade") else "muted",
         "basis": "IADC dull grade from the bit record" if eq.get("dull_grade") else "No dull grade recorded (graded after pull-out)"},
        {"name": "Stabilizer wear", "value": "Not measured", "tone": "muted", "basis": "Needs gauge measurement after pull-out"},
        {"name": "Vibration level", "value": "No sensor", "tone": "muted", "basis": "No downhole or high-frequency vibration data"},
        {"name": "Torque high", "value": "No limit set" if tq_now_high is None else ("Detected" if tq_now_high else "Not detected"),
         "tone": "muted" if tq_now_high is None else ("bad" if tq_now_high else "ok"), "basis": f"Surface torque vs limit {lim_t} kNm (latest 10% of period)" if lim_t else "Set torque limit in Configure"},
        {"name": "Drag high", "value": "No limit set" if drag_high is None else ("Detected" if drag_high else "Not detected"),
         "tone": "muted" if drag_high is None else ("bad" if drag_high else "ok"), "basis": f"Last connection drag vs limit {dl} t" if dl else "Set drag limit in Configure"},
    ]

    # ---------------- rule-based checks (shown in the Recommendations panels)
    st = connections["stats"]
    checks = {
        "connection": [
            _check(None if not target else st["above"] == 0, f"Connections above target: {st['above']} of {st['count']}" if target else "Connection target not configured", None if target else "muted"),
            _check(bool(phase_source), "Connection phases measured from " + (phase_source or "— configure slips status codes or hook-load threshold"), None if phase_source else "muted"),
        ],
        "trip": [
            _check(None if slimit is None else not any(l["op"] in TRIPS for l in over),
                   f"Trip speed peaks within limit {slimit} m/s" if slimit is not None and not any(l["op"] in TRIPS for l in over)
                   else f"{sum(1 for l in over if l['op'] in TRIPS)} trip leg(s) above {slimit} m/s" if slimit is not None else "Trip speed limit not configured",
                   None if slimit is not None else "muted"),
            _check(True, f"Trips in period: {len(trips)}" + (f"; last {trip_summary['direction'].replace('TRIP_', 'trip ').lower()}" if trip_summary else ""), "info"),
            _check(None, "Compare trip-tank volume with steel displacement on the Wellbore page", "info"),
        ],
        "torque": [
            _check(None if tq_now_high is None else not tq_now_high, "Torque below limit" if tq_now_high is False else "Torque above limit in recent data" if tq_now_high else "Torque limit not configured", None if tq_now_high is not None else "muted"),
            _check(None if drag_high is None else not drag_high, "Drag below limit" if drag_high is False else "Drag above limit at last connection" if drag_high else "Drag limit not configured or no PU/SO data", None if drag_high is not None else "muted"),
            _check(model is not None, "Torque & drag model active" if model else "Model inputs missing: " + ", ".join(missing), None if model else "muted"),
        ],
    }
    checks["bha"] = checks["torque"][:2] + [_check(bool(eq.get("components")), "BHA component list entered" if eq.get("components") else "Enter BHA components for a detailed schematic", None if eq.get("components") else "muted")]
    checks["speed"] = [checks["trip"][0], _check(None if starget is None else True, f"Target trip speed {starget} m/s" if starget is not None else "Target trip speed not configured", "info" if starget is not None else "muted")]

    return {"available": True, "connections": connections, "string_speed": string_speed, "trip": trip, "torque_drag": td,
            "bha": bha, "checks": checks, "latest": {"t": t_end, "string_speed_mps": string_speed["current_mps"], "block_speed_mps": trip["block_speed_mps"],
                                                       "op": ops[-1], "off_bottom_m": _r((last.get("depth") or 0) - (last.get("bit_depth") or 0), 1) if last.get("depth") is not None and last.get("bit_depth") is not None else None}}
