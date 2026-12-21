"""Operational alerts for the Drilling Overview (read-only; nothing here talks to a PLC).

Deterministic rules, evaluated centrally by the backend alert engine every few seconds:

  rule id        operation            evidence
  spp_limit      any                  standpipe pressure vs the approved SPP limit
  hookload_limit any                  hook load vs the approved hook-load limit (hook-load zero checked in slips)
  spp_steady     circulating/drilling SPP vs its own baseline at the same steady pump rate
  pit            drilling/circ/conn.  active-tank volume change not explained by a transfer
  speed_out      pulling out          string speed (from bit depth) vs approved trip-out speed limit
  overpull       trip out             hook load while pulling vs the trend of earlier stands of the same trip
  triptank_out   trip out             trip-tank fill vs calculated pipe displacement (trip sheet method)
  speed_in       running in           string speed vs approved trip-in speed limit
  slackoff       trip in              hook load while running in vs the trend of earlier stands of the same trip
  triptank_in    trip in              trip-tank returns vs calculated pipe displacement

A rule runs only when it is switched on (Configure > Operational alerts) AND every approved setting and prerequisite it
needs is present. Approved limits are never assumed. Each evaluation returns one of:
  abnormal (raise / keep), hold (between raise and clear levels), normal (may clear),
  idle (not applicable in this operation), unavailable (inputs missing / stale / invalid -> open alerts stay "unresolved").
Indicators are named after measurements; nothing here claims a kick, loss, pack-off or stuck pipe.
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Dict, List, Optional, Tuple

RULE_VERSION = "alerts-v1"
DRILL = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
CIRC = ("CIRCULATING", "REAMING")
SEV_RANK = {"advisory": 0, "warning": 1, "critical": 2}
INSTRUCTION_DEFAULT = "Verify readings and follow rig procedure."

# label, unit for every approved setting a rule can need (keys of the Rig Analytics configuration)
SETTINGS = {
    "spp_limit_psi": ("SPP limit", "psi"),
    "hookload_limit_t": ("Hook-load limit", "t"),
    "block_weight_t": ("Travelling block + top drive weight (hook-load zero check)", "t"),
    "alert_spp_rise_pct": ("SPP rise vs baseline at steady pump rate", "%"),
    "alert_spp_fall_pct": ("SPP drop vs baseline at steady pump rate", "%"),
    "alert_spp_include_drilling": ("Also judge on-bottom drilling (1 = no downhole motor / motor effect accepted)", "1/0"),
    "alert_pit_change_m3": ("Active-pit change", "m3"),
    "alert_pit_window_min": ("Active-pit change window (max 14)", "min"),
    "active_tanks": ("Active mud tanks (trip tank excluded)", "list"),
    "trip_speed_limit_mps": ("String speed limit (both directions)", "m/s"),
    "trip_speed_limit_out_mps": ("Trip-out speed limit (overrides the common limit)", "m/s"),
    "trip_speed_limit_in_mps": ("Trip-in speed limit (overrides the common limit)", "m/s"),
    "alert_overpull_t": ("Overpull above recent-stand baseline", "t"),
    "alert_overpull_crit_t": ("Overpull - critical level (optional)", "t"),
    "alert_slackoff_t": ("Slack-off below recent-stand baseline", "t"),
    "alert_slackoff_crit_t": ("Slack-off - critical level (optional)", "t"),
    "trip_pipe_fill": ("Pipe-fill assumption (open / closed end)", "-"),
    "trip_dev_watch_m3": ("Trip-tank deviation - watch", "m3"),
    "trip_dev_alert_m3": ("Trip-tank deviation - alert (critical)", "m3"),
    "slips_in_codes": ("Slips status code meaning 'in slips'", "code"),
}

RULES: List[Dict[str, Any]] = [
    {"id": "spp_limit", "title": "SPP above approved limit", "phase": "Drilling / any", "kind": "limit", "severity": "critical",
     "needs": ["spp_limit_psi"], "signals": ["spp"], "persist_s": 10, "clear_s": 30, "sensor": "spp"},
    {"id": "spp_steady", "title": "SPP change at steady pump rate", "phase": "Drilling", "kind": "trend", "severity": "warning",
     "needs_any": ["alert_spp_rise_pct", "alert_spp_fall_pct"], "signals": ["spp", "spm"], "persist_s": 60, "clear_s": 60, "sensor": "spp", "group": "drilling"},
    {"id": "pit", "title": "Active-pit volume change", "phase": "Drilling", "kind": "trend", "severity": "warning",
     "needs": ["alert_pit_change_m3", "alert_pit_window_min", "active_tanks"], "signals": [], "persist_s": 60, "clear_s": 120, "sensor": "pits", "group": "drilling"},
    {"id": "speed_out", "title": "Trip-out speed above limit", "phase": "Trip out", "kind": "limit", "severity": "warning",
     "needs_speed": "out", "signals": ["bit_depth", "depth"], "persist_s": 5, "clear_s": 10, "sensor": "bit_depth"},
    {"id": "overpull", "title": "Overpull above recent-stand baseline", "phase": "Trip out", "kind": "trend", "severity": "warning",
     "needs": ["alert_overpull_t", "slips_in_codes"], "signals": ["hookload", "bit_depth"], "persist_s": 5, "clear_s": 15, "sensor": "hookload", "group": "trip_out"},
    {"id": "triptank_out", "title": "Trip-tank fill differs from pipe displacement", "phase": "Trip out", "kind": "limit", "severity": "warning",
     "needs": ["trip_pipe_fill"], "needs_any": ["trip_dev_watch_m3", "trip_dev_alert_m3"], "needs_string": True, "signals": ["trip_tank", "bit_depth"],
     "persist_s": 0, "clear_s": 0, "sensor": "trip_tank", "group": "trip_out"},
    {"id": "speed_in", "title": "Trip-in speed above limit", "phase": "Trip in", "kind": "limit", "severity": "warning",
     "needs_speed": "in", "signals": ["bit_depth", "depth"], "persist_s": 5, "clear_s": 10, "sensor": "bit_depth"},
    {"id": "slackoff", "title": "Slack-off below recent-stand baseline", "phase": "Trip in", "kind": "trend", "severity": "warning",
     "needs": ["alert_slackoff_t", "slips_in_codes"], "signals": ["hookload", "bit_depth"], "persist_s": 5, "clear_s": 15, "sensor": "hookload", "group": "trip_in"},
    {"id": "triptank_in", "title": "Trip-tank returns differ from pipe displacement", "phase": "Trip in", "kind": "limit", "severity": "warning",
     "needs": ["trip_pipe_fill"], "needs_any": ["trip_dev_watch_m3", "trip_dev_alert_m3"], "needs_string": True, "signals": ["trip_tank", "bit_depth"],
     "persist_s": 0, "clear_s": 0, "sensor": "trip_tank", "group": "trip_in"},
    {"id": "hookload_limit", "title": "Hook load above approved limit", "phase": "Any", "kind": "limit", "severity": "critical",
     "needs": ["hookload_limit_t", "block_weight_t", "slips_in_codes"], "signals": ["hookload"], "persist_s": 5, "clear_s": 30, "sensor": "hookload"},
]
RULE_BY_ID = {r["id"]: r for r in RULES}
# kept off until their prerequisites are verified (shown as "Unavailable" in the monitoring status)
UNAVAILABLE = [
    {"id": "torque", "title": "Torque limit / torque trend", "reason": "Torque scaling not verified (reads ~0.6 daN-m). DAQ check needed."},
    {"id": "flow_imbalance", "title": "Return flow vs flow in", "reason": "Return-flow paddle flat at 0 % and not calibrated."},
    {"id": "surge_swab", "title": "Surge / swab pressure", "reason": "No validated surge/swab model."},
    {"id": "td_model", "title": "Hook load vs torque-and-drag model", "reason": "Friction factors not calibrated on this well."},
]
GROUP_WINDOW_S = 600.0


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _med(vals) -> Optional[float]:
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def _r(v, d=2):
    return None if v is None else round(v, d)


def speed_limit(cfg: Dict[str, Any], direction: str) -> Tuple[Optional[float], Optional[str]]:
    own = _num(cfg.get(f"trip_speed_limit_{direction}_mps"))
    if own:
        return own, f"trip_speed_limit_{direction}_mps"
    common = _num(cfg.get("trip_speed_limit_mps"))
    return (common, "trip_speed_limit_mps") if common else (None, None)


# ------------------------------------------------------------------ readiness (configuration path)

def _has(cfg, key) -> bool:
    v = cfg.get(key)
    if key == "active_tanks":
        return bool(v) and "trip_tank" not in v
    if key == "trip_pipe_fill":
        return v in ("open", "closed")
    if key == "slips_in_codes":
        return bool(v)
    return _num(v) is not None and _num(v) > 0


def readiness(cfg: Dict[str, Any], facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Per rule: settings (value / missing), prerequisites, ready, enabled. `facts` are checks the engine makes on data/records."""
    rules_cfg = cfg.get("alert_rules") or {}
    out = []
    for r in RULES:
        missing, settings = [], []
        keys = list(r.get("needs") or []) + list(r.get("needs_any") or [])
        for k in keys:
            settings.append({"key": k, "label": SETTINGS[k][0], "unit": SETTINGS[k][1], "value": cfg.get(k), "set": _has(cfg, k)})
        for k in r.get("needs") or []:
            if not _has(cfg, k):
                missing.append(SETTINGS[k][0] + (" - remove the trip tank" if k == "active_tanks" and "trip_tank" in (cfg.get("active_tanks") or []) else ""))
        if r.get("needs_any") and not any(_has(cfg, k) for k in r["needs_any"]):
            missing.append(" or ".join(SETTINGS[k][0] for k in r["needs_any"]))
        if r.get("needs_speed"):
            d = r["needs_speed"]
            for k in ("trip_speed_limit_mps", f"trip_speed_limit_{d}_mps"):
                settings.append({"key": k, "label": SETTINGS[k][0], "unit": "m/s", "value": cfg.get(k), "set": _has(cfg, k)})
            if speed_limit(cfg, d)[0] is None:
                missing.append(f"Trip-{d} speed limit (or the common string speed limit)")
        if r["id"] == "pit" and _num(cfg.get("alert_pit_window_min")) and _num(cfg.get("alert_pit_window_min")) > 14:
            missing.append("Active-pit window must be 14 min or less")
        if r.get("needs_string") and not facts.get("string_record"):
            missing.append("Bit/BHA record with drill-pipe OD/ID (Records > Bit/BHA)")
        for sig in r.get("signals") or []:
            if facts.get("mapped") is not None and sig not in facts["mapped"]:
                missing.append(f"Signal not mapped: {sig}")
        if r["id"] == "pit":
            for t in cfg.get("active_tanks") or []:
                if facts.get("mapped") is not None and t not in facts["mapped"]:
                    missing.append(f"Signal not mapped: {t}")
        if r["id"] == "hookload_limit" and facts.get("hookload_zero") == "failing":
            missing.append("Hook-load zero check failing (in-slips hook load differs from block weight)")
        rc = rules_cfg.get(r["id"]) or {}
        ready = not missing
        out.append({"id": r["id"], "title": r["title"], "phase": r["phase"], "kind": r["kind"], "settings": settings, "missing": missing,
                    "ready": ready, "enabled": bool(rc.get("enabled")) and ready, "switched_on": bool(rc.get("enabled")),
                    "approved_by": rc.get("approved_by"), "reference": rc.get("reference"), "instruction": rc.get("instruction")})
    return out


