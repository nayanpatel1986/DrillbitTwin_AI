"""Requirements catalogue: every input each analytics feature uses, where it is entered, and how its status is checked.

Built from the code paths that consume each value (see `used_by`), not from a generic list. Status is evaluated
against one data scope (real or demo) without changing the active mode:

    available       value present (tag mapped and receiving / record or setting entered and valid)
    unmapped        telemetry key has no tag mapping in the Modbus configuration
    unverified      present, but the unit/scaling is not engineering-confirmed, or a factory default is in use
    missing         mapped but no data in the check window, or the manual / configuration value is not entered
    not implemented the application has no calculation that could use it yet
"""
from typing import Any, Dict, List, Optional

TH = "Rig Analytics › Configure › Thresholds"
REC = "Rig Analytics › Configure › Records"
PRG = "Rig Analytics › Configure › Well programme"
RIG = "Rig Analytics › Configure › Rig profile"
DS = "Rig Analytics › Configure › Data source"
MB = "Settings › Modbus Configuration › DAQ-10 registers (administrator)"
WELL = "Main menu › Well (create / activate the well)"

TYPE_LABEL = {"auto": "Automatic (PLC / historian)", "manual": "Manual measurement / annotation", "config": "Engineering configuration", "calc": "Calculated"}


def _tag(key, label, tag, unit, conv, used_by):
    return {"id": f"tag:{key}", "label": label, "type": "auto", "source": tag, "unit": unit, "conversion": conv,
            "where": f"{MB} › {tag.split(' ')[0]}; unit check: {DS} › Sensor unit verification", "when": "Continuous (mapping once; re-check after sensor or PLC changes)",
            "validation": "Finite numeric samples; stale > 60 s, flat-line and spike checks (Analytics Health)", "effective": "Each sample time-stamped by the collector",
            "check": ("tag", key), "used_by": used_by}


def _cfg(key, label, group, unit, when, used_by, validation="Number > 0", default_ok=False):
    return {"id": f"cfg:{key}", "label": label, "type": "config", "source": f"config field `{key}`", "unit": unit,
            "where": f"{TH} › {group} › {label}", "when": when, "validation": validation,
            "effective": "Saved as a new configuration revision per rig; past periods use the revision in force then",
            "check": ("cfg", key, default_ok), "used_by": used_by}


def _rec(rid, label, kind, field, form, flabel, unit, when, used_by, typ="manual", validation="", check=None):
    return {"id": rid, "label": label, "type": typ, "source": f"record `{kind}`" + (f" field `{field}`" if field else ""), "unit": unit,
            "where": f"{REC} › {form}" + (f" › {flabel}" if flabel else ""), "when": when, "validation": validation,
            "effective": "Date & time on the record = effective from; corrections void the old record with a reason (history kept)",
            "check": check or ("rec", kind, field), "used_by": used_by}


def _prg(rid, label, path, card, flabel, unit, when, used_by, validation=""):
    return {"id": rid, "label": label, "type": "config", "source": f"well programme `{path}`", "unit": unit,
            "where": f"{PRG} › {card} › {flabel}", "when": when, "validation": validation,
            "effective": "Programme revision: import/enter as draft → review → activate; each revision has its effective date",
            "check": ("prg", path), "used_by": used_by}


