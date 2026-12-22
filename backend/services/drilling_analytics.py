"""Drilling analytics calculations (pure Python, read-only).

Input is a time-ordered list of samples using canonical keys (see SIGNALS). Values are
None when missing. A numeric 0.0 is a valid reading and is never treated as missing.

Nothing in this module talks to a PLC, the database or the network. All thresholds come
from the merged configuration (DEFAULT_CONFIG + saved rig configuration).
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# canonical key -> (label, unit, kind)
SIGNALS: Dict[str, Tuple[str, str, str]] = {
    "depth": ("Hole depth", "m", "analog"),
    "bit_depth": ("Bit depth", "m", "analog"),
    "rop": ("ROP (sensor)", "m/hr", "analog"),
    "wob": ("WOB", "t", "analog"),
    "rpm": ("RPM", "rpm", "analog"),
    "torque": ("Torque", "raw", "analog"),
    "hookload": ("Hook load", "t", "analog"),
    "block": ("Block position", "m", "analog"),
    "spp": ("Standpipe pressure", "psi", "analog"),
    "flow_in": ("Flow in", "gpm", "analog"),
    "flow_out_pct": ("Flow out", "%", "analog"),
    "spm1": ("Pump 1", "spm", "analog"),
    "spm2": ("Pump 2", "spm", "analog"),
    "spm": ("Total SPM", "spm", "analog"),
    "total_vol": ("Reported total volume", "m3", "analog"),
    "gain_loss": ("Gain/Loss (unverified)", "raw", "analog"),
    "tank1": ("Tank 1", "m3", "analog"),
    "tank2": ("Tank 2", "m3", "analog"),
    "tank3": ("Tank 3", "m3", "analog"),
    "trip_tank": ("Trip tank", "m3", "analog"),
    "activity": ("Rig activity code", "code", "state"),
    "slips": ("Slips status code", "code", "state"),
}

DEFAULT_CONFIG: Dict[str, Any] = {
    # state detection (hysteresis: *_on to enter, *_off to leave)
    "on_bottom_enter_m": 0.5,
    "on_bottom_exit_m": 1.5,
    "bit_below_hole_tol_m": 0.5,  # bit deeper than hole depth by more than this = invalid depth pair (state Unknown)
    "rpm_on": 10.0, "rpm_off": 5.0,
    "spm_on": 10.0, "spm_off": 5.0,
    "flow_on": 50.0, "flow_off": 25.0,
    "spp_on": 300.0, "spp_off": 150.0,
    "wob_on": 1.0, "wob_off": 0.5,
    "bit_move_mpm": 3.0,          # bit speed above this (m/min) starts "moving"
    "bit_move_off_mpm": 1.5,      # ... and below this it stops (hysteresis)
    "state_hold_s": 5.0,          # a single missing reading keeps the last on/off state for up to this long
    "classify_lookback_s": 0.0,   # extra history classified before the window (set by the API) so edge events match across pages
    "kpi_min_classified_pct": 80.0,  # efficiency KPIs need at least this share of the window classified (not unknown / no data)
    "bit_stuck_s": 300.0,         # bit depth constant this long while the block moves and the string is out of slips = frozen bit depth
    "min_state_s": 20.0,          # shorter state runs are merged into neighbours
    "gap_s": 30.0,                # no samples for longer than this = data gap
    # connections
    "connection_min_s": 45.0,
    "connection_max_s": 2700.0,
    "connection_max_offbottom_m": 40.0,
    "connection_target_min": None,  # engineering target; never assumed
    "connection_circ_split_s": 300.0,  # leading circulation/reaming at least this long is not counted as connection time
    # trips
    "trip_offbottom_m": 60.0,
    "trip_min_s": 600.0,
    "stand_length_m": 28.0,
    "long_stationary_s": 1800.0,
    # depth / ROP validation
    "max_rop_mph": 250.0,
    "depth_reset_m": 1.0,
    "rop_bin_m": 1.0,
    # slips (phases are only reported when one of these is configured)
    "slips_in_codes": None,       # e.g. [0]
    "slips_hookload_t": None,     # hook load below this = in slips
    # mud
    "active_tanks": ["tank1", "tank2", "tank3"],
    "volume_window_min": 10.0,
    "volume_change_m3": 1.0,
    # MSE (disabled until both are set and torque units are confirmed)
    "bit_diameter_in": None,
    "torque_unit": None,          # "kNm" | "daNm" | "Nm" | "ft-lbf"
    # hole cleaning inputs (assumed cuttings size/density must be entered by the engineer)
    "cuttings_ds_in": None, "cuttings_sg": None,
    # approved limits for wellbore indicator levels (no level is shown without a limit)
    "frac_margin_min_sg": None, "overbalance_min_sg": None, "spp_change_max_pct": None,
    "torque_change_max_pct": None, "drag_max_t": None, "cuttings_max_pct": None, "av_min_mps": None,
    # drillstring: limits and torque & drag model inputs (never assumed)
    "torque_limit_knm": None, "trip_speed_limit_mps": None, "trip_speed_target_mps": None, "trip_rate_target_mph": None,
    # predictive (page 6): anomaly detection settings, extra limits and cost inputs (limits / costs never assumed)
    "anomaly_z_watch": 3.0, "anomaly_z_crit": 5.0, "anomaly_z_clear": 2.0, "anomaly_persist_s": 60.0, "anomaly_baseline_min": 30.0,
    "anomaly_guard_s": 90.0, "forecast_horizon_min": 60.0, "optimization_goal": None, "hookload_limit_t": None, "spp_limit_psi": None,
    "cost_per_day": None, "cost_currency": None, "fuel_l_per_day": None,
    # analytics health (page 7): data-quality rules and comparison tolerances
    "health_expected_interval_s": 0.5, "health_stale_s": 60.0, "health_stuck_s": 600.0, "health_spike_z": 8.0,
    "acc_tol_flow_pct": 5.0, "acc_tol_block_t": 2.0, "acc_tol_depth_m": 1.0, "acc_tol_rop_pct": 15.0, "acc_tol_spp_pct": 10.0, "acc_tol_td_pct": 10.0,
    "ff_open": None, "ff_cased": None, "block_weight_t": None,
    # wellbore intelligence (page 3): return-flow paddle calibration, flow-balance processing, section targets, risk matrix method
    "flow_out_cal": None,          # [[paddle %, gpm], ...] verified calibration table; None = paddle % only (not compared with flow in)
    "flow_out_cal_ref": None,      # calibration certificate / date / by
    "flow_balance_lag_s": 30.0, "flow_balance_steady_s": 120.0, "flow_balance_tol_pct": None,
    "section_targets": {},
    # drilling performance (page 2): dysfunction indicator processing and approved thresholds (thresholds never assumed)
    "dysf_window_s": 30.0, "dysf_max_interval_s": 1.0, "dysf_persist_windows": 2.0,
    "ssi_watch": None, "ssi_alert": None, "tqosc_watch": None, "tqosc_alert": None, "vib_watch": None, "vib_alert": None,
    "surge_watch": None, "surge_alert": None, "flowinst_watch": None, "flowinst_alert": None,
    "doc_min_mmrev": None, "doc_max_mmrev": None,
    # well management / sheets
    "vs_azimuth_deg": None,          # vertical-section azimuth (deg, same north reference as the surveys)
    "trip_pipe_fill": None,          # "open" (pipe fills / drains: steel displacement) | "closed" (float or wet: closed-end) - stated assumption for trip sheets
    "flowback_window_min": 10.0, "flowback_min_events": 5.0,
    "trip_dev_watch_m3": None, "trip_dev_alert_m3": None,   # trip-sheet cumulative deviation thresholds (m3) - never assumed
    "trip_tank_step_m3": 0.5,        # a trip-tank step larger than this within one sample is treated as a refill / transfer, not hole fill
    "unit_verification": {},      # {"wob": {"by", "reference", "date"}, ...} engineering confirmation of tag units / scaling
    "risk_matrix": None,           # {"likelihood_bands": [b1, b2, b3], "consequence": {"loss"|"influx"|"packoff"|"stuck": Low|Moderate|High|Critical}, "reference": str}
    # sensor plausibility warnings on Rig Analytics pages (off until approved values are entered; units as shown on the live pages)
    "warn_wob_over_hookload_t": None, "warn_wob_offbottom_t": None, "warn_wob_offbottom_m": None,
    "warn_return_zero_flow_lpm": None, "warn_return_zero_s": None,
    # operational alerts (Drilling Overview): approved thresholds - never assumed - and method settings
    "trip_speed_limit_out_mps": None, "trip_speed_limit_in_mps": None,
    "alert_spp_rise_pct": None, "alert_spp_fall_pct": None, "alert_spp_include_drilling": None,
    "alert_pit_change_m3": None, "alert_pit_window_min": None,
    "alert_overpull_t": None, "alert_overpull_crit_t": None, "alert_slackoff_t": None, "alert_slackoff_crit_t": None,
    "alert_fresh_s": 30.0, "alert_pump_steady_pct": 3.0, "alert_pump_steady_s": 120.0, "alert_spp_baseline_min": 10.0,
    "alert_settle_s": 120.0, "alert_baseline_stands": 5.0, "alert_accel_skip_s": 5.0, "alert_cooldown_s": 300.0,
    "alert_rules": {},            # {rule_id: {"enabled", "approved_by", "reference", "instruction", "escalate_after_s"}}
    # targets (engineering references; never invented)
    "targets": {},
}

OPERATION_LABELS = {
    "DRILLING_ROTARY": "Drilling (rotary)",
    "DRILLING_SLIDE": "Drilling (slide)",
    "DRILLING_UNKNOWN": "Drilling (rotary/slide unknown - no RPM)",
    "CONNECTION": "Connection",
    "TRIP_IN": "Trip in",
    "TRIP_OUT": "Trip out",
    "REAMING": "Reaming / washing",
    "CIRCULATING": "Circulating",
    "STATIONARY": "Stationary / other",
    "UNKNOWN": "Unknown",
}
DRILLING = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")


def merged_config(saved: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in DEFAULT_CONFIG.items()}
    for key, value in (saved or {}).items():
        if key not in DEFAULT_CONFIG:
            continue
        if key == "flow_out_cal":
            cfg[key] = _clean_cal(value)
        elif key == "section_targets":
            cfg[key] = _clean_section_targets(value)
        elif key == "risk_matrix":
            cfg[key] = _clean_risk_matrix(value)
        elif key == "unit_verification":
            cfg[key] = {k: {f: str(v.get(f) or "")[:120] for f in ("by", "reference", "date")} for k, v in (value or {}).items()
                        if isinstance(v, dict) and str(v.get("by") or "").strip() and str(v.get("reference") or "").strip()} if isinstance(value, dict) else {}
        elif key == "trip_pipe_fill":
            cfg[key] = value if value in ("open", "closed") else None
        elif key == "flow_out_cal_ref":
            cfg[key] = str(value).strip()[:120] or None if value is not None else None
        elif key == "alert_rules" and isinstance(value, dict):
            rules = {}
            for rid, rc in value.items():
                if isinstance(rc, dict):
                    esc = _num(rc.get("escalate_after_s"))
                    rules[str(rid)[:40]] = {"enabled": bool(rc.get("enabled")), "approved_by": str(rc.get("approved_by") or "")[:80] or None,
                                            "reference": str(rc.get("reference") or "")[:160] or None,
                                            "instruction": str(rc.get("instruction") or "")[:240] or None,
                                            "escalate_after_s": esc if esc and esc > 0 else None}
            cfg[key] = rules
        elif key == "targets" and isinstance(value, dict):
            cfg["targets"] = {k: v for k, v in value.items() if _num(v) is not None}
        elif value is None:
            cfg[key] = None if DEFAULT_CONFIG[key] is None else cfg[key]
        elif isinstance(DEFAULT_CONFIG[key], float) or (DEFAULT_CONFIG[key] is None and _num(value) is not None and key not in ("slips_in_codes", "torque_unit", "cost_currency", "optimization_goal", "trip_pipe_fill")):
            num = _num(value)
            if num is not None and num >= 0:
                cfg[key] = num
        elif key in ("active_tanks",) and isinstance(value, list):
            cfg[key] = [v for v in value if v in ("tank1", "tank2", "tank3", "trip_tank")]
        elif key == "slips_in_codes" and isinstance(value, list):
            codes = [_num(v) for v in value]
            cfg[key] = [c for c in codes if c is not None] or None
        elif key == "torque_unit" and value in ("kNm", "daNm", "Nm", "ft-lbf"):
            cfg[key] = value
        elif key in ("cost_currency", "optimization_goal") and isinstance(value, str):
            cfg[key] = value.strip()[:40] or None
    return cfg


def _clean_cal(value: Any) -> Optional[List[List[float]]]:
    """Paddle calibration: >= 2 points, paddle % 0-100 strictly increasing, flow non-negative and increasing."""
    if not isinstance(value, list):
        return None
    pts = []
    for p in value:
        if isinstance(p, (list, tuple)) and len(p) == 2 and _num(p[0]) is not None and _num(p[1]) is not None:
            pts.append([_num(p[0]), _num(p[1])])
    pts.sort()
    if len(pts) < 2 or any(not 0 <= a <= 100 or b < 0 for a, b in pts):
        return None
    if any(b[0] <= a[0] or b[1] < a[1] for a, b in zip(pts, pts[1:])):
        return None
    return pts


def _clean_section_targets(value: Any) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    if not isinstance(value, dict):
        return out
    for size, vals in value.items():
        if _num(size) is None or _num(size) <= 0 or not isinstance(vals, dict):
            continue
        clean = {k: _num(vals.get(k)) for k in ("av_min_mps", "cuttings_max_pct", "overbalance_min_sg", "frac_margin_min_sg")
                 if _num(vals.get(k)) is not None and _num(vals.get(k)) >= 0}
        if clean:
            out[str(round(_num(size), 3)).rstrip("0").rstrip(".")] = clean
    return out


def _clean_risk_matrix(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    bands = [_num(b) for b in value.get("likelihood_bands") or []]
    if len(bands) != 3 or any(b is None or not 0 < b < 100 for b in bands) or not bands[0] < bands[1] < bands[2]:
        return None
    cons = {k: v for k, v in (value.get("consequence") or {}).items() if k in ("loss", "influx", "packoff", "stuck") and v in ("Low", "Moderate", "High", "Critical")}
    if not cons:
        return None
    return {"likelihood_bands": bands, "consequence": cons, "reference": str(value.get("reference") or "").strip()[:120] or None}


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _median(values: Sequence[float]) -> Optional[float]:
    return statistics.median(values) if values else None


def _r(value: Optional[float], digits: int = 2) -> Optional[float]:
    return None if value is None else round(value, digits)


# --------------------------------------------------------------------------- gaps

def find_gaps(times: Sequence[float], gap_s: float, start: float, stop: float) -> List[Dict[str, float]]:
    """Intervals inside [start, stop] with no samples for longer than gap_s."""
    gaps = []
    prev = start
    for t in list(times) + [stop]:
        if t - prev > gap_s:
            gaps.append({"start": prev, "end": t, "duration_s": t - prev})
        prev = max(prev, t)
    return gaps


def _dt_list(times: Sequence[float], gap_s: float) -> List[float]:
    """Duration represented by each sample (time to next sample, 0 across a gap)."""
    out = []
    for i, t in enumerate(times):
        if i + 1 < len(times):
            dt = times[i + 1] - t
            out.append(dt if 0 < dt <= gap_s else 0.0)
        else:
            out.append(0.0)
    return out


# ------------------------------------------------------------- primitive states

class _Hyst:
    """On/off flag with hysteresis. Unknown input keeps the flag unknown."""

    def __init__(self, on: float, off: float, above: bool = True, hold_s: float = 0.0):
        self.on, self.off, self.above, self.state = on, off, above, None
        self.hold_s, self.last_t = hold_s, None

    def update(self, value: Optional[float], t: Optional[float] = None) -> Optional[bool]:
        if value is None:
            # a short dropout keeps the latched state (no flicker); a longer one makes it unknown
            if self.state is not None and t is not None and self.last_t is not None and t - self.last_t <= self.hold_s:
                return self.state
            self.state = None
            return None
        self.last_t = t
        if self.above:
            if self.state:
                self.state = value > self.off
            else:
                self.state = value >= self.on
        else:  # "below" flags (e.g. distance to bottom)
            if self.state:
                self.state = value < self.off
            else:
                self.state = value <= self.on
        return self.state


def _in_slips(row: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[bool]:
    """In slips from SLIPS_STAT codes (preferred) or the configured hook-load threshold; None when not configured / missing."""
    codes = cfg.get("slips_in_codes")
    if codes:
        v = row.get("slips")
        return None if v is None else any(abs(v - c) < 0.5 for c in codes)
    hl = cfg.get("slips_hookload_t")
    if hl is not None:
        return None if row.get("hookload") is None else row["hookload"] < hl
    return None


def _frozen_bit_depth(rows: List[Dict[str, Any]], slips: List[Optional[bool]], cfg: Dict[str, Any]) -> List[bool]:
    """Bit depth exactly constant for >= bit_stuck_s while the block keeps moving and the string is out of slips
    (needs slips status - otherwise nothing is flagged)."""
    n = len(rows)
    out = [False] * n
    lim = cfg.get("bit_stuck_s") or 300.0
    i = 0
    while i < n:
        b0 = rows[i].get("bit_depth")
        if b0 is None or slips[i] is not False:
            i += 1
            continue
        j, travel, prev_blk = i, 0.0, rows[i].get("block")
        while j + 1 < n and rows[j + 1].get("bit_depth") == b0 and slips[j + 1] is False and rows[j + 1]["t"] - rows[j]["t"] <= cfg["gap_s"]:
            j += 1
            blk = rows[j].get("block")
            if blk is not None and prev_blk is not None:
                travel += abs(blk - prev_blk)
            prev_blk = blk if blk is not None else prev_blk
        if rows[j]["t"] - rows[i]["t"] >= lim and travel >= 3.0:
            for k in range(i, j + 1):
                out[k] = True
        i = j + 1
    return out


def primitive_states(rows: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Per-sample physical state. Returns list of dicts with state + evidence flags."""
    times = [r["t"] for r in rows]
    hold = cfg.get("state_hold_s") or 0.0
    on_bottom = _Hyst(cfg["on_bottom_enter_m"], cfg["on_bottom_exit_m"], above=False, hold_s=hold)
    rot = _Hyst(cfg["rpm_on"], cfg["rpm_off"], hold_s=hold)
    spm = _Hyst(cfg["spm_on"], cfg["spm_off"], hold_s=hold)
    flow = _Hyst(cfg["flow_on"], cfg["flow_off"], hold_s=hold)
    spp = _Hyst(cfg["spp_on"], cfg["spp_off"], hold_s=hold)
    wob = _Hyst(cfg["wob_on"], cfg["wob_off"], hold_s=hold)
    mov = _Hyst(cfg["bit_move_mpm"] / 60.0, (cfg.get("bit_move_off_mpm") or cfg["bit_move_mpm"]) / 60.0, hold_s=hold)
    slips = [_in_slips(r, cfg) for r in rows]
    frozen = _frozen_bit_depth(rows, slips, cfg)
    out = []
    for i, row in enumerate(rows):
        t = times[i]
        depth, bit = row.get("depth"), (None if frozen[i] else row.get("bit_depth"))
        off_bottom = (depth - bit) if depth is not None and bit is not None else None
        below = off_bottom is not None and off_bottom < -(cfg.get("bit_below_hole_tol_m") or 0.5)
        ob = on_bottom.update(None if below else off_bottom, t)
        r = rot.update(row.get("rpm"), t)
        circ_flags = [f for f in (spm.update(row.get("spm"), t), flow.update(row.get("flow_in"), t), spp.update(row.get("spp"), t)) if f is not None]
        circ = any(circ_flags) if circ_flags else None
        w = wob.update(row.get("wob"), t)
        in_slips = slips[i]
        # bit velocity from neighbouring samples (m/s, + = moving down)
        vel = None
        j0, j1 = max(0, i - 1), min(len(rows) - 1, i + 1)
        if j1 > j0 and not frozen[i]:
            b0, b1 = rows[j0].get("bit_depth"), rows[j1].get("bit_depth")
            dt = times[j1] - times[j0]
            if b0 is not None and b1 is not None and 0 < dt <= 2 * cfg["gap_s"]:
                vel = (b1 - b0) / dt
        moving = mov.update(None if vel is None else abs(vel), t)
        if ob is None:
            state = "UNKNOWN"
        elif ob:
            if in_slips:
                # string set in the slips: whatever the WOB reading says, the bit is not drilling
                state = "CIRCULATING" if circ else "STATIONARY"
            elif w is None and circ is None:
                state = "UNKNOWN"
            elif w and circ is None:
                state = "UNKNOWN"     # WOB on bottom but no pump evidence (pump / flow / SPP missing): not called drilling
            elif w and circ:
                state = "DRILLING_ROTARY" if r else ("DRILLING_SLIDE" if r is False else "DRILLING_UNKNOWN")
            elif circ:
                state = "REAMING" if (r or moving) else "CIRCULATING"
            else:
                state = "STATIONARY" if not moving else "MOVING"
        else:
            if moving is None:
                state = "UNKNOWN"
            elif moving and (r or circ):
                state = "REAMING"
            elif moving:
                state = "MOVING"
            elif circ:
                state = "CIRCULATING"
            elif r:
                state = "REAMING"
            else:
                state = "STATIONARY"
        out.append({"state": state, "off_bottom": off_bottom, "vel": vel, "moving": moving,
                    "rotating": r, "circulating": circ, "wob_on": w, "bit_below_hole": below,
                    "in_slips": in_slips, "bit_depth_frozen": frozen[i]})
    return out