# ------------------------------------------------------------------ context

class Context:
    """Data the rules read. live = raw recent samples (values); ctx = longer, coarser history (classification, stands)."""

    def __init__(self, live: List[Dict[str, Any]], ctx: List[Dict[str, Any]], ctx_ops: List[str], trips: List[Dict[str, Any]],
                 records: List[Dict[str, Any]], cfg: Dict[str, Any], now: float, facts: Optional[Dict[str, Any]] = None):
        self.live, self.ctx, self.ctx_ops, self.trips, self.records, self.cfg, self.now = live, ctx, ctx_ops, trips, records, cfg, now
        self.facts = facts or {}
        self.fresh_s = _num(cfg.get("alert_fresh_s")) or 30.0
        self._last: Dict[str, Tuple[float, float]] = {}
        for r in reversed(live):
            for k, v in r.items():
                if k != "t" and k not in self._last and v is not None:
                    self._last[k] = (r["t"], v)
        self.data_t = live[-1]["t"] if live else None
        # data windows are measured back from the newest sample (historian lag never empties them);
        # freshness is judged against the clock (fresh_s)
        self.tref = self.data_t if self.data_t is not None else now
        # current operation from the classified context (stale context -> unknown)
        self.op, self.op_since = None, None
        if ctx and ctx_ops and now - ctx[-1]["t"] <= max(90.0, 3 * self.fresh_s):
            self.op = ctx_ops[-1]
            g = self.group(self.op)
            i = len(ctx_ops) - 1
            while i > 0 and self.group(ctx_ops[i - 1]) == g:
                i -= 1
            self.op_since = ctx[i]["t"]

    @staticmethod
    def group(op):
        if op in DRILL:
            return "drilling"
        if op in CIRC:
            return "circulating"
        return {"TRIP_OUT": "trip_out", "TRIP_IN": "trip_in", "CONNECTION": "connection", "STATIONARY": "stationary"}.get(op, "unknown")

    def last(self, key) -> Optional[Tuple[float, float]]:
        return self._last.get(key)

    def fresh(self, key) -> bool:
        lv = self._last.get(key)
        return lv is not None and self.now - lv[0] <= self.fresh_s

    def stale_reason(self, keys) -> Optional[str]:
        bad = [k for k in keys if not self.fresh(k)]
        if not bad:
            return None
        parts = []
        for k in bad:
            lv = self._last.get(k)
            parts.append(f"{k} {'no data' if lv is None else 'last ' + time.strftime('%H:%M:%S', time.localtime(lv[0]))}")
        return "stale / missing: " + ", ".join(parts)

    def window(self, key, seconds, end=None):
        end = self.tref if end is None else end
        return [(r["t"], r[key]) for r in self.live if end - seconds <= r["t"] <= end and r.get(key) is not None]

    def spm(self, r) -> Optional[float]:
        if r.get("spm") is not None:
            return r["spm"]
        if r.get("spm1") is not None and r.get("spm2") is not None:
            return r["spm1"] + r["spm2"]
        return None

    def in_slips(self, r) -> Optional[bool]:
        codes = self.cfg.get("slips_in_codes")
        if not codes or r.get("slips") is None:
            return None
        return any(abs(r["slips"] - c) < 0.5 for c in codes)

    def velocity(self, seconds=5.0) -> Optional[float]:
        """Median bit velocity (m/s, + = down) over the last `seconds`, from samples about 1-2 s apart."""
        pts = self.window("bit_depth", seconds)
        if len(pts) < 3:
            return None
        vs = []
        for i in range(len(pts)):
            j = next((k for k in range(i + 1, len(pts)) if pts[k][0] - pts[i][0] >= 1.0), None)
            if j is not None and pts[j][0] - pts[i][0] <= 3.0:
                vs.append((pts[j][1] - pts[i][1]) / (pts[j][0] - pts[i][0]))
        return _med(vs)


