"""Well Management: validation and derived engineering tables for the shared well records.

Records (analytics_store entries, revisioned / voidable, effective from their event time):
  wellbore      identity of a wellbore / sidetrack: id, parent, kick-off MD, planned/actual, spud
  casing        installed (or planned) casing / liner string: OD, ID, grade, weight, top & shoe MD
  survey        accepted station MD / inclination / azimuth + north reference, source, revision
  mud_check     timestamped mud report incl. sample location, temperature, Fann readings
  rig_equipment rig / pump / surface-line specifications (configured, not measured condition)
  benchmark     approved performance benchmarks (separate from limits in Targets & limits / Ratings & sensors)
  equipment     bit / BHA run (existing)

Everything here is read-only analytics; nothing is sent to the PLC or rig equipment.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

BENCHMARK_METRICS = {
    "connection_s": ("Connection (slips-to-slips / bottom-to-bottom)", "s"),
    "pre_connection_s": ("Pre-connection (off bottom → in slips)", "s"),
    "post_connection_s": ("Post-connection (out of slips → on bottom)", "s"),
    "w2w_s": ("Weight-to-weight (off bottom → back on bottom)", "s"),
    "stand_time_s": ("Stand time (connection end → next connection start)", "s"),
    "trip_in_mph": ("Trip-in rate (net)", "m/h"),
    "trip_out_mph": ("Trip-out rate (net)", "m/h"),
    "trip_in_stand_s": ("Trip-in stand cycle", "s"),
    "trip_out_stand_s": ("Trip-out stand cycle", "s"),
}
HOLE_SCOPES = ("any", "cased", "open")


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(v, d=2):
    return None if v is None else round(v, d)


def _active(records, kind, t=None):
    out = [r for r in records if r.get("kind") == kind and (t is None or (r.get("event_time") or 0) <= t)]
    return sorted(out, key=lambda r: r.get("event_time") or 0)


# ------------------------------------------------------------------ surveys (minimum curvature)
def survey_table(records: List[Dict[str, Any]], vs_azimuth_deg: Optional[float] = None, t: Optional[float] = None) -> Dict[str, Any]:
    """Accepted stations → TVD, N/S, E/W, DLS (°/30 m), vertical section. Method: minimum curvature (SPE/API standard).
    A station re-entered at the same MD supersedes the earlier one (latest record wins). Validation issues are listed,
    invalid stations are excluded rather than guessed."""
    issues: List[Dict[str, str]] = []
    by_md: Dict[float, Dict[str, Any]] = {}
    meta = {"north_refs": set(), "sources": set(), "revisions": set()}
    for r in _active(records, "survey", t):
        md, p = _num(r.get("md")), r.get("payload") or {}
        inc, azi = _num(p.get("inc")), _num(p.get("azi"))
        if md is None or inc is None or azi is None:
            issues.append({"level": "error", "text": f"Station at {r.get('md')} m: MD, inclination and azimuth are required (excluded)."})
            continue
        if md < 0 or not 0 <= inc <= 180 or not 0 <= azi < 360:
            issues.append({"level": "error", "text": f"Station at {md:g} m: values out of range (inc 0–180°, azi 0–<360°) (excluded)."})
            continue
        if md in by_md:
            issues.append({"level": "info", "text": f"Station at {md:g} m re-entered: latest record used."})
        by_md[md] = {"md": md, "inc": inc, "azi": azi, "t": r.get("event_time"), "north_ref": p.get("north_ref"), "source": p.get("source"),
                     "revision": p.get("revision"), "tool": p.get("tool")}
        for k, key in (("north_refs", "north_ref"), ("sources", "source"), ("revisions", "revision")):
            if p.get(key):
                meta[k].add(str(p[key]))
    st = sorted(by_md.values(), key=lambda s: s["md"])
    if len(meta["north_refs"]) > 1:
        issues.append({"level": "error", "text": f"Mixed north references in accepted surveys: {', '.join(sorted(meta['north_refs']))}."})
    if st and not meta["north_refs"]:
        issues.append({"level": "flag", "text": "North reference (True / Grid / Magnetic) not recorded on any station."})
    rows = []
    prev = {"md": 0.0, "inc": 0.0, "azi": st[0]["azi"] if st else 0.0}
    tvd = n = e = 0.0
    vs_az = math.radians(vs_azimuth_deg) if vs_azimuth_deg is not None else None
    for s in st:
        dmd = s["md"] - prev["md"]
        i1, i2, a1, a2 = map(math.radians, (prev["inc"], s["inc"], prev["azi"], s["azi"]))
        cos_dl = math.cos(i2 - i1) - math.sin(i1) * math.sin(i2) * (1 - math.cos(a2 - a1))
        dl = math.acos(max(-1.0, min(1.0, cos_dl)))
        rf = 1.0 if dl < 1e-9 else 2 / dl * math.tan(dl / 2)
        if dmd > 0:
            tvd += dmd / 2 * (math.cos(i1) + math.cos(i2)) * rf
            n += dmd / 2 * (math.sin(i1) * math.cos(a1) + math.sin(i2) * math.cos(a2)) * rf
            e += dmd / 2 * (math.sin(i1) * math.sin(a1) + math.sin(i2) * math.sin(a2)) * rf
        dls = math.degrees(dl) * 30.0 / dmd if dmd > 0 else None
        if dls is not None and dls > 10:
            issues.append({"level": "flag", "text": f"Dogleg severity {dls:.1f}°/30 m between {prev['md']:g} and {s['md']:g} m - check the station."})
        rows.append({**s, "tvd": _r(tvd, 2), "ns": _r(n, 2), "ew": _r(e, 2), "dls": _r(dls, 2),
                     "vs": _r(n * math.cos(vs_az) + e * math.sin(vs_az), 2) if vs_az is not None else None,
                     "closure": _r(math.hypot(n, e), 2), "closure_azi": _r((math.degrees(math.atan2(e, n)) + 360) % 360, 1) if (n or e) else None})
        prev = s
    if st and vs_azimuth_deg is None:
        issues.append({"level": "info", "text": "Vertical-section azimuth not set (Well Management › Wellbore) - VS not calculated."})
    return {"stations": rows, "issues": issues, "method": "Minimum curvature; DLS per 30 m; VS = N·cos(az) + E·sin(az)",
            "north_ref": ", ".join(sorted(meta["north_refs"])) or None, "sources": sorted(meta["sources"]), "revisions": sorted(meta["revisions"])}


# ------------------------------------------------------------------ casing
def casing_strings(records, t=None, programme=None) -> Dict[str, Any]:
    """Installed casing records (actual) and programme casing (planned), with ordering / overlap / clearance checks."""
    inst = []
    for r in _active(records, "casing", t):
        p = r.get("payload") or {}
        inst.append({"name": p.get("name") or "Casing", "kind": p.get("string_type") or "casing", "status": p.get("status") or "installed",
                     "od_in": _num(p.get("od_in")), "id_in": _num(p.get("id_in")), "drift_in": _num(p.get("drift_in")), "grade": p.get("grade"),
                     "weight_ppf": _num(p.get("weight_ppf")), "top_md": _num(p.get("top_md")) if _num(p.get("top_md")) is not None else 0.0,
                     "shoe_md": _num(r.get("md")) if r.get("md") is not None else _num(p.get("shoe_md")), "t": r.get("event_time"),
                     "simulated": r.get("source") == "demo", "id": r.get("id")})
    installed = [c for c in inst if c["status"] == "installed"]
    issues = validate_casing(installed)
    planned = []
    for s in (programme or {}).get("sections") or []:
        if _num(s.get("casing_shoe_md")) is not None:
            planned.append({"name": s.get("casing_text") or s.get("name"), "od_in": _num(s.get("casing_size_in")), "id_in": _num(s.get("casing_id_in")),
                            "shoe_md": _num(s.get("casing_shoe_md")), "hole_in": _num(s.get("hole_size_in")), "status": "planned"})
    for c in installed:
        pl = next((p for p in planned if p["od_in"] and c["od_in"] and abs(p["od_in"] - c["od_in"]) < 0.01), None)
        if pl and pl["shoe_md"] is not None and c["shoe_md"] is not None and abs(pl["shoe_md"] - c["shoe_md"]) > 0.5:
            c["vs_plan_m"] = _r(c["shoe_md"] - pl["shoe_md"], 1)
    return {"installed": sorted(installed, key=lambda c: c["shoe_md"] or 0), "planned": planned, "other": [c for c in inst if c["status"] != "installed"],
            "issues": issues}


def validate_casing(strings) -> List[Dict[str, str]]:
    out = []
    for c in strings:
        nm = f"{c['name']} ({c['od_in']}\")" if c.get("od_in") else c["name"]
        if c["od_in"] is None or c["id_in"] is None:
            out.append({"level": "error", "text": f"{nm}: OD and ID are required."})
        elif c["id_in"] >= c["od_in"]:
            out.append({"level": "error", "text": f"{nm}: ID must be smaller than OD."})
        if c["shoe_md"] is None:
            out.append({"level": "error", "text": f"{nm}: shoe MD is required."})
        elif c["top_md"] is not None and c["top_md"] >= c["shoe_md"]:
            out.append({"level": "error", "text": f"{nm}: top MD must be above the shoe."})
    ok = sorted([c for c in strings if c["od_in"] and c["id_in"] and c["shoe_md"] is not None], key=lambda c: c["shoe_md"])
    for a, b in zip(ok, ok[1:]):
        if b["od_in"] >= a["id_in"]:
            out.append({"level": "error", "text": f"{b['name']} OD {b['od_in']}\" does not fit inside {a['name']} ID {a['id_in']}\" (deeper string must be smaller)."})
        if b["top_md"] is not None and b["top_md"] > a["shoe_md"]:
            out.append({"level": "error", "text": f"{b['name']} top {b['top_md']:g} m is below the previous shoe {a['shoe_md']:g} m (no overlap / liner lap)."})
    return out


def installed_casing_at(records, t, hole_md) -> Tuple[Optional[float], Optional[float]]:
    """Deepest installed casing (ID, shoe) at or above hole depth, effective at time t. None if no installed record."""
    best = None
    for r in _active(records, "casing", t):
        p = r.get("payload") or {}
        if (p.get("status") or "installed") != "installed":
            continue
        shoe = _num(r.get("md")) if r.get("md") is not None else _num(p.get("shoe_md"))
        cid = _num(p.get("id_in"))
        if shoe is not None and cid and hole_md is not None and shoe <= hole_md + 0.5:
            if best is None or shoe > best[1]:
                best = (cid, shoe)
    return best if best else (None, None)


# ------------------------------------------------------------------ rig equipment / mud
def rig_equipment_at(records, t) -> Optional[Dict[str, Any]]:
    recs = _active(records, "rig_equipment", t)
    return (recs[-1].get("payload") or {}) if recs else None


def validate_rig_equipment(p: Dict[str, Any]) -> List[str]:
    errs = []
    for k in ("liner_in", "stroke_in", "pump_eff_pct", "block_weight_t", "pump_count"):
        v = p.get(k)
        if v is not None and (_num(v) is None or _num(v) <= 0):
            errs.append(f"{k} must be a positive number (leave empty when unknown - it is not treated as zero)")
    if _num(p.get("pump_eff_pct")) is not None and _num(p["pump_eff_pct"]) > 100:
        errs.append("pump_eff_pct must be ≤ 100")
    for i, ln in enumerate(p.get("surface_lines") or []):
        if _num(ln.get("length_m")) is None or _num(ln.get("id_in")) is None or _num(ln["length_m"]) <= 0 or _num(ln["id_in"]) <= 0:
            errs.append(f"surface line {i + 1}: length (m) and ID (in) must be positive")
    return errs


def rheology(mud: Dict[str, Any]) -> Dict[str, Any]:
    """Power-law parameters per API RP 13D from measured Fann readings when present; otherwise from PV/YP (θ600 = 2PV + YP,
    θ300 = PV + YP). Pipe: θ600/θ300; annulus: θ100/θ3 (if measured), else pipe values. Original readings are not altered."""
    f = {k: _num(mud.get(k)) for k in ("fann_600", "fann_300", "fann_200", "fann_100", "fann_6", "fann_3")}
    pv, yp = _num(mud.get("pv_cp")), _num(mud.get("yp_lb100ft2"))
    src = None
    t600, t300 = f["fann_600"], f["fann_300"]
    if t600 and t300 and t600 > t300 > 0:
        src = "measured Fann 600/300"
    elif pv is not None and yp is not None and pv > 0 and yp >= 0:
        t600, t300, src = 2 * pv + yp, pv + yp, "PV/YP (Bingham → θ600/θ300)"
    if not src:
        return {"available": False}
    n_p = 3.32 * math.log10(t600 / t300)
    k_p = 5.11 * t300 / (511 ** n_p)
    out = {"available": True, "n_pipe": n_p, "k_pipe": k_p, "source": src, "theta600": t600, "theta300": t300,
           "pv_calc": _r(t600 - t300, 1), "yp_calc": _r(2 * t300 - t600, 1)}
    if f["fann_100"] and f["fann_3"] and f["fann_100"] > f["fann_3"] > 0:
        n_a = 0.657 * math.log10(f["fann_100"] / f["fann_3"])
        out.update({"n_ann": n_a, "k_ann": 5.11 * f["fann_100"] / (170.2 ** n_a), "ann_source": "measured Fann 100/3 (API RP 13D annulus)"})
    else:
        out.update({"n_ann": n_p, "k_ann": k_p, "ann_source": "pipe parameters (no θ100/θ3)"})
    return out


# ------------------------------------------------------------------ benchmarks
def benchmarks_at(records, t, approved_only=True) -> Dict[str, List[Dict[str, Any]]]:
    """Latest benchmark per (metric, hole scope, hole size) effective at t. Draft benchmarks are listed but not applied."""
    best: Dict[Tuple[str, str, Optional[float]], Dict[str, Any]] = {}
    for r in _active(records, "benchmark", t):
        p = r.get("payload") or {}
        m = p.get("metric")
        if m not in BENCHMARK_METRICS or _num(p.get("value")) is None:
            continue
        if approved_only and p.get("approval") != "approved":
            continue
        key = (m, p.get("hole") or "any", _num(p.get("hole_size_in"))) + (() if approved_only else (p.get("approval"),))
        best[key] = {"metric": m, "label": BENCHMARK_METRICS[m][0], "unit": BENCHMARK_METRICS[m][1], "value": _num(p["value"]),
                     "hole": key[1], "hole_size_in": key[2], "source": p.get("source"), "approval": p.get("approval"),
                     "from": r.get("event_time"), "simulated": r.get("source") == "demo"}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for key, v in best.items():
        out.setdefault(key[0], []).append(v)
    return out


def pick_benchmark(bm: Dict[str, List[Dict[str, Any]]], metric: str, cased: Optional[bool] = None, hole_in: Optional[float] = None):
    """Most specific applicable benchmark: matching hole size, then cased/open scope, then 'any'."""
    cands = bm.get(metric) or []
    scope = None if cased is None else ("cased" if cased else "open")

    def rank(b):
        s = 0
        if b["hole_size_in"] is not None:
            if hole_in is None or abs(b["hole_size_in"] - hole_in) > 0.01:
                return -1
            s += 2
        if b["hole"] != "any":
            if b["hole"] != scope:
                return -1
            s += 1
        return s
    ranked = sorted(((rank(b), b) for b in cands), key=lambda x: -x[0])
    return ranked[0][1] if ranked and ranked[0][0] >= 0 else None


def apply_benchmarks(cfg: Dict[str, Any], bm: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Approved benchmark records override the single-value targets in Targets & limits for rig-performance ILT."""
    out = dict(cfg)
    src = {}
    b = pick_benchmark(bm, "connection_s") or pick_benchmark(bm, "w2w_s")
    if b:
        out["connection_target_min"] = b["value"] / 60.0
        src["connection_target_min"] = f"benchmark record ({b['label']}, {b['source'] or 'no source'})"
    for d in ("in", "out"):
        b = pick_benchmark(bm, f"trip_{d}_mph")
        if b:
            out[f"trip_rate_target_{d}_mph"] = b["value"]
            src[f"trip_rate_target_{d}_mph"] = f"benchmark record ({b['source'] or 'no source'})"
        tb = {}
        for scope in ("cased", "open"):
            b = pick_benchmark(bm, f"trip_{d}_mph", cased=(scope == "cased"))
            if b and b.get("hole") == scope:
                tb[scope] = b["value"]
        if len(tb) == 2:
            out.setdefault("_trip_bm", {})[d] = tb
            src[f"trip_rate_target_{d}_mph"] = f"benchmark records (cased {tb['cased']:g} / open {tb['open']:g} m/hr, split at the installed shoe)"
            if not out.get(f"trip_rate_target_{d}_mph"):
                out[f"trip_rate_target_{d}_mph"] = None
    # per-phase / per-stand benchmarks used by the stand and trip sheets
    bmv = {}
    for m in ("pre_connection_s", "post_connection_s", "w2w_s", "stand_time_s", "trip_in_stand_s", "trip_out_stand_s"):
        b = pick_benchmark(bm, m)
        if b:
            bmv[m] = b["value"]
            src[m] = f"benchmark record ({b['label']}, {b['source'] or 'no source'})"
    out["_bm"] = bmv
    out["_benchmark_sources"] = src
    return out