INPUTS: List[Dict[str, Any]] = [
    # ---------------------------------------------------------------- A. automatic telemetry (DAQ-10 via Modbus / Telegraf → historian)
    _tag("depth", "Hole depth", "DEPTH (DAQ10_Depth_FLOAT32)", "m", "ft × 0.3048", "operation classifier, footage, ROP, sections, all depth-based views"),
    _tag("bit_depth", "Bit depth", "BITDEPTH (DAQ10_BitDepth_FLOAT32)", "m", "ft × 0.3048", "on/off bottom, connections, trips, trip sheet, T&D, hydraulics depth"),
    _tag("rop", "ROP (sensor)", "ROP (DAQ10_ROP_FLOAT32)", "m/hr", "ft/hr → m/hr", "instantaneous ROP display, Health ROP cross-check (footage-based ROP does not need it)"),
    _tag("wob", "Weight on bit", "WOB (DAQ10_WOB_FLOAT32)", "t", "klbf × 0.453592 (unit not engineering-confirmed)", "drilling state, MSE, optimisation map, DOC, T&D"),
    _tag("rpm", "Rotary RPM", "RPM (DAQ10_RPM_FLOAT32)", "rpm", "× 1 (unit not engineering-confirmed)", "rotary vs slide, MSE, DOC, stick-slip index, optimisation"),
    _tag("torque", "Rotary torque", "TORQUE (DAQ10_TORQUE_FLOAT32)", "kNm after unit set", "× 1 — physical unit unknown until Torque unit is set", "MSE, torque trend/limit, T&D torque, torque oscillation"),
    _tag("hookload", "Hook load", "WOH (DAQ10_WOH_FLOAT32)", "t", "klbf × 0.453592", "slips by hook load, pick-up/slack-off/ROB, drag, T&D comparison, block-weight check"),
    _tag("block", "Block position", "BH (DAQ10_BH_FLOAT32)", "m", "ft × 0.305", "string speed, stand cycles, Drillstring › String Speed"),
    _tag("spp", "Standpipe pressure", "STP_PRS (DAQ10_STP_PRS_FLOAT32)", "psi", "× 1", "pumping state, SPP vs model, pressure surge, SPP limit"),
    _tag("flow_in", "Flow in", "FLOW_IN (DAQ10_FLOW_IN_FLOAT32)", "gpm", "× 1", "hydraulics, ECD, cuttings transport, flow balance, pump-stop events"),
    _tag("flow_out_pct", "Return flow paddle", "FLOW_OUT (DAQ10_FLOW_OUT_FLOAT32)", "%", "× 1 (paddle %, not a flow rate)", "flow balance (needs paddle calibration), flowback, flow instability"),
    _tag("spm1", "Pump 1 SPM", "PUMP1 (DAQ10_PUMP1_FLOAT32)", "spm", "× 1", "pump output vs flow meter, pumping state"),
    _tag("spm2", "Pump 2 SPM", "PUMP2 (DAQ10_PUMP2_FLOAT32)", "spm", "× 1", "pump output vs flow meter, pumping state"),
    _tag("spm", "Total SPM", "TOT_SPM (DAQ10_TOT_SPM_FLOAT32)", "spm", "× 1", "pumping state when individual pumps are absent"),
    _tag("tank1", "Active tank 1 volume", "TANK_1 (DAQ10_TANK_1_FLOAT32)", "m³", "× 1 (volume computed by the DAQ strapping)", "active volume, gain/loss indicators, flowback"),
    _tag("tank2", "Active tank 2 volume", "TANK_2 (DAQ10_TANK_2_FLOAT32)", "m³", "× 1", "active volume, gain/loss indicators, flowback"),
    _tag("tank3", "Tank 3 volume", "TANK_3 (DAQ10_TANK_3_FLOAT32)", "m³", "× 1", "active volume only if selected as active"),
    _tag("trip_tank", "Trip tank volume", "TRIP_TNK (DAQ10_TRIP_TNK_FLOAT32)", "m³", "× 1", "trip sheet measured fill/returns, refill detection"),
    _tag("total_vol", "DAQ total volume", "TOTAL_VOL (DAQ10_TOTAL_VOL_FLOAT32)", "m³", "× 1.008987 (unit not confirmed)", "display / cross-check only"),
    _tag("gain_loss", "DAQ gain/loss", "GAIN_LSS (DAQ10_GAIN_LSS_FLOAT32)", "m³", "× 0.158987 (unit not confirmed)", "display only — the application computes its own volume change"),
    _tag("slips", "Slips status", "SLIPS_STAT (DAQ10_SLIPS_STAT_FLOAT32)", "code", "code (meaning set by Slips 'in' codes)", "connection phases (bottom→slips, in slips, slips→bottom), trip stand cycles"),
    _tag("activity", "Rig activity code", "ACTIVITY (DAQ10_activity_FLOAT32)", "code", "code", "not used by calculations (the application classifies operations itself)"),

    # ---------------------------------------------------------------- B. identity, programme and rig profile
    {"id": "well:active", "label": "Active well (name, rig)", "type": "config", "source": "Well register (wells table)", "unit": "—", "where": WELL,
     "when": "Once per well", "validation": "One active well per rig", "effective": "Well status active/inactive", "check": ("well",), "used_by": "record scope, programme, every page header"},
    {"id": "rig:profile", "label": "Rig name & ID", "type": "config", "source": "rig profile `name`, `rig_id`", "unit": "—", "where": f"{RIG} › Rig name / Rig ID",
     "when": "Once per rig", "validation": "Unique rig ID", "effective": "Rig profile revisions", "check": ("rig", "name"), "used_by": "rig selection, report headers, per-rig configuration"},
    {"id": "rig:timezone", "label": "Rig time zone", "type": "config", "source": "rig profile `timezone`", "unit": "IANA zone", "where": f"{RIG} › Time zone (IANA)",
     "when": "Once per rig", "validation": "Valid IANA name, e.g. Asia/Kolkata", "effective": "Rig profile revisions", "check": ("rig", "timezone"),
     "used_by": "Rig Performance 'Today' window, shift windows, daily reports, depth-vs-days"},
    {"id": "rig:shifts", "label": "Shift start times", "type": "config", "source": "rig profile `shifts`", "unit": "hh:mm (rig time)", "where": f"{RIG} › Shift 1 starts / Shift 2 starts",
     "when": "Once per rig; when the shift pattern changes", "validation": "Two different times", "effective": "Rig profile revisions", "check": ("rig", "shifts"),
     "used_by": "Rig Performance › Shift, shift reports"},
    _prg("prg:identity", "Well identity (well, field, operator, GTO no./revision)", "identity.well_name", "Well identity & revision", "Well name …", "—", "Once per well; each GTO revision",
         "report headers, programme traceability", "Well name required"),
    _prg("prg:timezone", "Well time zone (programme)", "identity.timezone", "Well identity & revision", "Time zone", "IANA zone", "Once per well",
         "fallback time zone when the rig profile has none"),
    _prg("prg:datum", "Depth datum", "depth_reference.datum", "Depth reference & milestones", "Datum (RKB / DF / GL / MSL)", "—", "Once per well; when the rig/datum changes",
         "labels all MD/TVD; survey TVD and ECD-at-TVD are below this datum", "Required before activation"),
    _prg("prg:datum_elev", "Datum elevation", "depth_reference.datum_elevation_m", "Depth reference & milestones", "Datum elevation", "m", "Once per well",
         "conversion to sea-level depths (reference)"),
    _prg("prg:sections", "Planned sections (MD from–to, hole size, planned casing size/ID/shoe)", "sections", "Depth sections", "MD from / MD to / Hole size / Casing", "m, in",
         "Once per well; each approved revision", "section-by-depth lookup for every page, planned casing until actual casing is entered, section targets",
         "MD from < MD to, no overlaps, hole ≥ casing"),
    _prg("prg:drill_ranges", "Planned WOB / RPM / flow / SPP ranges per section", "sections[].wob|rpm|discharge|spp", "Depth sections", "WOB / RPM / Discharge / SPP (min, max, unit)",
         "t|klbf|kN, rpm, gpm|lpm|m³/min|bbl/min, psi|bar|kPa|MPa", "Once per well; each approved revision",
         "planned-vs-actual, stand-sheet parameter adherence, Drilling Performance operating envelope", "Unit required for every value; min ≤ max"),
    _prg("prg:mud_ranges", "Planned mud properties per section", "sections[].mud", "Depth sections", "Mud weight / PV / YP / gels …", "sp.gr|ppg|kg/m³, cP, lb/100ft²",
         "Once per well; each approved revision", "Wellbore › mud vs plan"),
    _prg("prg:formations", "Formation tops & planned PP/FG", "formations", "Formations (planned)", "Top MD / PP / FG", "m, sg", "Once per well; each revision",
         "planned mud-weight window when no approved PP/FG record exists, offset similarity by formation"),
    _prg("prg:deviation", "Planned deviation (survey plan)", "deviation_plan", "Planned deviation (survey plan)", "MD / Inc / Azi / TVD", "m, °", "Once per well; each revision",
         "planned TVD until surveys exist, surveys-vs-plan"),
    _prg("prg:milestones", "Planned depth-vs-days (day zero + milestones)", "milestones", "Depth reference & milestones", "Day zero / milestone day & MD", "date, days, m",
         "Once per well; each revision", "Rig Performance planned curve, days ahead/behind"),

    # ---------------------------------------------------------------- B. well management records (actual)
    _rec("rec:wellbore", "Wellbore / sidetrack", "wellbore", "wellbore_id", "Wellbore / sidetrack", "Wellbore ID, name, status, parent, KOP, VS azimuth", "—, m, °",
         "Once per wellbore; at sidetrack", "vertical-section azimuth for surveys; wellbore identity in Well management", typ="config",
         validation="ID + name; status planned/actual; sidetrack needs parent + kick-off MD; VS azimuth 0–<360"),
    _rec("rec:casing", "Installed casing / liner (actual)", "casing", "id_in", "Casing / liner (installed)", "OD, ID, top MD, shoe MD (MD field), landed time", "in, m",
         "When each string is landed", "hydraulics annulus (cased part), cuttings transport, T&D cased friction, trip benchmark split at shoe",
         typ="manual", validation="ID < OD, top < shoe, fits inside previous string, shoe below previous shoe", check=("rec_installed_casing",)),
    _rec("rec:bit", "Bit run: bit size, type, IADC code, serial", "equipment", "bit_size_in", "Bit / BHA / pumps", "Bit run no. / Bit size / Bit type / IADC / Serial", "in",
         "Each bit run (at run-in)", "hole size, MSE, DOC, bit runs, Bit Performance, annulus geometry", typ="config", validation="Bit size 3–36 in"),
    _rec("rec:tfa", "Nozzle TFA", "equipment", "tfa_in2", "Bit / BHA / pumps", "Nozzle TFA", "in²", "Each bit run / nozzle change",
         "bit pressure loss, HSI, jet velocity, modelled SPP, SPP-vs-model check", typ="config", validation="> 0"),
    _rec("rec:string", "Drill pipe OD/ID, BHA OD/ID and length (or component list)", "equipment", "dp_od_in", "Bit / BHA / pumps",
         "Drill pipe OD/ID, Collar OD/ID, BHA length or String components", "in, m", "Each BHA change",
         "hydraulics, ECD, cuttings transport, T&D, trip-sheet displacement", typ="config", validation="ID < OD; component OD ≤ bit size; lengths > 0"),
    _rec("rec:dull", "Dull grade at pull-out", "equipment", "dull_grade", "Bit / BHA / pumps", "IADC dull grade (new record, same bit run no.)", "IADC 8-field",
         "At each pull-out", "ends the bit run; Bit Performance dull grading", validation="I-O-DC-L-B-G-OC-RP, I/O 0–8"),
    _rec("rec:survey", "Directional surveys", "survey", "inc", "Surveys", "MD / Inclination / Azimuth / North reference / Source / Revision", "m, °",
         "After each accepted survey (or CSV import)", "TVD (min. curvature) for ECD, T&D trajectory, DLS, VS, surveys vs plan",
         validation="Inc 0–180, Azi 0–<360, one north reference; same MD re-entered replaces the earlier station"),
    _rec("rec:mud_mw", "Mud density", "mud_check", "mud_weight_sg", "Mud checks", "Mud weight (sp.gr)", "sp.gr", "Each mud check (not retrospective)",
         "hydrostatic, ECD, buoyancy (T&D), overbalance, cuttings transport", validation="0.7–3.0 sg"),
    _rec("rec:mud_rheo", "Mud rheology (Fann 600/300/100/3 preferred, PV/YP fallback)", "mud_check", "fann_600", "Mud checks",
         "Fann 600/300/200/100/6/3 or PV/YP", "dial reading, cP, lb/100ft²", "Each mud check",
         "pipe & annulus pressure loss, ECD, slip velocity, cuttings concentration", validation="600>300>200>100>6>3", check=("rheology",)),
    _rec("rec:mud_temp", "Rheology test temperature & sample location", "mud_check", "temperature_c", "Mud checks", "Rheology test temperature / Sample location",
         "°C", "Each mud check", "recorded with the report (temperature correction of rheology is NOT implemented)"),
    _rec("rec:rig_eq", "Pumps: count, liner, stroke, efficiency", "rig_equipment", "liner_in", "Rig, pumps & surface lines", "Pump liner / stroke / volumetric efficiency",
         "in, %", "Initially; after liner change", "pump output vs flow meter (Health), flow from strokes", typ="config", validation="liner, stroke > 0; efficiency 1–100 %"),
    _rec("rec:surface", "Surface lines (standpipe, hose, gooseneck: length & ID)", "rig_equipment", "surface_lines", "Rig, pumps & surface lines", "Surface lines",
         "m, in", "Initially; after surface equipment changes", "surface pressure loss in modelled SPP", typ="config", validation="each line: length > 0, ID > 0"),
    _rec("rec:block", "Travelling block + top drive weight", "rig_equipment", "block_weight_t", "Rig, pumps & surface lines", "Travelling block + top drive weight",
         "t", "Initially; after block / top drive change", "T&D hook-load model, Health hook-load-in-slips check (Thresholds value takes precedence)", typ="config"),
    _rec("rec:ratings", "Equipment ratings (pump pressure, hook load, top drive torque)", "rig_equipment", "pump_rating_psi", "Rig, pumps & surface lines",
         "Pump pressure rating / Hook load rating / Top drive torque rating", "psi, t, kNm", "Initially", "shown as '≤ rating' in Predictive constraints only when no approved limit is set",
         typ="config"),
    _rec("rec:benchmark", "Approved performance benchmarks", "benchmark", "value", "Performance benchmarks", "Metric / Value / Applies to / Approval / Source",
         "s, m/hr", "When benchmarks are approved or revised", "ILT, connection & trip efficiency, stand-sheet and trip-sheet excess", typ="config",
         validation="approved only are applied; source required; value > 0", check=("benchmark",)),
    _rec("rec:npt", "NPT periods with reason", "event", "reason", "Events / NPT / transfers", "Category = NPT / NPT reason / Duration / Description", "s",
         "When NPT occurs", "NPT time, rig time base (NPT > ILT > activity)", check=("event", "NPT")),
    _rec("rec:transfer", "Tank transfers / mud builds", "event", "category", "Events / NPT / transfers", "Category = Tank transfer / Duration / Description", "s",
         "When a transfer or mud build happens", "excludes transfers from flowback envelopes, trip-sheet flags, volume indicator context", check=("event", "Tank transfer")),
    _rec("rec:ppfg", "Approved PP/FG profile", "ppfg", "points", "PP/FG profile", "points (MD, PP, FG) / Source / Approved by", "m, sg",
         "When an approved profile is issued", "mud-weight window, overbalance, ECD-to-FG margin, wellbore risk", validation="≥ 2 points, PP < FG"),
    _rec("rec:fit", "LOT / FIT result", "fit", "emw_sg", "LOT / FIT", "Test type / EMW (MD = shoe)", "sg, m", "After each test", "fracture limit at the shoe"),
    _rec("rec:psd", "Cuttings particle-size distribution", "psd", "bins", "Cuttings PSD", "size µm, % by mass", "µm, %", "When measured",
         "cuttings size for transport model (otherwise the Thresholds cuttings size)"),
    _rec("rec:calibration", "Sensor calibration records (incl. tank level/strapping, flow paddle, WOB/hook load)", "calibration", "tag", "Sensor calibrations",
         "Sensor tag / Result / Interval / Certificate", "days", "After each calibration on the rig", "Analytics Health › Sensor Health calibration status (due/overdue)",
         check=("rec", "calibration", "tag")),
    {"id": "off:wells", "label": "Offset wells (depth-indexed data)", "type": "manual", "source": "offset well import", "unit": "m, m/hr, t, rpm, gpm, psi, sg",
     "where": "Rig Analytics › Configure › Offset wells › Import offset well (CSV)", "when": "Before drilling; when new offsets are approved", "validation": "Header as template; MD increasing",
     "effective": "Stored per well", "check": ("offsets",), "used_by": "Predictive › Offset Comparison, benchmark ROP"},

    # ---------------------------------------------------------------- B. engineering configuration (Thresholds)
    {"id": "cfg:torque_unit", "label": "Torque unit of the TORQUE tag", "type": "config", "source": "config field `torque_unit`", "unit": "kNm | daNm | Nm | ft-lbf",
     "where": f"{TH} › Depth, ROP & MSE › Torque unit", "when": "Once (after checking the DAQ torque channel)", "validation": "one of kNm / Nm / ft-lbf",
     "effective": "Configuration revision", "check": ("cfg", "torque_unit", False), "used_by": "MSE, torque limit, T&D torque, torque predictions"},
    {"id": "cfg:units_verified", "label": "Engineering confirmation of WOB / RPM / torque / volume units", "type": "config", "source": "config field `unit_verification`",
     "unit": "—", "where": f"{DS} › Sensor unit verification", "when": "Once; after sensor or PLC scaling changes",
     "validation": "who verified, reference (calibration certificate / DAQ setup sheet), date", "effective": "Configuration revision",
     "check": ("verif",), "used_by": "turns 'unverified' inputs into 'available' in this readiness view and in Analytics Health"},
    {"id": "cfg:active_tanks", "label": "Active tank selection", "type": "config", "source": "config field `active_tanks`", "unit": "tanks",
     "where": f"{TH} › Mud volume › Active tanks", "when": "When the active system line-up changes", "validation": "at least one tank",
     "effective": "Configuration revision", "check": ("cfg", "active_tanks", False), "used_by": "active volume, gain/loss indicators, flowback"},
    {"id": "cfg:slips", "label": "Slips detection (slips 'in' codes or hook-load threshold)", "type": "config", "source": "config `slips_in_codes` / `slips_hookload_t`",
     "unit": "code / t", "where": f"{TH} › Connections › Slips 'in' codes / In slips when hook load below", "when": "Once per rig",
     "validation": "numbers", "effective": "Configuration revision", "check": ("cfg_any", ["slips_in_codes", "slips_hookload_t"]),
     "used_by": "connection phases, pre/post-connection benchmarks"},
    _cfg("stand_length_m", "Stand length", "Trips", "m", "Once per rig / pipe class", "trip stand detection, stand counts", default_ok=False),
    _cfg("connection_target_min", "Approved connection target (if no benchmark record)", "Connections", "min", "When approved", "ILT, connection efficiency"),
    _cfg("trip_rate_target_mph", "Approved trip rate target (if no benchmark record)", "Drillstring limits & torque/drag model", "m/hr", "When approved", "trip ILT, trip efficiency"),
    _cfg("ff_open", "Open-hole friction factor", "Drillstring limits & torque/drag model", "—", "Per section; after calibration against measured hook loads", "T&D model", "0.05–0.6"),
    _cfg("ff_cased", "Cased-hole friction factor", "Drillstring limits & torque/drag model", "—", "Per section", "T&D model (cased part)", "0.05–0.6"),
    _cfg("torque_limit_knm", "Approved torque limit", "Drillstring limits & torque/drag model", "kNm", "When approved / per string", "torque utilisation, constraints"),
    _cfg("trip_speed_limit_mps", "String speed limit (surge/swab)", "Drillstring limits & torque/drag model", "m/s", "Per section", "String Speed over-limit, trip checks"),
    _cfg("hookload_limit_t", "Approved hook-load limit", "Predictive: limits & cost inputs", "t", "When approved", "Predictive constraints"),
    _cfg("spp_limit_psi", "Approved SPP limit", "Predictive: limits & cost inputs", "psi", "When approved", "Predictive constraints"),
    _cfg("cuttings_ds_in", "Cuttings size", "Hole cleaning & wellbore limits", "in", "Per section (or from PSD record)", "slip velocity, cuttings concentration"),
    _cfg("cuttings_sg", "Cuttings density", "Hole cleaning & wellbore limits", "sg", "Per section", "slip velocity, cuttings concentration"),
    _cfg("av_min_mps", "Minimum annular velocity (approved)", "Hole cleaning & wellbore limits", "m/s", "Per section", "hole-cleaning status"),
    _cfg("cuttings_max_pct", "Maximum cuttings concentration (approved)", "Hole cleaning & wellbore limits", "%", "Per section", "hole-cleaning status"),
    _cfg("overbalance_min_sg", "Minimum overbalance (approved)", "Hole cleaning & wellbore limits", "sg", "Per section", "well-balance status"),
    _cfg("frac_margin_min_sg", "Minimum ECD-to-FG margin (approved)", "Hole cleaning & wellbore limits", "sg", "Per section", "well-balance status, ECD constraint"),
    _cfg("drag_max_t", "Maximum drag (approved)", "Hole cleaning & wellbore limits", "t", "Per section", "drag indicator level"),
    _cfg("spp_change_max_pct", "SPP change limit at steady flow", "Hole cleaning & wellbore limits", "%", "Per section", "pack-off indicator level"),
    _cfg("torque_change_max_pct", "Torque change limit while rotating", "Hole cleaning & wellbore limits", "%", "Per section", "pack-off / torque indicator level"),
    {"id": "cfg:flow_out_cal", "label": "Return-flow paddle calibration (paddle % → gpm) + certificate", "type": "config", "source": "config `flow_out_cal`, `flow_out_cal_ref`",
     "unit": "%, gpm", "where": f"{TH} › Wellbore: return-flow paddle calibration", "when": "After each paddle calibration",
     "validation": "≥ 2 increasing pairs", "effective": "Configuration revision", "check": ("cfg", "flow_out_cal", False), "used_by": "flow-in vs return-flow balance"},
    _cfg("flow_balance_tol_pct", "Flow-balance tolerance (approved)", "Wellbore: flow balance", "%", "Once", "flow-balance indicator level"),
    {"id": "cfg:section_targets", "label": "Section targets (per hole size)", "type": "config", "source": "config `section_targets`", "unit": "m/s, %, sg",
     "where": f"{TH} › Wellbore: section targets", "when": "Per section when approved", "validation": "hole size key + values", "effective": "Configuration revision",
     "check": ("cfg", "section_targets", False), "used_by": "per-section override of hole-cleaning / balance limits"},
    {"id": "cfg:risk_matrix", "label": "Wellbore risk matrix method", "type": "config", "source": "config `risk_matrix`", "unit": "score bands, consequence per risk",
     "where": f"{TH} › Wellbore: risk matrix method", "when": "Once (approved method)", "validation": "3 increasing bands; consequence per risk; reference",
     "effective": "Configuration revision", "check": ("cfg", "risk_matrix", False), "used_by": "Wellbore Risk matrix placement"},
    {"id": "cfg:dysf", "label": "Drilling-dysfunction thresholds (stick-slip, torque oscillation, surge, flow instability)", "type": "config",
     "source": "config `ssi_*`, `tqosc_*`, `surge_*`, `flowinst_*`", "unit": "—, %", "where": f"{TH} › Drilling dysfunction: approved thresholds",
     "when": "Once (approved)", "validation": "watch < alert", "effective": "Configuration revision", "check": ("cfg_any", ["ssi_watch", "tqosc_watch", "surge_watch", "flowinst_watch"]),
     "used_by": "dysfunction event levels"},
    _cfg("doc_min_mmrev", "Approved depth-of-cut window (min)", "Drilling dysfunction: processing", "mm/rev", "Per bit run", "DOC status"),
    {"id": "cfg:trip_pipe_fill", "label": "Pipe-fill assumption for trip sheets", "type": "config", "source": "config `trip_pipe_fill`", "unit": "open | closed",
     "where": f"{TH} › Trip sheet & pump-stop flowback › Pipe-fill assumption", "when": "Per trip type / float use", "validation": "open or closed",
     "effective": "Configuration revision", "check": ("cfg", "trip_pipe_fill", False), "used_by": "trip-sheet expected displacement and deviation"},
    _cfg("trip_dev_watch_m3", "Trip-sheet deviation watch volume", "Trip sheet & pump-stop flowback", "m³", "Once (approved)", "trip-sheet indicator"),
    _cfg("trip_dev_alert_m3", "Trip-sheet deviation alert volume", "Trip sheet & pump-stop flowback", "m³", "Once (approved)", "trip-sheet indicator"),
    _cfg("volume_change_m3", "Volume-change indicator threshold", "Mud volume", "m³", "Once (approved)", "gain/loss volume indicator", default_ok=False),
    _cfg("cost_per_day", "Spread cost per day (scenario only)", "Predictive: limits & cost inputs", "currency/day", "When known", "Predictive cost scenario"),
]