def result(state, **kw) -> Dict[str, Any]:
    kw["state"] = state
    return kw


# ------------------------------------------------------------------ rules

def _limit_rule(cx: Context, key: str, limit: float, unit: str, label: str, clear_pct: float = 2.0, window_s: float = 5.0):
    pts = cx.window(key, window_s)
    v = _med([p[1] for p in pts])
    if v is None:
        return result("unavailable", reason=cx.stale_reason([key]) or f"no recent {key}")
    ev = {"reading": {key: {"value": _r(v, 2), "unit": unit, "t": pts[-1][0]}}, "limit": {"value": limit, "unit": unit, "source": label}}
    if v > limit:
        return result("abnormal", value=v, unit=unit, ref=f"Limit {limit:g} {unit} (approved)", evidence=ev)
    if v < limit * (1 - clear_pct / 100.0):
        return result("normal", value=v, unit=unit, evidence=ev)
    return result("hold", value=v, unit=unit, evidence=ev)


def rule_spp_limit(cx: Context):
    if not cx.fresh("spp"):
        return result("unavailable", reason=cx.stale_reason(["spp"]))
    return _limit_rule(cx, "spp", float(cx.cfg["spp_limit_psi"]), "psi", "spp_limit_psi")


def rule_hookload_limit(cx: Context):
    if not cx.fresh("hookload"):
        return result("unavailable", reason=cx.stale_reason(["hookload"]))
    z = cx.facts.get("hookload_zero")
    if z == "failing":
        return result("unavailable", reason="hook-load zero check failing: " + (cx.facts.get("hookload_zero_detail") or "in-slips hook load differs from block weight"))
    if z is None:
        return result("unavailable", reason="hook-load zero not checked yet: " + (cx.facts.get("hookload_zero_detail") or "needs in-slips samples"))
    res = _limit_rule(cx, "hookload", float(cx.cfg["hookload_limit_t"]), "t", "hookload_limit_t")
    if res.get("evidence") is not None:
        res["evidence"]["hookload_zero"] = cx.facts.get("hookload_zero_detail") or z
    return res