# ------------------------------------------------------------------ readiness
SCHEDULE = [
    ("Well identity & datum", "Well programme › Identity / Depth reference", "Once per well; revise when the datum or identity changes"),
    ("Wellbores / sidetracks", "Records › Wellbore", "Once per wellbore; when a sidetrack is planned or kicked off"),
    ("GTO / well programme", "Well programme (import → review → activate)", "Once per well and on each approved revision"),
    ("Geometry & installed casing", "Records › Casing / liner", "When a casing or liner is run, or a section changes"),
    ("BHA / bit run", "Records › Bit / BHA / pumps (dull grade at pull-out)", "Each run or assembly change"),
    ("Surveys", "Records › Surveys (or CSV import)", "Each accepted survey"),
    ("Mud properties", "Records › Mud checks", "Each new measurement (not retrospective)"),
    ("Rig, pump & surface-line specifications", "Records › Rig equipment", "Initially and after equipment changes"),
    ("Benchmarks (performance)", "Records › Benchmarks (approval status)", "When approved benchmarks change"),
    ("Safety / operating limits", "Targets & limits; Ratings & sensors", "When approved limits change"),
    ("Operational annotations", "Records › Events / NPT / transfers", "When events occur"),
    ("Live measurements", "Automatic from telemetry", "Continuous"),
]