CALCULATED: List[Dict[str, Any]] = [
    {"name": "Operation state (drilling rotary/slide, connection, trip, reaming, circulating)", "page": "all pages", "from": "bit depth, hole depth, WOB, RPM, SPM/flow, SPP + state thresholds"},
    {"name": "Footage & on-bottom ROP", "page": "Overview, Performance", "from": "validated hole-depth increases ÷ drilling time"},
    {"name": "Connection time and phases", "page": "Drillstring › Connection, Rig Performance › Connections", "from": "state sequence; phases need slips detection"},
    {"name": "Trip speed, stand cycles, trip time", "page": "Drillstring › Trip, Rig Performance › Trips", "from": "bit depth / block position"},
    {"name": "ILT, connection & trip efficiency, rig time base", "page": "Overview ribbon, Rig Performance", "from": "durations vs approved benchmarks; NPT records"},
    {"name": "MSE, depth of cut", "page": "Performance", "from": "WOB, RPM, torque (unit set), bit size, ROP"},
    {"name": "TVD, N/S, E/W, DLS, vertical section", "page": "Well management, Wellbore", "from": "surveys (minimum curvature)"},
    {"name": "Hydraulics: pressure losses, ECD, AV, HSI, modelled SPP", "page": "Wellbore › Hydraulics / Well Balance", "from": "mud, string, casing, hole size, flow, TVD, surface lines"},
    {"name": "Slip velocity, cuttings concentration, transport ratio", "page": "Wellbore › Hole Cleaning", "from": "rheology, cuttings size/density, AV, ROP"},
    {"name": "Torque & drag (pick-up, slack-off, ROB hook load, surface torque)", "page": "Drillstring › Torque & Drag", "from": "string, trajectory, mud, friction factors, block weight"},
    {"name": "Trip-sheet expected displacement and deviation", "page": "Drillstring › Trip (View trip sheet)", "from": "string OD/ID, pipe-fill assumption, trip tank"},
    {"name": "Flowback envelope and outside-envelope indicator", "page": "Wellbore › Hole Cleaning (Pump-stop flowback)", "from": "active tanks, flow in/out, ≥ 5 comparable events"},
    {"name": "Indicator levels and scores (not probabilities)", "page": "Wellbore Risk, Predictive, Overview index", "from": "measured indicators vs approved limits"},
    {"name": "Anomalies (robust z)", "page": "Predictive › Anomaly Detection", "from": "same-operation baseline of each signal"},
    {"name": "Data confidence, sensor health", "page": "Health", "from": "sample counts, staleness, spikes, calibration records"},
]