def _runs(times: Sequence[float], labels: Sequence[str], gap_s: float) -> List[Dict[str, Any]]:
    runs: List[Dict[str, Any]] = []
    for i, (t, label) in enumerate(zip(times, labels)):
        nxt = times[i + 1] if i + 1 < len(times) else t
        end = nxt if 0 < nxt - t <= gap_s else t
        if runs and runs[-1]["state"] == label and t - runs[-1]["end"] <= gap_s:
            runs[-1]["end"] = end
            runs[-1]["i1"] = i
        else:
            runs.append({"state": label, "start": t, "end": end, "i0": i, "i1": i})
    return runs


def smooth_labels(times: Sequence[float], labels: List[str], min_s: float, gap_s: float) -> List[str]:
    """Merge state runs shorter than min_s into the longer neighbour (noise suppression)."""
    labels = list(labels)
    for _ in range(3):
        runs = _runs(times, labels, gap_s)
        changed = False
        for k, run in enumerate(runs):
            if run["end"] - run["start"] >= min_s or run["state"] == "UNKNOWN" or len(runs) == 1:
                continue
            prev = runs[k - 1] if k > 0 else None
            nxt = runs[k + 1] if k + 1 < len(runs) else None
            cands = []
            if prev is not None and prev["state"] != "UNKNOWN" and run["start"] - prev["end"] <= gap_s:
                cands.append(prev)
            if nxt is not None and nxt["state"] != "UNKNOWN" and nxt["start"] - run["end"] <= gap_s:
                cands.append(nxt)
            if not cands:
                continue
            best = max(cands, key=lambda c: c["end"] - c["start"])
            for i in range(run["i0"], run["i1"] + 1):
                labels[i] = best["state"]
            changed = True
        if not changed:
            break
    return labels


