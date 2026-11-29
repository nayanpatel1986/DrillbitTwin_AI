"""Generic well programme (GTO / drilling programme) structure, validation and import.

Rig- and well-independent. A programme is stored per well as revisions (draft -> active ->
superseded). Imported values always land in a DRAFT; a person must review and activate it.
Planned ranges are planning references only - never alarm limits, targets or setpoints.
"""
from __future__ import annotations

import csv
import io
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

RANGE_UNITS = {
    "wob": ["t", "klbf", "kN"],
    "rpm": ["rpm"],
    "discharge": ["gpm", "lpm", "m3/min", "bbl/min", "spm"],
    "spp": ["psi", "bar", "kg/cm2", "kPa", "MPa"],
    "mud_weight": ["sp.gr", "ppg", "kg/m3", "g/cc"],
    "funnel_viscosity": ["s"],
    "fluid_loss": ["ml"],
    "pv": ["cP"],
    "yp": ["lb/100ft2", "Pa"],
    "gel_0_3": ["lb/100ft2", "Pa"],
    "gel_10_30": ["lb/100ft2", "Pa"],
    "ph": ["pH"],
    "sand": ["%"],
    "solids": ["%"],
}
DRILL_RANGES = ("wob", "rpm", "discharge", "spp")
MUD_RANGES = ("mud_weight", "funnel_viscosity", "fluid_loss", "pv", "yp", "gel_0_3", "gel_10_30", "ph", "sand", "solids")
# conversions to the units the analytics measure in (exact factors only)
TO_PSI = {"psi": 1.0, "bar": 14.5037738, "kg/cm2": 14.2233433, "kPa": 0.145037738, "MPa": 145.037738}
TO_T = {"t": 1.0, "klbf": 0.45359237, "kN": 0.10197162}
TO_GPM = {"gpm": 1.0, "lpm": 0.264172052, "m3/min": 264.172052, "bbl/min": 42.0}


def blank_range() -> Dict[str, Any]:
    return {"min": None, "max": None, "unit": None, "text": "", "source": "", "flag": None}


def blank_section() -> Dict[str, Any]:
    return {"name": "", "md_from": None, "md_to": None, "depth_basis": "MD", "hole_size_in": None, "bit_size_in": None,
            "bit_text": "", "casing_text": "", "casing_size_in": None, "casing_id_in": None, "casing_shoe_md": None, "formations_text": "",
            **{k: blank_range() for k in DRILL_RANGES},
            "mud": {"system": "", **{k: blank_range() for k in MUD_RANGES}},
            "source": "", "notes": "", "flags": []}


def blank_programme() -> Dict[str, Any]:
    return {
        "programme_type": "GTO",
        "identity": {"well_name": "", "rig_name": "", "field": "", "block": "", "operator": "", "well_type": "", "well_profile": "",
                     "objective": "", "timezone": "", "gto_number": "", "gto_revision": "", "effective_date": "",
                     "target_md_m": None, "target_tvd_m": None},
        "depth_reference": {"datum": "", "datum_elevation_m": None, "ground_level_m": None, "units": "m",
                            "md_definition": "Measured depth along the well path below the datum",
                            "tvd_definition": "True vertical depth below the datum"},
        "sections": [],
        "formations": [],
        "deviation_plan": [],
        "milestones": {"depth_basis": "MD", "day_zero_date": "", "items": [], "summary_days": {}},
        "source_document": {"title": "", "filename": "", "sha256": "", "notes": ""},
        "flags": [],
    }


def _num(v):
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        f = float(str(v).strip())
    except ValueError:
        return None
    return f