NOT_IMPLEMENTED: List[Dict[str, str]] = [
    {"item": "Rheology temperature/pressure correction", "detail": "Test temperature is recorded but rheology is used as measured; no downhole temperature model."},
    {"item": "Measured downhole data (PWD/APWD, downhole WOB/torque, vibration)", "detail": "No tags mapped; measured APL, downhole vibration, bit bounce and whirl are not evaluated."},
    {"item": "Caliper / actual open-hole diameter", "detail": "Open hole is taken as the bit size; washout is not modelled."},
    {"item": "Cuttings-bed height (inclined holes)", "detail": "Needs an approved bed model and calibration."},
    {"item": "Friction-factor calibration", "detail": "Friction factors are entered; automatic back-calculation from hook loads is not implemented. T&D model agreement is shown in Health."},
    {"item": "Validated predictive models (stuck pipe, losses, kicks, optimisation)", "detail": "Scores are rule-based indicator levels, not probabilities. Validation needs labelled historical events (NPT records with outcomes)."},
    {"item": "High-rate (≥ 1 Hz) dysfunction analysis on real data", "detail": "Needs torque/RPM/SPP/flow sampled at ≤ 1 s in the historian (currently set by the collector interval)."},
    {"item": "Rig activity code use", "detail": "The ACTIVITY tag is collected but not interpreted; the application classifies operations itself."},
    {"item": "Formation strength (CCS) for mechanical efficiency", "detail": "No rock-strength input or method."},
]