def rule_spp_steady(cx: Context):
    cfg = cx.cfg
    g = cx.group(cx.op)
    allowed = ("circulating", "drilling") if _num(cfg.get("alert_spp_include_drilling")) == 1 else ("circulating",)
    if g not in allowed:
        return result("idle", reason=f"operation {cx.op or 'unknown'} - judged while " + " / ".join(allowed))
    need = cx.stale_reason(["spp"]) or (None if (cx.fresh("spm") or (cx.fresh("spm1") and cx.fresh("spm2"))) else "stale / missing: pump SPM")
    if need:
        return result("unavailable", reason=need)
    settle = 90.0
    if cx.op_since is None or cx.tref - cx.op_since < settle:
        return result("idle", reason="operation just changed - settling")
    steady_s = _num(cfg.get("alert_pump_steady_s")) or 120.0
    band = (_num(cfg.get("alert_pump_steady_pct")) or 3.0) / 100.0
    recent = [r for r in cx.live if cx.tref - steady_s <= r["t"] <= cx.tref]
    spms = [cx.spm(r) for r in recent]
    spms = [s for s in spms if s is not None]
    if len(spms) < 10:
        return result("unavailable", reason="pump SPM samples missing")
    m = statistics.mean(spms)
    if m <= (cfg.get("spm_on") or 10) or max(abs(s - m) for s in spms) > band * m:
        return result("idle", reason=f"pump rate not steady (within {band * 100:g} % for {steady_s:g} s)")
    base_min = min(14.0, _num(cfg.get("alert_spp_baseline_min")) or 10.0)
    base = []
    for r in cx.live:
        if cx.tref - base_min * 60 <= r["t"] <= cx.tref - 60 and r.get("spp") is not None:
            s = cx.spm(r)
            if s is not None and abs(s - m) <= band * m:
                base.append(r["spp"])
    if len(base) < 30:
        return result("idle", reason="baseline building (no earlier SPP at this pump rate)")
    b = statistics.median(base)
    cur = _med([p[1] for p in cx.window("spp", 20)])
    if not b or cur is None:
        return result("unavailable", reason="no SPP baseline")
    pct = (cur - b) / b * 100.0
    rise, fall = _num(cfg.get("alert_spp_rise_pct")), _num(cfg.get("alert_spp_fall_pct"))
    flow = _med([p[1] for p in cx.window("flow_in", steady_s)])
    ev = {"reading": {"spp": {"value": _r(cur, 0), "unit": "psi", "t": cx.data_t}}, "baseline": {"spp_psi": _r(b, 0), "samples": len(base),
          "window_min": base_min, "pump_spm": _r(m, 1), "flow_in_gpm": _r(flow, 0), "method": "median SPP at the same steady pump rate, same operation"},
          "change_pct": _r(pct, 1), "settings": {"rise_pct": rise, "fall_pct": fall, "steady_band_pct": band * 100, "steady_s": steady_s}}
    if rise and pct >= rise:
        return result("abnormal", value=cur, unit="psi", title="SPP rise at steady pump rate", ref=f"+{pct:.1f} % vs baseline {b:,.0f} psi (rise limit {rise:g} %)", evidence=ev)
    if fall and pct <= -fall:
        return result("abnormal", value=cur, unit="psi", title="SPP drop at steady pump rate", ref=f"{pct:.1f} % vs baseline {b:,.0f} psi (drop limit {fall:g} %)", evidence=ev)
    near = (rise and pct >= rise / 2) or (fall and pct <= -fall / 2)
    return result("hold" if near else "normal", value=cur, unit="psi", evidence=ev)