def readiness(records, programme, cfg, t, signals_available: Dict[str, bool]) -> List[Dict[str, Any]]:
    """Which analyses the available inputs support - each item lists what is present and what is missing."""
    has = lambda kind: any(r.get("kind") == kind and (r.get("event_time") or 0) <= t for r in records)  # noqa: E731
    eq = _active(records, "equipment", t)
    bit = next((r for r in reversed(eq) if _num((r.get("payload") or {}).get("bit_size_in"))), None)
    bp = (bit or {}).get("payload") or {}
    mud = _active(records, "mud_check", t)
    mp = (mud[-1].get("payload") or {}) if mud else {}
    sig = lambda *k: all(signals_available.get(x) for x in k)  # noqa: E731
    items = []

    def add(name, deps, missing, page):
        items.append({"analysis": name, "status": "Supported" if not missing else "Missing inputs", "missing": missing, "inputs": deps, "page": page})
    add("On-bottom ROP, footage, operation timeline", ["depth", "bit depth", "WOB/RPM/flow tags"],
        [m for m, ok in (("hole depth tag", sig("depth")), ("bit depth tag", sig("bit_depth"))) if not ok], "Overview, Rig Performance")
    add("Connection phases (pre / in slips / post)", ["slips signal or slips hook-load threshold"],
        [] if (cfg.get("slips_in_codes") or cfg.get("slips_hookload_t") is not None) else ["slips status codes or slips hook-load threshold (Ratings & sensors)"], "Rig Performance › Connections")
    add("ILT against benchmarks", ["approved benchmark records or targets"],
        [] if (has("benchmark") or cfg.get("connection_target_min")) else ["approved connection / trip benchmarks (Records › Benchmarks)"], "Rig Performance › ILT/NPT")
    add("MSE / DOC", ["torque unit", "bit size"], [m for m, ok in (("verified torque unit", cfg.get("torque_unit")), ("bit record with size", bit)) if not ok], "Drilling Performance")
    add("Hydraulics / ECD", ["mud check (MW + PV/YP or Fann)", "bit record (DP/collar OD/ID, BHA length, TFA)", "hole size", "casing"],
        [m for m, ok in (("mud check with MW and rheology", mp.get("mud_weight_sg") and (mp.get("pv_cp") or mp.get("fann_600"))),
                         ("drill pipe & collar OD/ID, BHA length", bp.get("dp_od_in") and bp.get("dc_od_in") and bp.get("bha_length_m")),
                         ("nozzle TFA", bp.get("tfa_in2")), ("casing (installed record or programme)", has("casing") or any(_num(s.get("casing_shoe_md")) for s in (programme or {}).get("sections") or []))) if not ok],
        "Wellbore › Hydraulics")
    add("Surface pressure losses", ["rig equipment record with surface lines"], [] if (rig_equipment_at(records, t) or {}).get("surface_lines") else ["surface-line lengths and IDs (Records › Rig equipment)"], "Wellbore › Hydraulics")
    add("TVD, DLS, vertical section", ["accepted surveys", "north reference", "VS azimuth"],
        [m for m, ok in (("accepted surveys", has("survey")), ("VS azimuth", cfg.get("vs_azimuth_deg") is not None)) if not ok], "Wellbore, Drillstring")
    add("Well balance margins", ["PP/FG profile (approved or programme)", "mud check"],
        [m for m, ok in (("PP/FG profile", has("ppfg") or any((f.get("pore_pressure") or {}).get("value") for f in (programme or {}).get("formations") or [])), ("mud check", mud)) if not ok], "Wellbore › Well Balance")
    add("Trip sheet (expected vs measured displacement)", ["trip-tank tag", "string geometry (bit/BHA record)", "pipe-fill assumption"],
        [m for m, ok in (("trip-tank tag", sig("trip_tank")), ("drill pipe OD/ID", bp.get("dp_od_in") and bp.get("dp_id_in")),
                         ("pipe-fill assumption (Targets & limits)", cfg.get("trip_pipe_fill"))) if not ok], "Drillstring › Trip (View trip sheet)")
    add("Pump-stop flowback comparison", ["flow-in tag", "active-tank or trip-tank tags", "≥ 5 comparable pump stops"],
        [m for m, ok in (("flow-in tag", sig("flow_in")), ("tank tags", sig("tank1") or sig("trip_tank"))) if not ok], "Wellbore › Hole Cleaning (View flowback)")
    add("Torque & drag model", ["string components", "surveys", "mud weight", "friction factors (assumed or calibrated)"],
        [m for m, ok in (("friction factors", cfg.get("ff_open") is not None and cfg.get("ff_cased") is not None), ("surveys", has("survey"))) if not ok], "Drillstring › Torque & Drag")
    return items


DEFINITIONS = {
    "survey": "Minimum curvature; DLS in °/30 m; VS along the configured azimuth; latest record wins at a repeated MD.",
    "casing": "Installed casing records (actual) take precedence over programme casing (planned) for hydraulics and geometry.",
    "rheology": "API RP 13D power law: pipe from θ600/θ300, annulus from θ100/θ3 when measured; else from PV/YP.",
    "surface": "Surface losses = Σ pipe-flow losses (same power-law model) through each configured surface line (length, ID).",
    "benchmark": "Only approved benchmark records are applied; the most specific (hole size, cased/open) applicable at the time wins.",
}