# ------------------------------------------------------------ operation episodes

def classify_operations(rows: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Returns per-sample operation labels, connection and trip episodes."""
    times = [r["t"] for r in rows]
    prim = primitive_states(rows, cfg)
    labels = smooth_labels(times, [p["state"] for p in prim], cfg["min_state_s"], cfg["gap_s"])
    ops = list(labels)
    n = len(rows)
    connections: List[Dict[str, Any]] = []
    trips: List[Dict[str, Any]] = []
    provisional: Optional[Dict[str, Any]] = None
    excluded: List[Dict[str, Any]] = []   # off-bottom stretches between drilling that were NOT counted as connections, with the reason

    # split into drilling / non-drilling stretches
    i = 0
    stretches = []
    while i < n:
        drilling = labels[i] in DRILLING
        j = i
        while j + 1 < n and (labels[j + 1] in DRILLING) == drilling and times[j + 1] - times[j] <= cfg["gap_s"]:
            j += 1
        stretches.append((i, j, drilling))
        i = j + 1

    for k, (a, b, drilling) in enumerate(stretches):
        if drilling:
            continue
        t0 = times[a - 1] if a > 0 and times[a] - times[a - 1] <= cfg["gap_s"] else times[a]
        t1 = times[b + 1] if b + 1 < n and times[b + 1] - times[b] <= cfg["gap_s"] else times[b]
        dur = t1 - t0
        seg_labels = labels[a:b + 1]
        unknown_share = seg_labels.count("UNKNOWN") / max(1, len(seg_labels))
        offs = [p["off_bottom"] for p in prim[a:b + 1] if p["off_bottom"] is not None]
        max_off = max(offs) if offs else None
        bounded = (k > 0 and stretches[k - 1][2] and times[a] - times[a - 1] <= cfg["gap_s"]
                   and k + 1 < len(stretches) and stretches[k + 1][2] and times[b + 1] - times[b] <= cfg["gap_s"])
        if unknown_share > 0.5 or max_off is None:
            for x in range(a, b + 1):
                ops[x] = "UNKNOWN"
            if bounded:
                excluded.append({"start": t0, "end": t1, "duration_s": dur, "depth": rows[a].get("depth"), "kind": "excluded",
                                 "reason": "state unknown for most of the interval (missing / invalid bit depth or hole depth)"})
            continue
        near_bottom = max_off <= cfg["connection_max_offbottom_m"]
        live_edge = (not bounded and k > 0 and stretches[k - 1][2] and times[a] - times[a - 1] <= cfg["gap_s"] and b == n - 1)
        if live_edge and near_bottom and dur <= cfg["connection_max_s"] and labels[b] in ("STATIONARY", "MOVING"):
            # off bottom after drilling, pumps off, not rotating, still going at the end of the data: a connection in
            # progress. Shown as provisional; it is counted (and timed) only once drilling resumes.
            for x in range(a, b + 1):
                ops[x] = "CONNECTION" if labels[x] in ("STATIONARY", "MOVING") else labels[x]
            provisional = {"start": t0, "duration_s": dur, "depth": rows[a].get("depth"),
                           "evidence": f"Off bottom after drilling, bit within {cfg['connection_max_offbottom_m']:g} m of bottom, pumps off - in progress"}
            excluded.append({"start": t0, "end": t1, "duration_s": dur, "depth": rows[a].get("depth"), "kind": "in progress",
                             "reason": "connection still in progress at the end of the period - shown as provisional, counted when drilling resumes"})
            continue
        if near_bottom and dur >= cfg["connection_min_s"] and not bounded:
            edge = (a == 0 or b == n - 1)
            excluded.append({"start": t0, "end": t1, "duration_s": dur, "depth": rows[a].get("depth"), "kind": "incomplete",
                             "reason": "starts or ends at the edge of the selected period" if edge else "a data gap interrupts the drilling before or after it"})
        elif near_bottom and bounded and dur > cfg["connection_max_s"]:
            excluded.append({"start": t0, "end": t1, "duration_s": dur, "depth": rows[a].get("depth"), "kind": "excluded",
                             "reason": f"longer than the connection maximum ({cfg['connection_max_s'] / 60:g} min) - counted as other off-bottom time"})
        elif bounded and not near_bottom and max_off < cfg["trip_offbottom_m"]:
            excluded.append({"start": t0, "end": t1, "duration_s": dur, "depth": rows[a].get("depth"), "kind": "excluded",
                             "reason": f"bit lifted {max_off:.1f} m off bottom (> {cfg['connection_max_offbottom_m']:g} m connection limit) - reaming / back-reaming / wiper"})
        if bounded and max_off <= cfg["connection_max_offbottom_m"] and cfg["connection_min_s"] <= dur <= cfg["connection_max_s"]:
            # extended circulation / reaming before the connection (e.g. bottoms-up) is not connection time
            k = a
            while k <= b and labels[k] in ("CIRCULATING", "REAMING"):
                k += 1
            split = cfg.get("connection_circ_split_s") or 0
            a2 = a
            if a < k <= b and split and times[k] - t0 >= split and t1 - times[k] >= cfg["connection_min_s"]:
                for x in range(a, k):
                    ops[x] = labels[x]
                a2, t0 = k, times[k]
            for x in range(a2, b + 1):
                ops[x] = "CONNECTION"
            connections.append(_connection_detail(rows, prim, a2, b, t0, t1, cfg))
            continue
        if max_off >= cfg["trip_offbottom_m"] and dur >= cfg["trip_min_s"]:
            trips.extend(_label_trip(rows, prim, labels, ops, a, b, cfg))
            continue
        for x in range(a, b + 1):
            ops[x] = "STATIONARY" if labels[x] == "MOVING" else labels[x]
    for x in range(n):
        if ops[x] == "MOVING":
            ops[x] = "STATIONARY"
    return {"prim": prim, "ops": ops, "connections": connections, "trips": trips, "excluded": excluded, "provisional": provisional}


def _slips_flags(rows, a, b, cfg) -> Optional[List[Optional[bool]]]:
    codes = cfg.get("slips_in_codes")
    hl = cfg.get("slips_hookload_t")
    if codes:
        return [None if r.get("slips") is None else (r["slips"] in codes) for r in rows[a:b + 1]]
    if hl is not None:
        return [None if r.get("hookload") is None else r["hookload"] < hl for r in rows[a:b + 1]]
    return None


def _connection_detail(rows, prim, a, b, t0, t1, cfg) -> Dict[str, Any]:
    detail = {"start": t0, "end": t1, "duration_s": t1 - t0,
              "depth": rows[a].get("depth"), "phases": None,
              "evidence": "Off bottom between two drilling periods; bit stayed within "
                          f"{cfg['connection_max_offbottom_m']:g} m of bottom"}
    flags = _slips_flags(rows, a, b, cfg)
    if flags and any(flags):
        first = next(i for i, f in enumerate(flags) if f)
        last = len(flags) - 1 - next(i for i, f in enumerate(reversed(flags)) if f)
        s_in, s_out = rows[a + first]["t"], rows[a + last]["t"]
        detail["phases"] = {"bottom_to_slips_s": s_in - t0, "in_slips_s": s_out - s_in, "slips_to_bottom_s": t1 - s_out}
        detail["evidence"] += "; slips from " + ("SLIPS_STAT codes" if cfg.get("slips_in_codes") else "hook load threshold")
    return detail


def _label_trip(rows, prim, labels, ops, a, b, cfg) -> List[Dict[str, Any]]:
    """Split an off-bottom stretch at its shallowest point into trip-out and trip-in parts."""
    bits = [(i, rows[i]["bit_depth"]) for i in range(a, b + 1) if rows[i].get("bit_depth") is not None]
    if not bits:
        return []
    min_bit = min(p[1] for p in bits)
    near = [i for i, d in bits if d <= min_bit + 1.0]
    i_min, i_last = near[0], near[-1]   # trip out ends at the first arrival, trip in starts at the last departure
    parts = []
    start_bit, end_bit = bits[0][1], bits[-1][1]
    if start_bit - min_bit >= cfg["trip_offbottom_m"]:
        parts.append(("TRIP_OUT", a, i_min))
    if end_bit - min_bit >= cfg["trip_offbottom_m"]:
        parts.append(("TRIP_IN", max(i_last, i_min + 1) if parts else i_last, b))
    if not parts:  # moved off bottom and back without a clear direction
        net = end_bit - start_bit
        parts.append(("TRIP_IN" if net > 0 else "TRIP_OUT", a, b))
    result = []
    covered = set()
    for direction, p0, p1 in parts:
        if p1 < p0:
            continue
        for x in range(p0, p1 + 1):
            covered.add(x)
            lab = labels[x]
            ops[x] = lab if lab in ("CIRCULATING", "REAMING", "UNKNOWN") else direction
        # long stationary periods inside the trip are not trip time
        _mark_long_stationary(rows, prim, ops, p0, p1, cfg)
        result.append(_trip_detail(rows, prim, ops, direction, p0, p1, cfg))
    for x in range(a, b + 1):
        if x not in covered:
            ops[x] = "STATIONARY" if labels[x] == "MOVING" else labels[x]
    return result


def _mark_long_stationary(rows, prim, ops, p0, p1, cfg):
    x = p0
    while x <= p1:
        if prim[x]["moving"] is False:
            y = x
            while y + 1 <= p1 and prim[y + 1]["moving"] is False:
                y += 1
            if rows[y]["t"] - rows[x]["t"] >= cfg["long_stationary_s"]:
                for z in range(x, y + 1):
                    if ops[z] in ("TRIP_IN", "TRIP_OUT"):
                        ops[z] = "STATIONARY"
            x = y + 1
        else:
            x += 1


def _trip_detail(rows, prim, ops, direction, p0, p1, cfg) -> Dict[str, Any]:
    times = [rows[i]["t"] for i in range(p0, p1 + 1)]
    dts = _dt_list(times, cfg["gap_s"])
    moving_s = stationary_s = 0.0
    legs: List[Tuple[float, float, float]] = []  # (start_t, end_t, distance)
    leg_start = None
    leg_dist = 0.0
    for k, i in enumerate(range(p0, p1 + 1)):
        if ops[i] != direction:
            continue
        mv = prim[i]["moving"]
        if mv:
            moving_s += dts[k]
            if leg_start is None:
                leg_start, leg_dist = rows[i]["t"], 0.0
            if k + 1 < len(times) and dts[k] > 0:
                b0, b1 = rows[i].get("bit_depth"), rows[i + 1].get("bit_depth")
                if b0 is not None and b1 is not None:
                    leg_dist += abs(b1 - b0)
        else:
            if mv is False:
                stationary_s += dts[k]
            if leg_start is not None:
                legs.append((leg_start, rows[i]["t"], leg_dist))
                leg_start = None
    if leg_start is not None:
        legs.append((leg_start, rows[p1]["t"], leg_dist))
    stand_min = 0.6 * cfg["stand_length_m"]
    stand_legs = [leg for leg in legs if leg[2] >= stand_min]
    cycle = [stand_legs[k + 1][0] - stand_legs[k][0] for k in range(len(stand_legs) - 1)]
    b_start = next((rows[i]["bit_depth"] for i in range(p0, p1 + 1) if rows[i].get("bit_depth") is not None), None)
    b_end = next((rows[i]["bit_depth"] for i in range(p1, p0 - 1, -1) if rows[i].get("bit_depth") is not None), None)
    distance = abs(b_end - b_start) if b_start is not None and b_end is not None else None
    duration = rows[p1]["t"] - rows[p0]["t"]
    trip_time = moving_s + stationary_s
    moved = sum(leg[2] for leg in legs)
    other = {}
    for k, i in enumerate(range(p0, p1 + 1)):
        if ops[i] != direction:
            key = {"CIRCULATING": "circulating_s", "REAMING": "reaming_s", "STATIONARY": "long_stationary_s"}.get(ops[i], "other_s")
            other[key] = other.get(key, 0.0) + dts[k]
    return {
        "direction": direction, "start": rows[p0]["t"], "end": rows[p1]["t"], "duration_s": duration,
        "bit_start": _r(b_start), "bit_end": _r(b_end), "distance_m": _r(distance),
        "trip_speed_mph": _r(distance / (trip_time / 3600.0)) if distance and trip_time > 0 else None,
        "moving_speed_mpm": _r(moved / (moving_s / 60.0)) if moving_s > 0 else None,
        "moving_s": _r(moving_s, 0), "stationary_s": _r(stationary_s, 0),
        "stands": len(stand_legs) if stand_legs else None,
        "median_stand_cycle_s": _r(_median(cycle), 0) if cycle else None,
        "evidence": f"Bit more than {cfg['trip_offbottom_m']:g} m off bottom; direction from bit depth change",
        "breakdown_s": {"moving_s": _r(moving_s, 0), "stand_connections_s": _r(stationary_s, 0),
                        **{k: _r(v, 0) for k, v in other.items()}},
        "definitions": {"trip_speed_mph": "net bit-depth change ÷ (moving + short stationary time) - excludes circulation, reaming and long stationary periods",
                        "moving_speed_mpm": "distance moved ÷ moving time (pipe moving only)",
                        "stand_connections_s": "short stationary periods between moving legs (making / breaking stands)",
                        "long_stationary_s": f"stationary longer than {cfg['long_stationary_s']:g} s inside the trip - not trip time"},
    }


# ---------------------------------------------------------------- ROP / footage

def validated_footage(rows: List[Dict[str, Any]], ops: List[str], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Footage from the high-water mark of hole depth (shared by every page).

    * Footage = increase of the running maximum of hole depth; a depth that drops and comes back
      (noise, small corrections) is never counted twice.
    * A rise within one gap-free sample interval and no faster than max ROP is attributed to drilling
      (if the previous sample was drilling) or to other operations.
    * A rise across a data gap is reported as `gap_m` (not attributed, not in footage).
    * A rise faster than max ROP is rejected (`rejected_steps`) and becomes the new reference.
    * A drop larger than depth_reset_m is a depth reset: the reference restarts at the new depth.
    """
    times = [r["t"] for r in rows]
    max_rate = cfg["max_rop_mph"] / 3600.0
    gap_s = cfg["gap_s"]
    hw = None          # high-water mark of hole depth
    prev_i = None      # previous sample with a depth value
    drilling_m = other_m = gap_m = 0.0
    rejected = 0
    resets: List[Dict[str, Any]] = []
    steps: List[Tuple[int, int, float]] = []   # (prev_i, i, metres) attributed to drilling
    for i, row in enumerate(rows):
        d = row.get("depth")
        if d is None:
            continue
        if hw is None:
            hw, prev_i = d, i
            continue
        dt = times[i] - times[prev_i]
        if hw - d > cfg["depth_reset_m"]:
            resets.append({"t": times[i], "from": _r(hw), "to": _r(d), "duration_s": 0})
            hw = d
        elif d > hw:
            step = d - hw
            if dt > gap_s:
                gap_m += step
            elif dt > 0 and step <= max_rate * dt + 0.05:
                if ops[prev_i] in DRILLING:
                    drilling_m += step
                    steps.append((prev_i, i, step))
                else:
                    other_m += step
            else:
                rejected += 1
            hw = d
        prev_i = i
    return {"drilling_m": drilling_m, "other_m": other_m, "gap_m": gap_m, "rejected_steps": rejected,
            "resets": resets, "steps": steps}


def covered_seconds(times: Sequence[float], gap_s: float) -> float:
    """Time represented by samples: sum of sample intervals no longer than gap_s."""
    return sum(dt for dt in (b - a for a, b in zip(times, times[1:])) if 0 < dt <= gap_s)


def rop_analysis(rows: List[Dict[str, Any]], ops: List[str], cfg: Dict[str, Any]) -> Dict[str, Any]:
    times = [r["t"] for r in rows]
    drilling_s = 0.0
    for i in range(len(rows) - 1):
        dt = times[i + 1] - times[i]
        if ops[i] in DRILLING and 0 < dt <= cfg["gap_s"]:
            drilling_s += dt
    fp = validated_footage(rows, ops, cfg)
    footage_drilling, footage_other = fp["drilling_m"], fp["other_m"]
    bins: Dict[int, Dict[str, Any]] = {}
    bin_m = cfg["rop_bin_m"] or 1.0
    for i0, i1, step in fp["steps"]:
        b = int(math.floor(rows[i1]["depth"] / bin_m))
        acc = bins.setdefault(b, {"m": 0.0, "s": 0.0, "t": times[i1], "rows": []})
        acc["m"] += step
        acc["s"] += times[i1] - times[i0]
        acc["rows"].append(i0)
    drill_rows = [i for i, op in enumerate(ops) if op in DRILLING]
    sensor = [rows[i]["rop"] for i in drill_rows if rows[i].get("rop") is not None]
    rop_note = None
    if drilling_s < 60:
        on_bottom_rop = None
    elif footage_drilling > 0:
        on_bottom_rop = footage_drilling / (drilling_s / 3600.0)
    elif sensor and (_median(sensor) or 0) > 0.5:
        # drilling detected and the ROP sensor shows progress, but hole depth did not increase:
        # the hole-depth signal is suspect - no ROP value instead of a false 0.0
        on_bottom_rop = None
        rop_note = "Insufficient data: hole depth did not increase during drilling time while the ROP sensor shows progress - check the hole-depth signal."
    else:
        on_bottom_rop = 0.0

    by_depth = []
    for b in sorted(bins):
        acc = bins[b]
        if acc["s"] <= 0 or acc["m"] < 0.2 * bin_m:
            continue
        idx = acc["rows"]

        def avg(key):
            vals = [rows[i][key] for i in idx if rows[i].get(key) is not None]
            return _r(sum(vals) / len(vals)) if vals else None

        rot = sum(1 for i in idx if ops[i] == "DRILLING_ROTARY")
        entry = {"depth": _r((b + 0.5) * bin_m, 1), "t": acc["t"], "rop": _r(acc["m"] / (acc["s"] / 3600.0)),
                 "mode": "rotary" if rot >= len(idx) / 2 else "slide",
                 "wob": avg("wob"), "rpm": avg("rpm"), "torque": avg("torque"), "spp": avg("spp"), "flow_in": avg("flow_in"),
                 "sensor_rop": avg("rop")}
        entry["mse_psi"] = mse_psi(entry, cfg)
        by_depth.append(entry)
    covered = covered_seconds(times, cfg["gap_s"])
    return {
        "footage_m": _r(footage_drilling + footage_other),
        "footage_drilling_m": _r(footage_drilling),
        "footage_other_m": _r(footage_other),
        "footage_gap_m": _r(fp["gap_m"]),
        "drilling_s": _r(drilling_s, 0),
        "on_bottom_rop_mph": _r(on_bottom_rop),
        "on_bottom_rop_note": rop_note,
        # interval-average ROP = validated footage / time covered by samples (data gaps excluded)
        "interval_rop_mph": _r((footage_drilling + footage_other) / (covered / 3600.0)) if covered >= 60 else None,
        "rop_definitions": {"on_bottom_rop_mph": "validated footage while drilling ÷ on-bottom drilling time",
                            "interval_rop_mph": "validated footage ÷ time covered by samples (data gaps excluded, all operations)",
                            "footage_m": "increase of the hole-depth high-water mark; rises across data gaps are reported separately (footage_gap_m) and not counted"},
        "sensor_rop_median_mph": _r(_median(sensor)),
        "sensor_rop_p90_mph": _r(sorted(sensor)[int(0.9 * (len(sensor) - 1))]) if sensor else None,
        "depth_resets": fp["resets"],
        "rejected_depth_steps": fp["rejected_steps"],
        "by_depth": by_depth,
    }


def bit_diameter_at(t: Optional[float], cfg: Dict[str, Any]) -> Optional[float]:
    """Bit size from the bit record in effect at time t (cfg['bit_sizes'] = [(t, inches), ...]),
    otherwise the configured fallback diameter."""
    sizes = cfg.get("bit_sizes") or []
    if t is not None and sizes:
        current = None
        for start, size in sizes:
            if start <= t:
                current = size
        if current:
            return current
    return cfg.get("bit_diameter_in")


def mse_psi(entry: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[float]:
    """Teale MSE: 4*WOB/(pi*d^2) + 480*T*RPM/(d^2*ROP). Only when inputs are configured."""
    d, unit = bit_diameter_at(entry.get("t"), cfg), cfg.get("torque_unit")
    wob, rpm, torque, rop = entry.get("wob"), entry.get("rpm"), entry.get("torque"), entry.get("rop")
    if not d or not unit or None in (wob, rpm, torque, rop) or rop <= 0:
        return None
    if cfg.get("_mse_units_ok") is False:      # real mode: WOB / RPM units not engineering-confirmed (Configure › Ratings & sensors)
        return None
    wob_lbf = wob * 2204.62  # metric tonne -> lbf
    torque_ftlbf = {"kNm": 737.562, "daNm": 7.37562, "Nm": 0.737562, "ft-lbf": 1.0}[unit] * torque
    rop_fph = rop / 0.3048
    return _r(4 * wob_lbf / (math.pi * d * d) + 480 * torque_ftlbf * rpm / (d * d * rop_fph), 0)


# ---------------------------------------------------------------- mud / volume

def mud_analysis(rows: List[Dict[str, Any]], ops: List[str], cfg: Dict[str, Any]) -> Dict[str, Any]:
    tanks = cfg["active_tanks"] or []
    times = [r["t"] for r in rows]
    active = []
    for r in rows:
        vals = [r.get(k) for k in tanks]
        active.append(sum(vals) if tanks and all(v is not None for v in vals) else None)
    first = next((v for v in active if v is not None), None)
    last = next((v for v in reversed(active) if v is not None), None)
    events = []
    win = cfg["volume_window_min"] * 60.0
    thr = cfg["volume_change_m3"]
    # gaps_before[k] = number of sample intervals longer than gap_s among the first k intervals (O(1) gap test below)
    gaps_before = [0]
    for k in range(len(times) - 1):
        gaps_before.append(gaps_before[-1] + (1 if times[k + 1] - times[k] > cfg["gap_s"] else 0))
    j = 0
    i = 0
    n = len(rows)
    while i < n:
        if active[i] is None:
            i += 1
            continue
        # earliest sample inside the window ending at i
        while j < i and (times[i] - times[j] > win or active[j] is None):
            j += 1
        if active[j] is None or j == i:
            i += 1
            continue
        if gaps_before[i] - gaps_before[j] > 0:
            i += 1
            continue
        change = active[i] - active[j]
        if abs(change) >= thr:
            evidence = []
            status = "Indicator - verify"
            # transfer: another tank moved the opposite way by a similar amount
            others = [k for k in ("tank1", "tank2", "tank3", "trip_tank") if k not in tanks]
            per_tank = {k: (rows[i].get(k) - rows[j].get(k)) for k in ("tank1", "tank2", "tank3", "trip_tank")
                        if rows[i].get(k) is not None and rows[j].get(k) is not None}
            opposite = [k for k in tanks if k in per_tank and per_tank[k] * change < 0 and abs(per_tank[k]) >= 0.5 * abs(change)]
            external = [k for k in others if k in per_tank and per_tank[k] * change < 0 and abs(per_tank[k]) >= 0.7 * abs(change)]
            steps = [abs(active[k + 1] - active[k]) for k in range(j, i) if active[k + 1] is not None and active[k] is not None]
            if opposite or external:
                status = "Possible transfer"
                evidence.append("opposite change in " + ", ".join(opposite + external))
            elif steps and max(steps) >= 0.8 * abs(change):
                status = "Possible sensor step"
                evidence.append("change happened in a single sample")
            op_set = sorted({ops[k] for k in range(j, i + 1)})
            if any(o in ("TRIP_IN", "TRIP_OUT") for o in op_set):
                evidence.append("during tripping (pipe displacement expected)")
            if any(o == "CONNECTION" for o in op_set):
                evidence.append("during connection (pumps off)")
            events.append({"start": times[j], "end": times[i], "duration_s": times[i] - times[j],
                           "change_m3": _r(change), "status": status,
                           "kind": "Surface volume increase" if change > 0 else "Surface volume decrease",
                           "evidence": "; ".join([f"active volume {change:+.2f} m3 in {(times[i]-times[j])/60:.0f} min"] + evidence),
                           "operations": [OPERATION_LABELS.get(o, o) for o in op_set]})
            # skip ahead so one excursion produces one event
            k = i
            while k + 1 < n and times[k + 1] - times[i] < win:
                k += 1
            i = k + 1
            j = i
            continue
        i += 1
    return {"active_tanks": tanks, "active_start_m3": _r(first), "active_end_m3": _r(last),
            "active_change_m3": _r(last - first) if first is not None and last is not None else None,
            "active_series": active, "events": events}


# ---------------------------------------------------------------- data quality

def data_quality(rows: List[Dict[str, Any]], start: float, stop: float, gap_s: float,
                 counts: Optional[List[Dict[str, int]]] = None, configured: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    times = [r["t"] for r in rows]
    gaps = find_gaps(times, gap_s, start, stop)
    span = max(1.0, stop - start)
    covered = max(0.0, span - sum(g["duration_s"] for g in gaps))
    configured = set(configured or [])
    tags = []
    for key, (label, unit, kind) in SIGNALS.items():
        values = [r.get(key) for r in rows]
        valid = [(t, v) for t, v in zip(times, values) if v is not None]
        zeros = sum(1 for _, v in valid if v == 0)
        if counts:
            expected = sum(c.get("_n", 0) for c in counts)
            got = sum(c.get(key, 0) for c in counts)
        else:
            expected, got = len(rows), len(valid)
        longest = 0.0
        if valid:
            prev = start
            for t, _ in valid:
                longest = max(longest, t - prev)
                prev = t
            longest = max(longest, stop - prev)
        last_t = valid[-1][0] if valid else None
        status = ("NOT CONFIGURED" if key not in configured and not valid else
                  "MISSING" if not valid else
                  "STALE" if stop - last_t > max(gap_s, 30) else
                  "PARTIAL" if expected and got / expected < 0.95 else "OK")
        flat = len({v for _, v in valid}) == 1 and len(valid) > 30
        tags.append({"key": key, "label": label, "unit": unit, "kind": kind,
                     "availability_pct": _r(100.0 * got / expected, 1) if expected else None,
                     "samples": got, "zeros": zeros, "last_t": last_t,
                     "longest_gap_s": _r(longest, 0) if valid else None,
                     "flatline": flat, "status": status})
    return {"coverage_pct": _r(100.0 * covered / span, 1), "covered_s": _r(covered, 0),
            "gaps": [{**g, "duration_s": _r(g["duration_s"], 0)} for g in gaps], "tags": tags}


# ---------------------------------------------------------------- chart series

def chart_series(rows: List[Dict[str, Any]], keys: Sequence[str], start: float, stop: float,
                 gap_s: float, buckets: int = 600, extra: Optional[Dict[str, List[Optional[float]]]] = None) -> Dict[str, Any]:
    """Min/max-preserving downsampling with explicit null rows across data gaps."""
    extra = extra or {}
    all_keys = list(keys) + list(extra)
    if not rows:
        return {"t": [], **{k: [] for k in all_keys}}
    span = max(1.0, stop - start)
    if len(rows) <= buckets * 2:
        out = {"t": [], **{k: [] for k in all_keys}}
        prev = None
        for idx, r in enumerate(rows):
            if prev is not None and r["t"] - prev > gap_s:
                out["t"].append(prev + 1)
                for k in all_keys:
                    out[k].append(None)
            out["t"].append(r["t"])
            for k in keys:
                out[k].append(r.get(k))
            for k, arr in extra.items():
                out[k].append(arr[idx])
            prev = r["t"]
        return out
    width = span / buckets
    groups: Dict[int, List[int]] = {}
    for idx, r in enumerate(rows):
        b = min(buckets - 1, int((r["t"] - start) / width))
        groups.setdefault(b, []).append(idx)
    out = {"t": [], **{k: [] for k in all_keys}}
    prev_b = None
    for b in sorted(groups):
        if prev_b is not None and (b - prev_b) * width > gap_s:
            out["t"].append(start + (prev_b + 1) * width)
            for k in all_keys:
                out[k].append(None)
        idxs = groups[b]
        ta, tb = start + (b + 0.25) * width, start + (b + 0.75) * width
        row_a, row_b = {}, {}
        for k in all_keys:
            series = extra[k] if k in extra else None
            pts = [(rows[i]["t"], series[i] if series is not None else rows[i].get(k)) for i in idxs]
            pts = [p for p in pts if p[1] is not None]
            if not pts:
                row_a[k] = row_b[k] = None
                continue
            lo = min(pts, key=lambda p: p[1])
            hi = max(pts, key=lambda p: p[1])
            first, second = (lo, hi) if lo[0] <= hi[0] else (hi, lo)
            row_a[k], row_b[k] = first[1], second[1]
        for t, row in ((ta, row_a), (tb, row_b)):
            out["t"].append(t)
            for k in all_keys:
                v = row[k]
                out[k].append(None if v is None else round(v, 3))
        prev_b = b
    return out


# ---------------------------------------------------------------- top level

def _segments(times, ops, gap_s):
    segs = []
    for run in _runs(times, ops, gap_s):
        segs.append({"op": run["state"], "label": OPERATION_LABELS.get(run["state"], run["state"]),
                     "start": run["start"], "end": run["end"], "duration_s": round(run["end"] - run["start"], 1)})
    return segs


def analyse(rows: List[Dict[str, Any]], start: float, stop: float, cfg: Dict[str, Any],
            counts: Optional[List[Dict[str, int]]] = None, configured: Optional[Iterable[str]] = None,
            sample_s: Optional[float] = None) -> Dict[str, Any]:
    cfg = dict(cfg)
    if sample_s:
        cfg["gap_s"] = max(cfg["gap_s"], 3 * sample_s)
        cfg["min_state_s"] = max(cfg["min_state_s"], 2 * sample_s)
    # Classification runs over the window plus `classify_lookback_s` of earlier history (when the caller supplied it),
    # so an operation that began before the window is recognised the same way on every page and range.
    # Everything reported (totals, KPIs, events, series) uses the window samples only.
    lb = float(cfg.get("classify_lookback_s") or 0.0)
    aligned = bool(counts) and len(counts) == len(rows)
    pairs = sorted(((r, counts[i] if aligned else None) for i, r in enumerate(rows) if start - lb <= r["t"] <= stop), key=lambda p: p[0]["t"])
    ctx_rows = [p[0] for p in pairs]
    k0 = next((i for i, r in enumerate(ctx_rows) if r["t"] >= start), len(ctx_rows))
    rows = ctx_rows[k0:]
    if aligned:
        counts = [p[1] for p in pairs[k0:]]
    times = [r["t"] for r in rows]
    quality = data_quality(rows, start, stop, cfg["gap_s"], counts, configured)
    if not rows:
        return {"start": start, "stop": stop, "sample_s": sample_s, "config": cfg, "quality": quality,
                "segments": [], "operation_totals": [], "current": None, "rop": None, "connections": {"items": []},
                "trips": {"items": []}, "mud": None, "events": [], "series": chart_series([], [], start, stop, cfg["gap_s"]), "_ops": [], "_rows": []}
    full = classify_operations(ctx_rows, cfg)
    cls = {"prim": full["prim"][k0:], "ops": full["ops"][k0:],
           # a connection is counted in the window where it starts (each connection belongs to exactly one window)
           "connections": [c for c in full["connections"] if start <= c["start"] <= stop],
           "trips": [tr for tr in full["trips"] if tr["end"] >= start],
           "excluded": [e for e in full.get("excluded", []) if e["end"] >= start],
           "provisional": full.get("provisional")}
    ops = cls["ops"]
    segments = _segments(times, ops, cfg["gap_s"])
    totals: Dict[str, float] = {}
    for s in segments:
        totals[s["op"]] = totals.get(s["op"], 0.0) + s["duration_s"]
    gap_total = sum(g["duration_s"] for g in quality["gaps"])
    if gap_total:
        totals["NO_DATA"] = gap_total
    op_totals = sorted(({"op": k, "label": "No data" if k == "NO_DATA" else OPERATION_LABELS.get(k, k), "duration_s": round(v, 0)}
                        for k, v in totals.items()), key=lambda x: -x["duration_s"])

    rop = rop_analysis(rows, ops, cfg)
    mud = mud_analysis(rows, ops, cfg)

    conns = cls["connections"]
    durations = [c["duration_s"] for c in conns]
    target = cfg.get("connection_target_min")
    for c in conns:
        c["status"] = (None if not target else "Above target" if c["duration_s"] > target * 60 else "Within target")
    connections = {"items": conns, "count": len(conns), "median_s": _r(_median(durations), 0),
                   "mean_s": _r(sum(durations) / len(durations), 0) if durations else None,
                   "total_s": _r(sum(durations), 0), "target_min": target,
                   "above_target": sum(1 for c in conns if c["status"] == "Above target") if target else None,
                   "phases_available": any(c.get("phases") for c in conns),
                   "phase_source": ("SLIPS_STAT codes" if cfg.get("slips_in_codes") else
                                    "hook load threshold" if cfg.get("slips_hookload_t") is not None else None),
                   "excluded": cls.get("excluded", []),
                   "p10_s": _r(_pct(durations, .1), 0), "p90_s": _r(_pct(durations, .9), 0),
                   "rule": (f"Connection = off-bottom interval between two drilling periods with the bit within {cfg['connection_max_offbottom_m']:g} m of bottom, "
                            f"{cfg['connection_min_s']:g}–{cfg['connection_max_s']:g} s long, no data gap > {cfg['gap_s']:g} s at either boundary; "
                            "leading circulation/reaming longer than the split time is excluded. Boundaries: last drilling sample before / first drilling sample after.")}
    trips = {"items": cls["trips"]}

    current = _current_of(rows, ops, cls, segments, stop)

    events = []
    for c in conns:
        events.append({"t": c["start"], "duration_s": c["duration_s"], "type": "Connection",
                       "evidence": c["evidence"] + (f" at {c['depth']:.1f} m" if c.get("depth") is not None else ""),
                       "status": c["status"] or "No target set"})
    for tr in cls["trips"]:
        events.append({"t": tr["start"], "duration_s": tr["duration_s"], "type": OPERATION_LABELS[tr["direction"]],
                       "evidence": f"bit {tr['bit_start']} -> {tr['bit_end']} m" + (f", {tr['trip_speed_mph']} m/hr" if tr.get("trip_speed_mph") else ""),
                       "status": "Detected"})
    for ev in mud["events"]:
        events.append({"t": ev["start"], "duration_s": ev["duration_s"], "type": ev["kind"], "evidence": ev["evidence"], "status": ev["status"]})
    for r in rop["depth_resets"]:
        events.append({"t": r["t"], "duration_s": 0, "type": "Depth reset", "evidence": f"hole depth {r['from']} -> {r['to']} m; excluded from footage", "status": "Excluded"})
    below_n = sum(1 for p in cls["prim"] if p.get("bit_below_hole"))
    quality["checks"] = []
    dup_n = sum(c.get("_dup", 0) for c in (counts or []))
    if dup_n:
        quality["checks"].append({"key": "duplicate_samples", "label": "Records with the same time stamp", "samples": dup_n,
                                  "rule": "more than one historian record at the same time - merged, the last record wins per signal"})
    frozen_n = sum(1 for p in cls["prim"] if p.get("bit_depth_frozen"))
    if frozen_n:
        quality["checks"].append({"key": "bit_depth_frozen", "label": "Bit depth not changing while the block moves (out of slips)", "samples": frozen_n,
                                  "rule": f"bit depth constant for at least {cfg.get('bit_stuck_s') or 300:g} s while the block travelled 3 m or more - bit depth ignored there"})
    if below_n:
        first_bad = next(i for i, p in enumerate(cls["prim"]) if p.get("bit_below_hole"))
        quality["checks"].append({"key": "bit_below_hole", "label": "Bit depth deeper than hole depth", "samples": below_n,
                                  "rule": f"bit depth > hole depth + {cfg.get('bit_below_hole_tol_m') or 0.5:g} m - samples classified Unknown"})
        events.append({"t": times[first_bad], "duration_s": 0, "type": "Data check",
                       "evidence": f"bit depth deeper than hole depth in {below_n} samples (hole-depth or bit-depth signal suspect); classified Unknown",
                       "status": "Check signal"})
    for g in quality["gaps"]:
        if g["duration_s"] >= 60:
            events.append({"t": g["start"], "duration_s": g["duration_s"], "type": "Data gap", "evidence": "no samples received", "status": "No data"})
    events.sort(key=lambda e: e["t"], reverse=True)

    series_keys = ["depth", "bit_depth", "rop", "wob", "rpm", "torque", "hookload", "block", "spp", "flow_in",
                   "flow_out_pct", "spm", "spm1", "spm2", "tank1", "tank2", "tank3", "trip_tank", "total_vol"]
    series = chart_series(rows, series_keys, start, stop, cfg["gap_s"], extra={"active_vol": mud["active_series"]})
    mud = {k: v for k, v in mud.items() if k != "active_series"}

    return {"start": start, "stop": stop, "sample_s": sample_s, "config": cfg, "quality": quality,
            "segments": segments, "operation_totals": op_totals, "current": current, "rop": rop,
            "connections": connections, "trips": trips, "mud": mud, "events": events[:200], "series": series,
            "latest": {k: rows[-1].get(k) for k in SIGNALS}, "latest_t": times[-1], "_ops": ops, "_rows": rows}


def _current_of(rows, ops, cls, segments, stop) -> Dict[str, Any]:
    """Current operation with confidence (share of the last 2 minutes agreeing)."""
    times = [r["t"] for r in rows]
    last_t = times[-1]
    recent = [ops[i] for i in range(len(ops)) if last_t - times[i] <= 120]
    cur = ops[-1]
    confidence = recent.count(cur) / len(recent) if recent else None
    current = {"op": cur, "label": OPERATION_LABELS.get(cur, cur), "since": segments[-1]["start"], "t": last_t,
               "confidence_pct": _r(100 * confidence, 0) if confidence is not None else None,
               "age_s": _r(stop - last_t, 0), "activity_code": rows[-1].get("activity"),
               "evidence": _evidence(cls["prim"][-1], rows[-1])}
    if cur == "CONNECTION" and cls.get("provisional"):
        current.update(label="Connection (in progress)", provisional=True, evidence=cls["provisional"]["evidence"] + "; " + current["evidence"])
    return current


def current_operation(rows: List[Dict[str, Any]], start: float, stop: float, cfg: Dict[str, Any],
                      sample_s: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Only the current operation (header / Drilling Overview): the same classification as analyse(), without
    ROP, mud, events or chart series. None when the window has no samples."""
    cfg = dict(cfg)
    if sample_s:
        cfg["gap_s"] = max(cfg["gap_s"], 3 * sample_s)
        cfg["min_state_s"] = max(cfg["min_state_s"], 2 * sample_s)
    lb = float(cfg.get("classify_lookback_s") or 0.0)
    ctx = sorted((r for r in rows if start - lb <= r["t"] <= stop), key=lambda r: r["t"])
    k0 = next((i for i, r in enumerate(ctx) if r["t"] >= start), len(ctx))
    if k0 >= len(ctx):
        return None
    full = classify_operations(ctx, cfg)
    win = ctx[k0:]
    ops = full["ops"][k0:]
    cls = {"prim": full["prim"][k0:], "provisional": full.get("provisional")}
    segments = _segments([r["t"] for r in win], ops, cfg["gap_s"])
    return _current_of(win, ops, cls, segments, stop)


def _evidence(p, row) -> str:
    parts = []
    if p["off_bottom"] is not None:
        parts.append(f"bit {p['off_bottom']:.1f} m off bottom")
    if row.get("wob") is not None:
        parts.append(f"WOB {row['wob']:.1f} t")
    if row.get("rpm") is not None:
        parts.append(f"RPM {row['rpm']:.0f}")
    if p["circulating"] is not None:
        parts.append("pumping" if p["circulating"] else "pumps off")
    if p.get("in_slips") is not None:
        parts.append("in slips" if p["in_slips"] else "out of slips")
    if p.get("bit_depth_frozen"):
        parts.append("bit depth frozen (ignored)")
    if p["vel"] is not None:
        parts.append(f"bit {abs(p['vel']) * 60:.1f} m/min {'down' if p['vel'] > 0 else 'up'}")
    return ", ".join(parts)


# ---------------------------------------------------------------- page helpers

def _pct(values: List[float], q: float) -> Optional[float]:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))]


def section_comparison(by_depth: List[Dict[str, Any]], sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Actual drilling-parameter statistics per programme section (MD), next to planned ranges.
    Planned values are references only; nothing is judged as a violation."""
    out = []
    for sec in sections or []:
        lo, hi = sec.get("md_from"), sec.get("md_to")
        if lo is None or hi is None:
            continue
        bins = [b for b in by_depth if lo <= b["depth"] < hi]
        stats = {}
        for key in ("wob", "rpm", "spp", "flow_in", "rop"):
            vals = [b[key] for b in bins if b.get(key) is not None]
            stats[key] = {"p10": _r(_pct(vals, 0.1)), "median": _r(_pct(vals, 0.5)), "p90": _r(_pct(vals, 0.9)), "n": len(vals)}
        spp = [b["spp"] * 0.0703070 for b in bins if b.get("spp") is not None]  # psi -> kg/cm2 (exact conversion)
        stats["spp_kgcm2"] = {"p10": _r(_pct(spp, 0.1)), "median": _r(_pct(spp, 0.5)), "p90": _r(_pct(spp, 0.9)), "n": len(spp)}
        out.append({"section": sec.get("name"), "md_from": lo, "md_to": hi, "intervals": len(bins), "actual": stats,
                    "planned": {k: sec.get(k) for k in ("wob", "rpm", "spp", "discharge")}})
    return out


def trend_deviations(rows: List[Dict[str, Any]], ops: List[str], keys: Sequence[str], recent_s: float = 1800.0) -> List[Dict[str, Any]]:
    """Recent median vs earlier median of the SAME operation class (no forecasting, no scores)."""
    if not rows:
        return []
    t_end = rows[-1]["t"]
    recent_ops = [ops[i] for i in range(len(rows)) if t_end - rows[i]["t"] <= recent_s]
    if not recent_ops:
        return []
    dominant = max(set(recent_ops), key=recent_ops.count)
    out = []
    for key in keys:
        recent = [rows[i][key] for i in range(len(rows)) if ops[i] == dominant and t_end - rows[i]["t"] <= recent_s and rows[i].get(key) is not None]
        base = [rows[i][key] for i in range(len(rows)) if ops[i] == dominant and t_end - rows[i]["t"] > recent_s and rows[i].get(key) is not None]
        r_med, b_med = _median(recent), _median(base)
        change = None
        if r_med is not None and b_med is not None and abs(b_med) > 1e-9:
            change = 100.0 * (r_med - b_med) / abs(b_med)
        out.append({"key": key, "operation": dominant, "recent_median": _r(r_med), "baseline_median": _r(b_med),
                    "change_pct": _r(change, 1), "recent_n": len(recent), "baseline_n": len(base),
                    "baseline_spread": _r((_pct(base, 0.9) or 0) - (_pct(base, 0.1) or 0)) if base else None})
    return out


def equipment_usage(rows: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Running time and work counters derived from measured signals (no health scores)."""
    times = [r["t"] for r in rows]
    dts = _dt_list(times, cfg["gap_s"])

    def run_time(key, on):
        valid = [d for r, d in zip(rows, dts) if r.get(key) is not None]
        if not valid:
            return None
        return sum(d for r, d in zip(rows, dts) if r.get(key) is not None and r[key] >= on)

    def integral(key, on):
        if not any(r.get(key) is not None for r in rows):
            return None
        return sum(r[key] * d / 60.0 for r, d in zip(rows, dts) if r.get(key) is not None and r[key] >= on)

    both = [(r["spm1"], r["spm2"]) for r in rows if r.get("spm1") is not None and r.get("spm2") is not None
            and r["spm1"] >= cfg["spm_on"] / 2 and r["spm2"] >= cfg["spm_on"] / 2]
    imbalance = _median([abs(a - b) / max(1e-9, (a + b) / 2) * 100 for a, b in both]) if both else None
    block_travel = 0.0
    have_block = False
    for i in range(1, len(rows)):
        a, b = rows[i - 1].get("block"), rows[i].get("block")
        if a is not None and b is not None and 0 < times[i] - times[i - 1] <= cfg["gap_s"]:
            block_travel += abs(b - a)
            have_block = True
    rot = [r.get("torque") for r in rows if r.get("rpm") is not None and r["rpm"] >= cfg["rpm_on"] and r.get("torque") is not None]
    spp_run = [r["spp"] for r in rows if r.get("spm") is not None and r["spm"] >= cfg["spm_on"] and r.get("spp") is not None]
    return {
        "pump1_running_s": _r(run_time("spm1", cfg["spm_on"] / 2), 0),
        "pump2_running_s": _r(run_time("spm2", cfg["spm_on"] / 2), 0),
        "pumps_running_s": _r(run_time("spm", cfg["spm_on"]), 0),
        "pump1_strokes": _r(integral("spm1", cfg["spm_on"] / 2), 0),
        "pump2_strokes": _r(integral("spm2", cfg["spm_on"] / 2), 0),
        "pump_imbalance_median_pct": _r(imbalance, 1),
        "top_drive_rotating_s": _r(run_time("rpm", cfg["rpm_on"]), 0),
        "torque_rotating_p50": _r(_pct(rot, 0.5)), "torque_rotating_p95": _r(_pct(rot, 0.95)),
        "spp_pumping_p50": _r(_pct(spp_run, 0.5)), "spp_pumping_p95": _r(_pct(spp_run, 0.95)),
        "block_travel_m": _r(block_travel, 0) if have_block else None,
    }


def daily_depth(rows: List[Dict[str, Any]], tz_offset_s: float = 0.0) -> List[Dict[str, Any]]:
    """Maximum validated hole depth per (local) calendar day."""
    days: Dict[int, float] = {}
    prev = None
    for r in rows:
        d = r.get("depth")
        if d is None:
            continue
        if prev is not None and d < prev - 1.0:  # reset / bad reading - ignore
            continue
        prev = d
        key = int((r["t"] + tz_offset_s) // 86400)
        days[key] = max(days.get(key, d), d)
    return [{"day_start": k * 86400 - tz_offset_s, "max_depth": _r(v)} for k, v in sorted(days.items())]


def signal_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Descriptive statistics per signal over the analysed samples (not the chart downsample)."""
    out = {}
    for key, (_label, _unit, kind) in SIGNALS.items():
        if kind != "analog":
            continue
        vals = [r[key] for r in rows if r.get(key) is not None]
        if not vals:
            out[key] = {"n": 0}
            continue
        out[key] = {"n": len(vals), "min": _r(min(vals), 3), "max": _r(max(vals), 3), "mean": _r(sum(vals) / len(vals), 3),
                    "p10": _r(_pct(vals, 0.1), 3), "p50": _r(_pct(vals, 0.5), 3), "p90": _r(_pct(vals, 0.9), 3)}
    return out