def rule_pit(cx: Context):
    cfg = cx.cfg
    tanks = cfg.get("active_tanks") or []
    g = cx.group(cx.op)
    if g not in ("drilling", "circulating", "connection", "stationary"):
        return result("idle", reason=f"operation {cx.op or 'unknown'} - pit rule runs while drilling / circulating / connections (trips use the trip-tank rule)")
    bad = cx.stale_reason(tanks)
    if bad:
        return result("unavailable", reason=bad)
    win = min(14.0, float(cfg["alert_pit_window_min"])) * 60.0
    thr = float(cfg["alert_pit_change_m3"])
    settle = _num(cfg.get("alert_settle_s")) or 120.0
    # last pump start / stop in the window (surface volumes move with pump state)
    flow_on = cfg.get("flow_on") or 50.0
    last_change = None
    prev = None
    for r in cx.live:
        if r["t"] < cx.tref - win - settle:
            continue
        on = None if r.get("flow_in") is None else r["flow_in"] > flow_on
        if prev is not None and on is not None and on != prev:
            last_change = r["t"]
        if on is not None:
            prev = on
    start = cx.tref - win
    if last_change is not None:
        start = max(start, last_change + settle)
    if cx.tref - start < win / 2:
        return result("idle", reason="settling after a pump start/stop")

    def vol_at(t, keys):
        vals = []
        for r in cx.live:
            if abs(r["t"] - t) <= 10 and all(r.get(k) is not None for k in keys):
                vals.append(sum(r[k] for k in keys))
        return _med(vals)

    v0, v1 = vol_at(start, tanks), vol_at(cx.tref - 5, tanks)
    if v0 is None or v1 is None:
        return result("unavailable", reason="active-tank volumes incomplete in the window")
    ch = v1 - v0
    others = [k for k in ("tank1", "tank2", "tank3", "trip_tank") if k not in tanks]
    explained = []
    for k in others:
        a, b = vol_at(start, [k]), vol_at(cx.tref - 5, [k])
        if a is not None and b is not None and (b - a) * ch < 0 and abs(b - a) >= 0.7 * abs(ch):
            explained.append(f"{k} {b - a:+.2f} m3")
    recs = []
    for rec in cx.records:
        p = rec.get("payload") or {}
        if rec.get("kind") == "event" and p.get("category") in ("Tank transfer", "Transfer") and rec.get("event_time") is not None:
            e0, e1 = rec["event_time"], rec["event_time"] + (_num(p.get("duration_s")) or 0)
            if e1 >= start and e0 <= cx.now:
                recs.append(p.get("text") or "recorded transfer")
    ev = {"reading": {"active_m3": {"value": _r(v1, 2), "unit": "m3", "t": cx.data_t}}, "baseline": {"active_m3_at_start": _r(v0, 2),
          "start_t": start, "window_s": cx.tref - start, "tanks": tanks}, "change_m3": _r(ch, 2), "settings": {"change_m3": thr, "window_min": win / 60}}
    if recs:
        ev["transfers"] = recs
        return result("idle", reason="recorded tank transfer in the window", evidence=ev)
    if explained and abs(ch) >= thr:
        ev["explained_by"] = explained
        return result("hold", value=ch, unit="m3", evidence=ev)
    if abs(ch) >= thr:
        title = "Active-pit gain (indicator)" if ch > 0 else "Active-pit loss (indicator)"
        return result("abnormal", value=ch, unit="m3", title=title, ref=f"{ch:+.2f} m3 in {(cx.tref - start) / 60:.0f} min (limit {thr:g} m3)", evidence=ev)
    return result("normal" if abs(ch) < 0.5 * thr else "hold", value=ch, unit="m3", evidence=ev)


def _speed(cx: Context, direction: str):
    lim, src = speed_limit(cx.cfg, direction)
    bad = cx.stale_reason(["bit_depth"])
    if bad:
        return result("unavailable", reason=bad)
    g = cx.group(cx.op)
    off = None
    if cx.fresh("depth"):
        off = cx.last("depth")[1] - cx.last("bit_depth")[1]
    tripping = g == ("trip_out" if direction == "out" else "trip_in") or (off is not None and off > (cx.cfg.get("connection_max_offbottom_m") or 40.0))
    if not tripping:
        return result("idle", reason="not tripping")
    v = cx.velocity(5.0)
    if v is None:
        return result("unavailable", reason="bit-depth samples too sparse for speed")
    sp = -v if direction == "out" else v          # out = moving up (bit depth falling)
    ev = {"reading": {"string_speed": {"value": _r(sp, 2), "unit": "m/s", "t": cx.data_t, "method": "median d(bit depth)/dt over 5 s"}},
          "limit": {"value": lim, "unit": "m/s", "source": src}, "bit_off_bottom_m": _r(off, 1)}
    if sp > lim:
        return result("abnormal", value=sp, unit="m/s", ref=f"Limit {lim:g} m/s (approved)", evidence=ev)
    return result("normal" if sp < 0.9 * lim else "hold", value=sp, unit="m/s", evidence=ev)


def rule_speed_out(cx):
    return _speed(cx, "out")


def rule_speed_in(cx):
    return _speed(cx, "in")


def _trip_legs(cx: Context, direction: str):
    """(trip, legs) for the current trip in the classified context; leg = (mid bit depth, median hook load while moving)."""
    want = "TRIP_OUT" if direction == "out" else "TRIP_IN"
    if not cx.ctx:
        return None, []
    tr = next((t for t in reversed(cx.trips) if t["direction"] == want and t["end"] >= cx.ctx[-1]["t"] - 120), None)
    if tr is None:
        return None, []
    stand = cx.cfg.get("stand_length_m") or 28.0
    rows = [r for r in cx.ctx if tr["start"] <= r["t"] <= tr["end"]]
    legs, cur = [], []
    thr = (cx.cfg.get("bit_move_mpm") or 3.0) / 60.0
    for a, b in zip(rows, rows[1:]):
        ok = a.get("bit_depth") is not None and b.get("bit_depth") is not None and 0 < b["t"] - a["t"] <= 60
        v = (b["bit_depth"] - a["bit_depth"]) / (b["t"] - a["t"]) if ok else 0
        moving = (v < -thr) if direction == "out" else (v > thr)
        if moving and cx.in_slips(b) is not True:
            cur.append(b)
        elif cur:
            legs.append(cur)
            cur = []
    if cur and cur[-1]["t"] < cx.ctx[-1]["t"] - 1:   # the leg still moving at the end is the current pull, not baseline
        legs.append(cur)
    out = []
    for lg in legs:
        dist = abs(lg[-1]["bit_depth"] - lg[0]["bit_depth"])
        hl = _med([r.get("hookload") for r in lg[1:]])
        if dist >= 0.6 * stand and hl is not None:
            out.append(((lg[0]["bit_depth"] + lg[-1]["bit_depth"]) / 2, hl, lg[0]["t"]))
    return tr, out