# feature -> (page, subpage, feature, required ids, optional ids, blocked text)
FEATURES = [
    ("Overview", "—", "Parameter strip, current rig state, time in state", ["tag:depth", "tag:bit_depth"], ["tag:wob", "tag:rpm", "tag:spp", "tag:flow_in", "tag:spm", "tag:hookload", "tag:torque", "cfg:slips"], "state and strip values"),
    ("Overview", "—", "Drilling Intelligence Index rows", ["tag:depth", "tag:bit_depth", "tag:wob"], ["rec:mud_mw", "rec:mud_rheo", "rec:string", "cfg:torque_limit_knm", "cfg:av_min_mps", "cfg:overbalance_min_sg"], "index rows show 'n/a' with the missing input"),
    ("Overview", "—", "Last 2 h ribbon: ILT, connection/trip efficiency", ["tag:depth", "tag:bit_depth"], ["rec:benchmark", "cfg:connection_target_min", "rec:npt"], "efficiencies and ILT (shown n/a)"),
    ("Drilling Performance", "Overview", "Footage, on-bottom ROP, ROP vs depth", ["tag:depth", "tag:bit_depth", "tag:wob"], ["tag:rop", "prg:sections"], "ROP and footage"),
    ("Drilling Performance", "Overview / Optimization", "MSE and depth of cut", ["tag:wob", "tag:rpm", "tag:torque", "cfg:torque_unit", "rec:bit"], ["cfg:units_verified", "cfg:doc_min_mmrev"], "MSE, DOC, MSE-based scores"),
    ("Drilling Performance", "Optimization", "Operating envelope and parameter associations", ["tag:wob", "tag:rpm", "tag:flow_in", "rec:bit"], ["prg:drill_ranges", "cfg:torque_limit_knm"], "optimisation map / sensitivity"),
    ("Drilling Performance", "Bit Performance", "Bit runs, footage/ROP per run, dull grades", ["rec:bit", "tag:depth"], ["rec:dull"], "bit-run table"),
    ("Drilling Performance", "Drilling Dysfunction", "Stick-slip, torque oscillation, surge, flow instability", ["tag:rpm", "tag:torque", "tag:spp", "tag:flow_in", "cfg:torque_unit", "cfg:dysf"], ["cfg:units_verified"], "dysfunction levels (and needs ≤ 1 s data)"),
    ("Wellbore Intelligence", "Overview", "Section, planned vs actual", ["tag:depth", "prg:sections"], ["prg:drill_ranges", "prg:mud_ranges", "rec:survey"], "section lookup and plan comparison"),
    ("Wellbore Intelligence", "Well Balance", "Hydrostatic, ECD, overbalance, FG margin", ["rec:mud_mw", "rec:mud_rheo", "rec:string", "rec:bit", "tag:flow_in"], ["rec:survey", "rec:casing", "rec:ppfg", "rec:fit", "prg:formations", "cfg:overbalance_min_sg", "cfg:frac_margin_min_sg"], "ECD and well-balance status"),
    ("Wellbore Intelligence", "Well Balance", "Flow in vs return flow balance", ["tag:flow_in", "tag:flow_out_pct", "cfg:flow_out_cal"], ["cfg:flow_balance_tol_pct"], "flow balance (paddle % shown separately)"),
    ("Wellbore Intelligence", "Hole Cleaning", "Annular velocity, slip velocity, cuttings concentration", ["rec:mud_mw", "rec:mud_rheo", "rec:string", "rec:bit", "tag:flow_in", "cfg:cuttings_ds_in", "cfg:cuttings_sg"], ["rec:psd", "rec:casing", "cfg:av_min_mps", "cfg:cuttings_max_pct"], "cuttings transport"),
    ("Wellbore Intelligence", "Hole Cleaning", "Pump-stop flowback comparison", ["tag:flow_in", "cfg:active_tanks", "tag:tank1"], ["tag:flow_out_pct", "rec:transfer"], "flowback events/envelope"),
    ("Wellbore Intelligence", "Hydraulics", "Pressure-loss distribution, modelled vs measured SPP", ["rec:mud_mw", "rec:mud_rheo", "rec:string", "rec:tfa", "tag:flow_in", "tag:spp"], ["rec:surface", "rec:casing"], "modelled SPP, bit loss, HSI"),
    ("Wellbore Intelligence", "Wellbore Risk", "Indicator levels and risk matrix", ["tag:spp", "tag:torque", "tag:hookload"], ["cfg:risk_matrix", "cfg:spp_change_max_pct", "cfg:torque_change_max_pct", "cfg:drag_max_t", "cfg:section_targets"], "risk levels (no level without approved limits)"),
    ("Drillstring", "Connection", "Connection times and phases", ["tag:depth", "tag:bit_depth", "tag:wob"], ["cfg:slips", "tag:slips", "tag:hookload", "rec:benchmark"], "connections (phases need slips detection)"),
    ("Drillstring", "Trip", "Trip speed, stands, trip sheet", ["tag:bit_depth", "tag:trip_tank", "rec:string", "cfg:trip_pipe_fill"], ["tag:block", "cfg:stand_length_m", "cfg:trip_dev_watch_m3", "cfg:trip_dev_alert_m3", "rec:transfer", "rec:benchmark"], "trip-sheet deviation"),
    ("Drillstring", "Torque & Drag", "Pick-up / slack-off / ROB model vs measured", ["rec:string", "rec:mud_mw", "cfg:ff_open", "cfg:torque_unit", "tag:hookload"], ["rec:survey", "rec:casing", "cfg:ff_cased", "rec:block", "cfg:torque_limit_knm"], "T&D model"),
    ("Drillstring", "BHA / Drillstring", "String geometry and components", ["rec:string"], ["rec:bit", "rec:tfa"], "string table"),
    ("Drillstring", "String Speed", "Block / string speed vs limit", ["tag:block"], ["tag:bit_depth", "cfg:trip_speed_limit_mps"], "string speed"),
    ("Rig Performance", "Today / Shift", "Time breakdown, KPIs, depth vs days", ["tag:depth", "tag:bit_depth", "rig:timezone"], ["rig:shifts", "prg:milestones", "rec:npt", "rec:benchmark"], "rig-time windows (shift view needs shifts)"),
    ("Rig Performance", "Connections / Trips", "Connection & trip efficiency, ILT, stand sheet", ["tag:depth", "tag:bit_depth", "rec:benchmark"], ["cfg:connection_target_min", "cfg:trip_rate_target_mph", "cfg:slips", "prg:drill_ranges", "rec:casing"], "ILT and excess times"),
    ("Rig Performance", "ILT / NPT", "NPT time and reasons", ["rec:npt"], [], "NPT (never inferred from data)"),
    ("Predictive", "Risk Forecast", "Rule-based risk indicators and trend extrapolation", ["tag:depth", "tag:bit_depth", "tag:spp", "tag:hookload"], ["tag:torque", "cfg:torque_unit", "rec:mud_mw", "rec:string"], "risk indicator rows"),
    ("Predictive", "Optimization", "Benchmark ROP, constraints, scenario", ["tag:wob", "tag:rpm", "tag:flow_in"], ["off:wells", "cfg:hookload_limit_t", "cfg:spp_limit_psi", "cfg:torque_limit_knm", "rec:ratings", "cfg:cost_per_day"], "constraints show 'No limit set'"),
    ("Predictive", "Offset Comparison", "Offset similarity and benchmark", ["off:wells"], ["prg:formations", "rec:bit", "rec:mud_mw"], "offset comparison"),
    ("Predictive", "Anomaly Detection", "Robust-z anomalies per operation", ["tag:depth", "tag:bit_depth"], ["tag:spp", "tag:torque", "tag:hookload", "tag:flow_in"], "anomalies"),
    ("Analytics Health", "Data Confidence / Sensor Health", "Freshness, gaps, spikes, calibration status", [], ["rec:calibration", "cfg:units_verified"], "calibration status 'No record'"),
    ("Analytics Health", "Analytics Accuracy", "Flow meter vs pump strokes, block weight, SPP vs model, T&D vs ROB", ["tag:flow_in", "rec:rig_eq"], ["rec:block", "rec:tfa", "cfg:ff_open"], "the affected comparison"),
    ("Reports", "Predefined / Custom", "Shift and daily reports", ["tag:depth", "rig:timezone"], ["rig:shifts", "rec:npt"], "report windows in rig time"),
    ("Well Management", "—", "Survey table, casing check, readiness", ["rec:survey"], ["rec:wellbore", "rec:casing", "prg:datum"], "survey calculations"),
]