def validate(p: Dict[str, Any], for_activation: bool = False) -> List[Dict[str, str]]:
    """Errors block activation; flags must be reviewed (acknowledged) before activation."""
    issues: List[Dict[str, str]] = []

    def add(level, path, msg):
        issues.append({"level": level, "path": path, "message": msg})

    ident = p.get("identity") or {}
    if not (ident.get("well_name") or "").strip():
        add("error", "identity.well_name", "Well name is required.")
    tz = (ident.get("timezone") or "").strip()
    if not tz:
        add("error" if for_activation else "flag", "identity.timezone", "Time zone is not set.")
    elif ZoneInfo:
        try:
            ZoneInfo(tz)
        except Exception:
            add("error", "identity.timezone", f"Unknown time zone '{tz}'.")
    if for_activation and not (ident.get("gto_revision") or "").strip():
        add("error", "identity.gto_revision", "GTO / programme revision is required before activation.")
    dref = p.get("depth_reference") or {}
    if not (dref.get("datum") or "").strip():
        add("flag", "depth_reference.datum", "Depth datum (e.g. KB, RT, GL, MSL) is not set.")
    secs = p.get("sections") or []
    if not secs:
        add("error", "sections", "At least one depth section is required.")
    ordered = []
    for i, s in enumerate(secs):
        path = f"sections[{i}]"
        a, b = _num(s.get("md_from")), _num(s.get("md_to"))
        if a is None or b is None:
            add("error", path, "Depth from and to are required.")
        elif a >= b:
            add("error", path, "Depth from must be less than depth to.")
        else:
            ordered.append((a, b, path))
        if s.get("depth_basis") not in ("MD", "TVD"):
            add("error", path + ".depth_basis", "Depth basis must be MD or TVD.")
        shoe = _num(s.get("casing_shoe_md"))
        if shoe is not None and a is not None and b is not None and not (a <= shoe <= b):
            add("flag", path + ".casing_shoe_md", "Casing shoe depth is outside the section interval.")
        groups = [(k, s.get(k) or {}) for k in DRILL_RANGES] + [(f"mud.{k}", (s.get("mud") or {}).get(k) or {}) for k in MUD_RANGES]
        for key, r in groups:
            if not isinstance(r, dict):
                continue
            lo, hi = _num(r.get("min")), _num(r.get("max"))
            base = key.split(".")[-1]
            if (lo is not None or hi is not None) and not r.get("unit"):
                add("error", f"{path}.{key}", "A value is entered without a unit.")
            if r.get("unit") and r.get("unit") not in RANGE_UNITS.get(base, []):
                add("error", f"{path}.{key}", f"Unit '{r.get('unit')}' is not recognised for {base}.")
            if lo is not None and hi is not None and lo > hi:
                add("error", f"{path}.{key}", "Minimum is greater than maximum.")
            if r.get("flag"):
                add("flag", f"{path}.{key}", r["flag"])
        for f in s.get("flags") or []:
            add("flag", path, f)
    ordered.sort()
    for (a1, b1, p1), (a2, b2, p2) in zip(ordered, ordered[1:]):
        if a2 < b1:
            add("error", p2, f"Section overlaps {p1}.")
    for i, f in enumerate(p.get("formations") or []):
        for key in ("pore_pressure", "frac_gradient"):
            g = f.get(key)
            if isinstance(g, dict) and _num(g.get("value")) is not None:
                if g.get("unit") not in ("sg", "ppg", "psi/ft"):
                    add("error", f"formations[{i}].{key}", "Gradient value needs a unit (sg, ppg or psi/ft).")
        pp, fg = f.get("pore_pressure") or {}, f.get("frac_gradient") or {}
        if pp.get("unit") == fg.get("unit") and _num(pp.get("value")) is not None and _num(fg.get("value")) is not None and _num(pp["value"]) >= _num(fg["value"]):
            add("error", f"formations[{i}]", "Pore pressure must be below fracture gradient.")
    ms = p.get("milestones") or {}
    if ms.get("items") and ms.get("depth_basis") not in ("MD", "TVD"):
        add("error", "milestones.depth_basis", "Milestones must state whether depths are MD or TVD.")
    for f in p.get("flags") or []:
        add("flag", "programme", f)
    return issues


def section_at(p: Optional[Dict[str, Any]], md: Optional[float]) -> Optional[Dict[str, Any]]:
    """Section containing MD: [from, to); the deepest section also includes its bottom (TD)."""
    if not p or md is None:
        return None
    secs = [s for s in p.get("sections") or [] if s.get("depth_basis", "MD") == "MD"
            and _num(s.get("md_from")) is not None and _num(s.get("md_to")) is not None]
    deepest = max((_num(s["md_to"]) for s in secs), default=None)
    for s in secs:
        a, b = _num(s["md_from"]), _num(s["md_to"])
        if a <= md < b or (md == b and b == deepest):
            return s
    return None