def _drag(cx: Context, direction: str):
    from services.predictive import theil_sen
    cfg = cx.cfg
    want = "trip_out" if direction == "out" else "trip_in"
    if cx.group(cx.op) != want:
        return result("idle", reason=f"operation {cx.op or 'unknown'} - judged during {want.replace('_', ' ')}")
    bad = cx.stale_reason(["hookload", "bit_depth", "slips"])
    if bad:
        return result("unavailable", reason=bad)
    tr, legs = _trip_legs(cx, direction)
    n_need = int(_num(cfg.get("alert_baseline_stands")) or 5)
    if len(legs) < n_need:
        return result("idle", reason=f"baseline building: {len(legs)} of {n_need} stands in this trip")
    base = legs[-max(n_need, 12):]
    fit = theil_sen([p[0] for p in base], [p[1] for p in base])
    if not fit:
        return result("idle", reason="baseline not computable")
    v = cx.velocity(3.0)
    thr = (cfg.get("bit_move_mpm") or 3.0) / 60.0
    moving = v is not None and ((v < -thr) if direction == "out" else (v > thr))
    if not moving or cx.in_slips(cx.live[-1]) is not False:
        return result("hold", reason="not moving out of slips")
    # skip acceleration: only samples at least accel_skip s after this movement started
    skip = _num(cfg.get("alert_accel_skip_s")) or 5.0
    start = cx.tref
    for r in reversed(cx.live):
        if cx.in_slips(r) is not False:
            break
        start = r["t"]
    if cx.tref - start < skip + 2:
        return result("hold", reason="accelerating")
    cur = _med([p[1] for p in cx.window("hookload", 5)])
    bit = cx.last("bit_depth")[1]
    exp = fit[0] * bit + fit[1]
    excess = (cur - exp) if direction == "out" else (exp - cur)
    lim = float(cfg["alert_overpull_t" if direction == "out" else "alert_slackoff_t"])
    crit = _num(cfg.get("alert_overpull_crit_t" if direction == "out" else "alert_slackoff_crit_t"))
    ev = {"reading": {"hookload": {"value": _r(cur, 1), "unit": "t", "t": cx.data_t}, "bit_depth": {"value": _r(bit, 1), "unit": "m"}},
          "baseline": {"expected_t": _r(exp, 1), "stands": len(base), "method": "Theil-Sen trend of hook load vs bit depth, earlier stands of this trip, moving out of slips",
                       "points": [[_r(p[0], 1), _r(p[1], 1)] for p in base]}, "excess_t": _r(excess, 1), "settings": {"margin_t": lim, "critical_t": crit}}
    word = "Overpull" if direction == "out" else "Slack-off"
    if excess >= lim:
        sev = "critical" if crit and excess >= crit else "warning"
        return result("abnormal", severity=sev, value=excess if direction == "out" else -excess, unit="t",
                      ref=f"{word} {excess:.1f} t vs expected {exp:.1f} t ({len(base)} stands; margin {lim:g} t)", evidence=ev)
    return result("normal" if excess < 0.5 * lim else "hold", value=excess, unit="t", evidence=ev)


def rule_overpull(cx):
    return _drag(cx, "out")


def rule_slackoff(cx):
    return _drag(cx, "in")


def _triptank(cx: Context, direction: str):
    from services import sheets
    want = "trip_out" if direction == "out" else "trip_in"
    if cx.group(cx.op) != want:
        return result("idle", reason=f"operation {cx.op or 'unknown'} - judged during {want.replace('_', ' ')}")
    bad = cx.stale_reason(["trip_tank", "bit_depth"])
    if bad:
        return result("unavailable", reason=bad)
    trips = [t for t in cx.trips if t["direction"] == ("TRIP_OUT" if direction == "out" else "TRIP_IN") and t["end"] >= cx.ctx[-1]["t"] - 120]
    if not trips:
        return result("idle", reason="no trip detected yet")
    sh = sheets.trip_sheet(cx.ctx, {"trips": {"items": trips[-1:]}}, cx.cfg, cx.records)
    t = (sh.get("trips") or [None])[0]
    if not t or t.get("reason"):
        return result("unavailable", reason=(t or {}).get("reason") or sh.get("reason") or "trip sheet unavailable")
    st = [s for s in t["stands"] if s.get("deviation_m3") is not None]
    if not st:
        return result("idle", reason="first stand not complete")
    last = st[-1]
    cum = last["cum_deviation_m3"]
    ind = -cum if direction == "out" else cum
    watch, alert = _num(cx.cfg.get("trip_dev_watch_m3")), _num(cx.cfg.get("trip_dev_alert_m3"))
    ev = {"reading": {"cum_deviation_m3": {"value": _r(cum, 3), "unit": "m3", "t": last["end"]}},
          "stands": [{k: s.get(k) for k in ("n", "bit_from", "bit_to", "expected_m3", "measured_m3", "deviation_m3", "cum_deviation_m3", "flags")} for s in st[-6:]],
          "settings": {"watch_m3": watch, "alert_m3": alert, "pipe_fill": cx.cfg.get("trip_pipe_fill")}, "method": sh.get("method")}
    what = "fill short of" if direction == "out" else "returns above"
    if last.get("indicator"):
        sev = "critical" if last["indicator"] == "alert" else "warning"
        return result("abnormal", severity=sev, value=cum, unit="m3", ref=f"Cumulative {what} displacement: {ind:+.2f} m3 after {last['n']} stands "
                      f"(watch {watch if watch is not None else '-'} / alert {alert if alert is not None else '-'} m3)", evidence=ev)
    prev = st[-2] if len(st) >= 2 else None
    return result("normal" if (prev is None or not prev.get("indicator")) else "hold", value=cum, unit="m3", evidence=ev)