ENTER_FIRST = ["well:active", "rig:timezone", "prg:datum", "prg:sections", "rec:bit", "rec:string", "rec:tfa", "rec:mud_mw", "rec:mud_rheo",
               "rec:survey", "rec:rig_eq", "cfg:torque_unit", "cfg:active_tanks", "cfg:slips", "cfg:trip_pipe_fill"]

BY_ID = {i["id"]: i for i in INPUTS}


def _status_one(spec: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    chk = spec["check"]
    kind = chk[0]
    st, detail = "missing", ""
    if kind == "tag":
        t = (ctx.get("tags") or {}).get(chk[1]) or {}
        if not t.get("mapped"):
            st, detail = "unmapped", "no Modbus register mapped to this role"
        elif not t.get("has_data"):
            st, detail = "missing", f"mapped ({', '.join(t.get('names') or [])}) but no samples in the last {ctx.get('window_label', '7 days')}"
        elif not t.get("verified"):
            st, detail = "unverified", "receiving; unit/scaling not engineering-confirmed"
        else:
            st, detail = "available", "receiving"
        if t.get("last_t"):
            detail += f"; last sample {t['last_iso']}"
    elif kind == "cfg":
        key, default_ok = chk[1], chk[2]
        v = (ctx.get("cfg") or {}).get(key)
        saved = key in (ctx.get("saved_cfg") or {})
        empty = v is None or v == {} or v == [] or v == ""
        if empty:
            st, detail = "missing", "not set"
        elif not saved and not default_ok and key in (ctx.get("defaults") or {}) and ctx["defaults"][key] is not None:
            st, detail = "unverified", f"factory default {v} in use - confirm and save"
        else:
            st, detail = "available", f"{v}" if not isinstance(v, (dict, list)) or len(str(v)) < 60 else "set"
        if key == "torque_unit" and v:
            st = "available"
    elif kind == "cfg_any":
        vals = [(k, (ctx.get("cfg") or {}).get(k)) for k in chk[1]]
        got = [k for k, v in vals if v not in (None, [], {}, "")]
        st, detail = ("available", "set: " + ", ".join(got)) if got else ("missing", "none set")
    elif kind == "verif":
        unv = ctx.get("unverified_tags") or []
        st, detail = ("available", "all used tags confirmed") if not unv else ("missing", "not confirmed: " + ", ".join(unv))
    elif kind in ("rec", "rec_installed_casing", "rheology", "benchmark", "event"):
        recs = ctx.get("records") or []
        if kind == "rec":
            k, f = chk[1], chk[2]
            hit = [r for r in recs if r["kind"] == k and (not f or (r.get("payload") or {}).get(f) not in (None, "", []))]
        elif kind == "rec_installed_casing":
            hit = [r for r in recs if r["kind"] == "casing" and (r.get("payload") or {}).get("status", "installed") == "installed"]
        elif kind == "rheology":
            hit = [r for r in recs if r["kind"] == "mud_check" and (((r.get("payload") or {}).get("fann_600") and (r.get("payload") or {}).get("fann_300"))
                                                                  or ((r.get("payload") or {}).get("pv_cp") is not None and (r.get("payload") or {}).get("yp_lb100ft2") is not None))]
        elif kind == "benchmark":
            hit = [r for r in recs if r["kind"] == "benchmark" and (r.get("payload") or {}).get("approval") == "approved"]
        else:
            hit = [r for r in recs if r["kind"] == "event" and (r.get("payload") or {}).get("category") == chk[1]]
        if hit:
            last = max(hit, key=lambda r: r.get("event_time") or 0)
            st, detail = "available", f"{len(hit)} record(s); latest {ctx['iso'](last.get('event_time'))}"
            if kind == "rec" and chk[1] in ("equipment",) and chk[2] in ("bit_size_in", "dp_od_in", "tfa_in2") and ctx.get("active_bit") is None:
                st, detail = "missing", "no bit/BHA currently in the hole (last run ended with a dull grade)"
        else:
            st, detail = "missing", "no record"
            if kind == "benchmark" and any(r["kind"] == "benchmark" for r in recs):
                detail = "only draft benchmarks (not applied)"
    elif kind == "prg":
        p = ctx.get("programme")
        if not p:
            st, detail = "missing", "no active well programme"
        else:
            path = chk[1]
            if path == "sections":
                ok = [s for s in p.get("sections") or [] if s.get("md_from") is not None and s.get("md_to") is not None]
                st, detail = ("available", f"{len(ok)} section(s)") if ok else ("missing", "no sections with MD from/to")
            elif path.startswith("sections[]."):
                keys = path.split(".", 1)[1].split("|")
                n = sum(1 for s in p.get("sections") or [] for k in keys if isinstance(s.get(k), dict) and (s[k].get("min") is not None or s[k].get("max") is not None))
                if path.endswith("mud"):
                    n = sum(1 for s in p.get("sections") or [] for v in (s.get("mud") or {}).values() if isinstance(v, dict) and (v.get("min") is not None or v.get("max") is not None))
                st, detail = ("available", f"{n} range value(s)") if n else ("missing", "no planned ranges with values")
            elif path in ("formations", "deviation_plan"):
                n = len(p.get(path) or [])
                st, detail = ("available", f"{n} row(s)") if n else ("missing", "empty")
            elif path == "milestones":
                m = p.get("milestones") or {}
                ok = m.get("day_zero_date") and m.get("items")
                st, detail = ("available", f"day zero {m.get('day_zero_date')}, {len(m.get('items') or [])} milestone(s)") if ok else ("missing", "day zero and/or milestones missing")
            else:
                a, b = path.split(".")
                v = (p.get(a) or {}).get(b)
                st, detail = ("available", str(v)) if v not in (None, "") else ("missing", "blank")
    elif kind == "rig":
        prof = ctx.get("rig_profile") or {}
        v = prof.get(chk[1])
        if chk[1] == "shifts":
            v = [s for s in (v or []) if s.get("start")]
        st, detail = ("available", str(v) if not isinstance(v, list) else ", ".join(s["start"] for s in v)) if v else ("missing", "not set")
    elif kind == "well":
        w = ctx.get("well")
        st, detail = ("available", w) if w else ("missing", "no active well")
    elif kind == "offsets":
        n = ctx.get("offsets_n") or 0
        st, detail = ("available", f"{n} offset well(s)") if n else ("missing", "none imported")
    return {"status": st, "detail": detail}


def evaluate(ctx: Dict[str, Any]) -> Dict[str, Any]:
    inputs = []
    for spec in INPUTS:
        s = _status_one(spec, ctx)
        row = {k: v for k, v in spec.items() if k != "check"}
        row.update(s)
        row["type_label"] = TYPE_LABEL[spec["type"]]
        inputs.append(row)
    st = {i["id"]: i for i in inputs}
    feats = []
    for page, sub, feature, req, opt, blocked in FEATURES:
        rq = [{"id": x, "label": st[x]["label"], "status": st[x]["status"]} for x in req]
        op = [{"id": x, "label": st[x]["label"], "status": st[x]["status"]} for x in opt]
        hard = [x for x in rq if x["status"] in ("missing", "unmapped")]
        soft = [x for x in rq if x["status"] == "unverified"]
        if hard:
            status = "Blocked"
        elif soft:
            status = "Enabled — unverified inputs"
        elif any(x["status"] in ("missing", "unmapped") for x in op):
            status = "Enabled — partial"
        else:
            status = "Enabled"
        feats.append({"page": page, "subpage": sub, "feature": feature, "required": rq, "optional": op, "status": status,
                      "missing_required": [x["label"] for x in hard], "unverified_required": [x["label"] for x in soft],
                      "missing_optional": [x["label"] for x in op if x["status"] in ("missing", "unmapped")], "blocked_if_missing": blocked})
    first = [{"id": i, "label": st[i]["label"], "status": st[i]["status"], "where": st[i]["where"], "when": st[i]["when"], "detail": st[i]["detail"]}
             for i in ENTER_FIRST]
    groups = {"A_automatic": [i for i in inputs if i["type"] == "auto"],
              "B_manual": [i for i in inputs if i["type"] in ("manual", "config")],
              "C_calculated": CALCULATED, "D_not_implemented": NOT_IMPLEMENTED}
    counts = {}
    for i in inputs:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    return {"inputs": inputs, "features": feats, "enter_first": first, "groups": groups, "counts": counts}


def used_tag_keys() -> List[str]:
    return [i["check"][1] for i in INPUTS if i["check"][0] == "tag"]


def blank(v: Optional[Any]) -> bool:
    return v in (None, "", [], {})