def range_in(r: Optional[Dict[str, Any]], table: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """Convert a planned range to the measured unit (exact factors) - for display beside actuals."""
    if not r or not r.get("unit") or r["unit"] not in table:
        return None
    f = table[r["unit"]]
    lo, hi = _num(r.get("min")), _num(r.get("max"))
    return {"min": None if lo is None else round(lo * f, 3), "max": None if hi is None else round(hi * f, 3)}


CSV_COLUMNS = ["section_name", "md_from", "md_to", "depth_basis", "hole_size_in", "bit_size_in", "casing_size_in", "casing_shoe_md",
               "wob_min", "wob_max", "wob_unit", "rpm_min", "rpm_max", "discharge_min", "discharge_max", "discharge_unit",
               "spp_min", "spp_max", "spp_unit", "mud_system", "mud_weight_min", "mud_weight_max", "mud_weight_unit",
               "funnel_viscosity_min", "funnel_viscosity_max", "fluid_loss_min", "fluid_loss_max", "yp_min", "yp_max", "yp_unit",
               "ph_min", "ph_max", "source_ref", "notes"]


def csv_template() -> str:
    out = io.StringIO()
    csv.writer(out).writerow(CSV_COLUMNS)
    return out.getvalue()


def sections_from_csv(text: str) -> Dict[str, Any]:
    """Parse a section table exported from the GTO into draft sections. Blank cells stay blank."""
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in ("section_name", "md_from", "md_to") if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError("Missing columns: " + ", ".join(missing))
    sections, notes = [], []
    for n, row in enumerate(reader, start=2):
        s = blank_section()
        s["name"] = (row.get("section_name") or "").strip()
        for k in ("md_from", "md_to", "hole_size_in", "bit_size_in", "casing_size_in", "casing_shoe_md"):
            s[k] = _num(row.get(k))
            if (row.get(k) or "").strip() and s[k] is None:
                s["flags"].append(f"Row {n}: '{k}' value '{row.get(k)}' is not a number; left blank.")
        basis = (row.get("depth_basis") or "").strip().upper()
        s["depth_basis"] = basis if basis in ("MD", "TVD") else None
        if not basis:
            s["flags"].append(f"Row {n}: depth basis not given; choose MD or TVD.")
        units = {"wob": row.get("wob_unit"), "rpm": "rpm", "discharge": row.get("discharge_unit"), "spp": row.get("spp_unit")}
        for k in DRILL_RANGES:
            s[k] = {**blank_range(), "min": _num(row.get(f"{k}_min")), "max": _num(row.get(f"{k}_max")),
                    "unit": (units[k] or "").strip() or None, "source": (row.get("source_ref") or "").strip()}
        mud_units = {"mud_weight": row.get("mud_weight_unit"), "funnel_viscosity": "s", "fluid_loss": "ml", "yp": row.get("yp_unit"), "ph": "pH"}
        s["mud"]["system"] = (row.get("mud_system") or "").strip()
        for k, unit in mud_units.items():
            lo, hi = _num(row.get(f"{k}_min")), _num(row.get(f"{k}_max"))
            if lo is not None or hi is not None:
                s["mud"][k] = {**blank_range(), "min": lo, "max": hi, "unit": (unit or "").strip() or None, "source": (row.get("source_ref") or "").strip()}
        s["source"] = (row.get("source_ref") or "").strip()
        s["notes"] = (row.get("notes") or "").strip()
        sections.append(s)
    if not sections:
        notes.append("No section rows found.")
    return {"sections": sections, "notes": notes}


def sample_programme() -> Dict[str, Any]:
    """SAMPLE values for DEMO MODE only (not from any real GTO)."""
    def rng(lo, hi, unit):
        return {**blank_range(), "min": lo, "max": hi, "unit": unit, "text": f"{lo}-{hi} {unit}", "source": "DEMO SAMPLE"}

    def sec(name, a, b, hole, casing, shoe, wob, rpm, q, spp, mw, fv, fl, yp, ph, system):
        s = blank_section()
        s.update(name=name, md_from=a, md_to=b, hole_size_in=hole, bit_size_in=hole, casing_size_in=casing, casing_shoe_md=shoe,
                 bit_text="PDC (sample)", casing_text=f'{casing}" casing (sample)', source="DEMO SAMPLE")
        s["wob"], s["rpm"], s["discharge"], s["spp"] = rng(*wob, "t"), rng(*rpm, "rpm"), rng(*q, "gpm"), rng(*spp, "psi")
        s["mud"].update(system=system, mud_weight=rng(*mw, "sp.gr"), funnel_viscosity=rng(*fv, "s"), fluid_loss=rng(*fl, "ml"),
                        yp=rng(*yp, "lb/100ft2"), ph=rng(*ph, "pH"))
        return s

    p = blank_programme()
    p["identity"].update(well_name="SAMPLE-WELL-01 (demo)", rig_name="DEMO RIG (simulated)", field="Sample field", operator="Sample operator",
                         well_type="Development (sample)", well_profile="Inclined (sample)", objective="Demonstration only",
                         timezone="Asia/Kolkata", gto_number="DEMO-GTO-001", gto_revision="SAMPLE-A", target_md_m=3000.0, target_tvd_m=2950.0)
    p["depth_reference"].update(datum="RT (sample)", datum_elevation_m=12.0, ground_level_m=5.0)
    p["sections"] = [
        sec('17 1/2" (sample)', 0, 300, 17.5, 13.375, 300, (3, 8), (60, 90), (750, 900), (400, 900), (1.03, 1.08), (45, 60), (8, 12), (10, 20), (9.0, 9.5), "Spud mud (sample)"),
        sec('12 1/4" (sample)', 300, 1800, 12.25, 9.625, 1800, (8, 14), (80, 120), (700, 850), (1500, 2300), (1.10, 1.25), (42, 55), (5, 8), (14, 26), (9.0, 9.6), "WBM (sample)"),
        sec('8 1/2" (sample)', 1800, 3000, 8.5, 7.0, 3000, (6, 12), (90, 130), (450, 600), (2000, 2900), (1.28, 1.40), (48, 62), (3, 6), (26, 40), (8.0, 8.6), "Inhibitive WBM (sample)"),
    ]
    for sec_, cid in zip(p["sections"], (12.415, 8.681, 6.276)):
        sec_["casing_id_in"] = cid
    g = lambda v: {"value": v, "unit": "sg"}  # noqa: E731
    p["formations"] = [{"name": "Formation A (sample)", "top_md": 0, "base_md": 1200, "pore_pressure": g(1.03), "frac_gradient": g(1.55)},
                       {"name": "Formation B (sample)", "top_md": 1200, "base_md": 2400, "pore_pressure": g(1.08), "frac_gradient": g(1.62)},
                       {"name": "Reservoir C (sample)", "top_md": 2400, "base_md": 3000, "pore_pressure": g(1.22), "frac_gradient": g(1.68)}]
    p["deviation_plan"] = [{"md": 800, "inc": 0, "azi": 0, "tvd": 800, "drift": 0, "label": "KOP (sample)"},
                           {"md": 1000, "inc": 12, "azi": 200, "tvd": 998.5, "drift": 20.8, "label": "EOB (sample)"},
                           {"md": 3000, "inc": 12, "azi": 200, "tvd": 2954.9, "drift": 436.6, "label": "TD (sample)"}]
    p["milestones"] = {"depth_basis": "MD", "day_zero_date": "", "summary_days": {"drilling": 34, "total": 40},
                       "items": [{"label": "Spud", "day": 0, "md": 0}, {"label": "Surface casing", "day": 4, "md": 300},
                                 {"label": "Intermediate casing", "day": 19, "md": 1800}, {"label": "TD", "day": 32, "md": 3000}]}
    p["source_document"].update(title="DEMO SAMPLE PROGRAMME - SIMULATED", notes="Sample values for demonstration only.")
    p["flags"] = []
    return p