def rule_triptank_out(cx):
    return _triptank(cx, "out")


def rule_triptank_in(cx):
    return _triptank(cx, "in")


EVAL = {"spp_limit": rule_spp_limit, "hookload_limit": rule_hookload_limit, "spp_steady": rule_spp_steady, "pit": rule_pit,
        "speed_out": rule_speed_out, "speed_in": rule_speed_in, "overpull": rule_overpull, "slackoff": rule_slackoff,
        "triptank_out": rule_triptank_out, "triptank_in": rule_triptank_in}


def hookload_zero(ctx_rows, cfg) -> Tuple[Optional[str], Optional[str]]:
    """In-slips hook load vs block weight: 'ok' / 'failing' / None (not checkable)."""
    bw = _num(cfg.get("block_weight_t"))
    codes = cfg.get("slips_in_codes")
    if not bw or not codes:
        return None, None
    vals = [r["hookload"] for r in ctx_rows if r.get("hookload") is not None and r.get("slips") is not None and any(abs(r["slips"] - c) < 0.5 for c in codes)]
    if len(vals) < 5:
        return None, "no in-slips samples yet"
    m = statistics.median(vals[-60:])
    tol = _num(cfg.get("acc_tol_block_t")) or 2.0
    detail = f"in-slips hook load {m:.1f} t vs block weight {bw:g} t (tolerance {tol:g} t)"
    return ("ok" if abs(m - bw) <= tol else "failing"), detail


def evaluate(cx: Context, ready: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Evaluate every switched-on, ready rule. Rules not ready / off return state 'off' with the reason."""
    out = {}
    for rd in ready:
        rid = rd["id"]
        if not rd["switched_on"]:
            out[rid] = result("off", reason="switched off" if rd["ready"] else "missing: " + "; ".join(rd["missing"]))
            continue
        if not rd["ready"]:
            out[rid] = result("off", reason="missing: " + "; ".join(rd["missing"]))
            continue
        if cx.data_t is None:
            out[rid] = result("unavailable", reason="no live data")
            continue
        try:
            out[rid] = EVAL[rid](cx)
        except Exception as exc:   # a rule error must never stop the others
            out[rid] = result("unavailable", reason=f"evaluation error: {str(exc)[:120]}")
        out[rid].setdefault("data_t", cx.data_t)
    return out


# ------------------------------------------------------------------ lifecycle

class MemoryStore:
    """Event store used by the tests; the application uses services.alerts_store.DbStore with the same methods."""

    def __init__(self):
        self.events: Dict[int, Dict[str, Any]] = {}
        self.n = 0

    def open_events(self, scope):
        return {e["rule_id"]: dict(e) for e in self.events.values() if e["scope"] == scope and e["state"] != "cleared"}

    def last_cleared(self, scope, rule_id):
        c = [e for e in self.events.values() if e["scope"] == scope and e["rule_id"] == rule_id and e["state"] == "cleared"]
        return max((e["cleared_t"] for e in c), default=None)

    def insert(self, evt):
        if any(e["scope"] == evt["scope"] and e["rule_id"] == evt["rule_id"] and e["state"] != "cleared" for e in self.events.values()):
            raise ValueError("duplicate open event")
        self.n += 1
        evt = dict(evt, id=self.n)
        self.events[self.n] = evt
        return self.n

    def update(self, eid, fields):
        self.events[eid].update(fields)

    def get(self, eid):
        return dict(self.events[eid]) if eid in self.events else None


class Lifecycle:
    """Persistence, hysteresis, cooldown, escalation, unresolved-on-data-loss. One open event per rule and scope."""

    def __init__(self, store, scope="real"):
        self.store, self.scope = store, scope
        self.st: Dict[str, Dict[str, Any]] = {}

    def _s(self, rid):
        return self.st.setdefault(rid, {"abn_since": None, "norm_since": None})

    def step(self, results: Dict[str, Dict[str, Any]], now: float, cfg: Dict[str, Any], op: Optional[str]) -> List[Dict[str, Any]]:
        opened = self.store.open_events(self.scope)
        cooldown = _num(cfg.get("alert_cooldown_s")) or 300.0
        rules_cfg = cfg.get("alert_rules") or {}
        for rid, res in results.items():
            rule = RULE_BY_ID[rid]
            s = self._s(rid)
            ev = opened.get(rid)
            t = res.get("data_t") or now
            state = res["state"]
            if ev is not None and ev.get("unresolved_since") and state in ("normal", "hold", "idle"):
                evd = dict(ev.get("evidence") or {})
                evd["steps"] = list(evd.get("steps") or []) + [{"t": now, "what": "data available again"}]
                self.store.update(ev["id"], {"unresolved_since": None, "unresolved_reason": None, "evidence": evd, "updated_t": now})
                ev = dict(ev, unresolved_since=None, evidence=evd)
            if state == "abnormal":
                s["norm_since"] = None
                s["abn_since"] = s["abn_since"] if s["abn_since"] is not None else t
                sev = res.get("severity") or rule["severity"]
                if ev is None:
                    if t - s["abn_since"] >= rule["persist_s"]:
                        last_clear = self.store.last_cleared(self.scope, rid)
                        quiet = last_clear is not None and now - last_clear < cooldown and sev != "critical"
                        evt = {"scope": self.scope, "rule_id": rid, "title": res.get("title") or rule["title"], "kind": rule["kind"], "severity": sev,
                               "state": "active", "operation": op, "value": _r(res.get("value"), 3), "unit": res.get("unit"), "ref": res.get("ref"),
                               "evidence": {**(res.get("evidence") or {}), "rule_version": RULE_VERSION, "steps": [{"t": now, "what": f"raised ({sev})"}]},
                               "instruction": (rules_cfg.get(rid) or {}).get("instruction") or INSTRUCTION_DEFAULT,
                               "data_t": t, "raised_t": now, "abnormal_since": s["abn_since"], "notify": not quiet, "peak": _r(res.get("value"), 3),
                               "ack_t": None, "ack_by": None, "ack_comment": None, "cleared_t": None, "clear_reason": None, "unresolved_since": None,
                               "group": rule.get("group"), "sensor": rule.get("sensor"), "updated_t": now}
                        try:
                            self.store.insert(evt)
                        except Exception:
                            pass
                else:
                    upd = {"value": _r(res.get("value"), 3), "ref": res.get("ref"), "data_t": t, "unresolved_since": None, "updated_t": now,
                           "title": res.get("title") or ev["title"]}
                    v = res.get("value")
                    if v is not None and (ev.get("peak") is None or abs(v) > abs(ev["peak"])):
                        upd["peak"] = _r(v, 3)
                    evd = dict(ev.get("evidence") or {})
                    steps = list(evd.get("steps") or [])
                    evd.update(res.get("evidence") or {})
                    if SEV_RANK[sev] > SEV_RANK[ev["severity"]]:
                        upd["severity"] = sev
                        upd["notify"] = True
                        upd["state"] = "active"          # a new severity level is notified again even if acknowledged
                        steps.append({"t": now, "what": f"escalated to {sev}: value passed the approved {sev} level"})
                    esc_after = _num((rules_cfg.get(rid) or {}).get("escalate_after_s"))
                    if esc_after and ev["severity"] == "warning" and "persist_escalated" not in evd and now - ev["raised_t"] >= esc_after:
                        upd["severity"] = "critical"
                        upd["notify"] = True
                        upd["state"] = "active"
                        evd["persist_escalated"] = True
                        steps.append({"t": now, "what": f"escalated to critical: still active after {esc_after:g} s"})
                    evd["steps"] = steps
                    upd["evidence"] = evd
                    self.store.update(ev["id"], upd)
            elif state in ("normal", "idle", "off"):
                s["abn_since"] = None
                if ev is not None:
                    s["norm_since"] = s["norm_since"] if s["norm_since"] is not None else t
                    if t - s["norm_since"] >= rule["clear_s"] or state == "off":
                        reason = {"normal": "condition back inside the clear level", "idle": "operation changed (" + (res.get("reason") or "") + ")",
                                  "off": "rule switched off"}[state]
                        evd = dict(ev.get("evidence") or {})
                        evd["steps"] = list(evd.get("steps") or []) + [{"t": now, "what": "cleared: " + reason}]
                        self.store.update(ev["id"], {"state": "cleared", "cleared_t": now, "clear_reason": reason, "evidence": evd, "updated_t": now})
                else:
                    s["norm_since"] = None
            elif state == "hold":
                s["norm_since"] = None
            elif state == "unavailable":
                s["abn_since"] = s["norm_since"] = None
                if ev is not None and not ev.get("unresolved_since"):
                    evd = dict(ev.get("evidence") or {})
                    evd["steps"] = list(evd.get("steps") or []) + [{"t": now, "what": "unresolved - data unavailable: " + (res.get("reason") or "")}]
                    self.store.update(ev["id"], {"unresolved_since": now, "unresolved_reason": res.get("reason"), "evidence": evd, "updated_t": now})
        self._group_escalation(now)
        return list(self.store.open_events(self.scope).values())

    def _group_escalation(self, now):
        opened = list(self.store.open_events(self.scope).values())
        for e in opened:
            if not e.get("group") or (e.get("evidence") or {}).get("group_escalated"):
                continue
            others = [o for o in opened if o["id"] != e["id"] and o.get("group") == e["group"] and o.get("sensor") != e.get("sensor")
                      and abs(o["raised_t"] - e["raised_t"]) <= GROUP_WINDOW_S]
            if others:
                sev = "critical" if e["severity"] == "warning" else e["severity"]
                evd = dict(e.get("evidence") or {})
                evd["group_escalated"] = True
                evd["independent_evidence"] = [{"id": o["id"], "title": o["title"], "sensor": o.get("sensor")} for o in others]
                evd["steps"] = list(evd.get("steps") or []) + [{"t": now, "what": f"escalated to {sev}: {len(others) + 1} independent indicators ("
                                                               + ", ".join(o["title"] for o in others) + ")"}]
                self.store.update(e["id"], {"severity": sev, "notify": True, "state": "active" if sev != e["severity"] else e["state"], "escalated": f"{len(others) + 1} independent indicators", "evidence": evd, "updated_t": now})


def sort_key(e):
    return (-SEV_RANK.get(e["severity"], 0), 0 if e.get("escalated") else 1, -(e.get("raised_t") or 0))


def monitoring_status(ready, results):
    rows = []
    for rd in ready:
        res = results.get(rd["id"]) or {}
        st = res.get("state")
        status = ("on" if st in ("abnormal", "normal", "hold") else "suspended" if st in ("idle", "unavailable") else "off")
        rows.append({"id": rd["id"], "title": rd["title"], "phase": rd["phase"], "status": status, "reason": res.get("reason")})
    for u in UNAVAILABLE:
        rows.append({"id": u["id"], "title": u["title"], "phase": "-", "status": "unavailable", "reason": u["reason"]})
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in ("on", "suspended", "off", "unavailable")}
    return {"counts": counts, "rules": rows}
