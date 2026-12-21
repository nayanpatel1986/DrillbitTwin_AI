"""Analytics Health (page 7): data confidence, analytics accuracy (agreement vs references),
sensor health and model performance.

Definitions (also returned in ``definitions``):
* Expected samples   = window / configured expected sampling interval (``health_expected_interval_s``).
* Completeness       = samples received / expected samples (capped at 100 %).
* Validity           = share of present buckets whose min/max stay inside the register range
                       (register min/max, else the plausible range of the signal type).
* Spike rate         = share of bucket-to-bucket changes with robust z (MAD of differences) > ``health_spike_z``.
* Signal quality     = completeness x validity x (1 - spike rate).
* Freshness          = age of the last sample at the window end <= ``health_stale_s``.
* Stuck              = exactly constant for >= ``health_stuck_s`` while the signal's process driver is
                       active (e.g. SPP / flow / SPM with pumps on, torque / RPM while rotating). A constant
                       reading without an active driver is valid and never flagged.
* Data confidence    = mean signal quality of the configured analytics-critical signals; freshness,
                       timestamp alignment and quality coverage are shown beside it and are not mixed in.
* Status             = Offline (no samples in window or stale - a communication state, not a sensor fault);
                       Faulty (validity < 95 % or stuck); Warning (completeness < 95 %, any invalid sample,
                       spikes or calibration overdue); Healthy; Unknown (< 10 samples of evidence).
* Agreement          = share of time-aligned sample pairs within the configured tolerance of a reference.
                       It is called ACCURACY only when the reference is independent (another measurement or a
                       manual record); model-vs-live comparisons are AGREEMENT.
"""
from __future__ import annotations

import math
import statistics
import time

PLAUSIBLE = {"hookload": (0, 600), "wob": (-5, 80), "rpm": (0, 300), "torque": (-5, 80), "spp": (0, 7500), "flow_in": (0, 2000), "flow_out_pct": (0, 100),
             "spm1": (0, 250), "spm2": (0, 250), "spm": (0, 500), "tank1": (0, 200), "tank2": (0, 200), "tank3": (0, 200), "trip_tank": (0, 30),
             "depth": (0, 10000), "bit_depth": (-5, 10000), "rop": (0, 300), "block": (-2, 60), "gas_lel": (0, 100), "gas_h2s": (0, 100), "air": (0, 250)}
DRIVER = {"spp": "pumps", "flow_in": "pumps", "spm1": "pumps", "spm2": "pumps", "spm": "pumps", "torque": "rotating", "rpm": "rotating",
          "hookload": "moving", "block": "moving"}
CRITICAL = ["hookload", "wob", "rpm", "torque", "spp", "flow_in", "flow_out_pct", "depth", "bit_depth", "block", "tank1", "tank2"]


def _r(v, d=1):
    return None if v is None else round(v, d)


def _pct(a, b, d=1):
    return round(100.0 * a / b, d) if b else None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


# ================================================================== sensors

def drivers(rows, cfg):
    """Driver state per canonical row time: pumps on, rotating, block moving."""
    out = {}
    prev = None
    for r in rows:
        mv = prev is not None and r.get("block") is not None and prev.get("block") is not None and abs(r["block"] - prev["block"]) > 0.3
        out[r["t"]] = {"pumps": (r.get("flow_in") or 0) > (cfg.get("flow_on") or 50) or (r.get("spm") or 0) > (cfg.get("spm_on") or 10),
                       "rotating": (r.get("rpm") or 0) > (cfg.get("rpm_on") or 10), "moving": mv}
        prev = r
    return out


def sensor_health(inv, fs, a, b, bucket, cfg, rows, now, calib):
    interval = cfg.get("health_expected_interval_s") or 1.0
    stale_s = max(cfg.get("health_stale_s") or 60.0, 2.5 * bucket)
    stuck_s = cfg.get("health_stuck_s") or 600.0
    spike_z = cfg.get("health_spike_z") or 8.0
    expected_total = max(1.0, (b - a) / interval)
    drv = drivers(rows, cfg)
    drv_t = sorted(drv)
    import bisect

    def driver_at(t, kind):
        if not drv_t:
            return None
        i = bisect.bisect_right(drv_t, t) - 1
        if i < 0 or t - drv_t[i] > 3 * bucket:
            return None
        return drv[drv_t[i]][kind]
    devices = {}
    for s in inv:
        devices.setdefault(s["device"], []).append(s)
    dev_silent = {d: all(sum((fs.get(x["tag"]) or {}).get("n") or [0]) == 0 for x in ss) for d, ss in devices.items()}
    out = []
    for s in inv:
        d = fs.get(s["tag"]) or {"t": [], "avg": [], "n": [], "min": [], "max": []}
        T, AV, N, MN, MX = d["t"], d["avg"], d["n"], d["min"], d["max"]
        received = float(sum(n for n in N if n))
        present = [i for i in range(len(T)) if N[i] and AV[i] is not None]
        lo, hi = (s.get("min"), s.get("max")) if s.get("min") is not None and s.get("max") is not None else PLAUSIBLE.get(s.get("kind") or "", (None, None))
        invalid = [i for i in present if lo is not None and ((MN[i] if MN[i] is not None else AV[i]) < lo or (MX[i] if MX[i] is not None else AV[i]) > hi)]
        valid_idx = [i for i in present if i not in set(invalid)]
        diffs = [AV[j] - AV[i] for i, j in zip(valid_idx, valid_idx[1:]) if T[j] - T[i] <= 2.5 * bucket]
        spikes = 0
        if len(diffs) >= 20 and not s.get("discrete") and s.get("kind") not in ("block",):
            # a spike is a single-bucket excursion that returns (opposite large changes), not a step or ramp
            mad = statistics.median([abs(x) for x in diffs]) * 1.4826 or statistics.pstdev(diffs) or 0.0
            if mad > 0:
                for k in range(1, len(valid_idx) - 1):
                    i0, i1, i2 = valid_idx[k - 1], valid_idx[k], valid_idx[k + 1]
                    if T[i2] - T[i0] > 5 * bucket:
                        continue
                    d1, d2 = AV[i1] - AV[i0], AV[i2] - AV[i1]
                    if abs(d1) / mad > spike_z and abs(d2) / mad > spike_z and d1 * d2 < 0 and abs(AV[i2] - AV[i0]) < 0.5 * abs(d1):
                        spikes += 1
        stuck = None
        drv_kind = DRIVER.get(s.get("kind") or "")
        if drv_kind and len(valid_idx) > 3:
            run0 = None
            for k, i in enumerate(valid_idx):
                const = MN[i] is not None and MX[i] is not None and MN[i] == MX[i] and (k == 0 or AV[i] == AV[valid_idx[k - 1]])
                active = driver_at(T[i], drv_kind)
                if const and active:
                    run0 = run0 if run0 is not None else T[i]
                    if T[i] - run0 + bucket >= stuck_s:
                        stuck = {"start": run0, "minutes": _r((T[i] - run0 + bucket) / 60, 0), "value": AV[i], "driver": drv_kind}
                else:
                    run0 = None
        last_t = (T[present[-1]] + bucket if present else None)
        last_t = min(last_t, b) if last_t else None
        age = (b - last_t) if last_t else None
        completeness = min(100.0, 100.0 * received / expected_total)
        validity = 100.0 * len(valid_idx) / len(present) if present else None
        spike_rate = 100.0 * spikes / max(1, len(diffs)) if diffs else 0.0
        quality = completeness * (validity or 0) / 100.0 * (1 - spike_rate / 100.0) if present else 0.0
        cal = calib.get(s["tag"])
        cal_status = "No record"
        if cal:
            due = cal.get("due_t")
            cal_status = "Overdue" if due and due < now else "Due soon" if due and due < now + 7 * 86400 else "Valid"
        reasons = []
        if not present:
            status = "Offline"
            reasons.append("no samples in window" + (" - whole device silent (communication; sensor fault not inferred)" if dev_silent.get(s["device"]) else ""))
            comm = "No data"
        elif age is not None and age > stale_s:
            status, comm = "Offline", "Stale"
            reasons.append(f"last sample {int(age)} s before window end (stale > {int(stale_s)} s)")
        elif received < 10:
            status, comm = "Unknown", "Receiving"
            reasons.append("fewer than 10 samples of evidence")
        else:
            comm = "Receiving"
            if (validity or 0) < 95 or stuck:
                status = "Faulty"
            elif completeness < 95 or invalid or spikes or cal_status == "Overdue":
                status = "Warning"
            else:
                status = "Healthy"
        if invalid:
            reasons.append(f"{len(invalid)} bucket(s) outside range {lo}..{hi} {s.get('unit') or ''}")
        if stuck:
            reasons.append(f"constant {round(stuck['value'], 3):g} for {stuck['minutes']:.0f} min while {stuck['driver']} active")
        if spikes:
            reasons.append(f"{spikes} spike(s) (robust z > {spike_z:g})")
        if present and completeness < 95:
            reasons.append(f"completeness {completeness:.1f} % of expected at {interval:g} s")
        if cal_status == "Overdue":
            reasons.append("calibration overdue")
        zeros = sum(1 for i in valid_idx if AV[i] == 0)
        const_note = None
        if present and not stuck and len({AV[i] for i in valid_idx}) == 1:
            const_note = "constant reading" + ("" if drv_kind else " - no process driver to test against, not flagged")
        out.append({**{k: s.get(k) for k in ("id", "tag", "name", "device", "protocol", "category", "unit", "address", "role", "kind", "derived", "simulated_scenario")},
                    "range": [lo, hi], "status": status, "communication": comm, "calibration": cal_status, "calibration_due": (cal or {}).get("due_t"),
                    "value": _r(AV[present[-1]], 3) if present else None, "last_t": last_t, "age_s": _r(age, 0),
                    "completeness_pct": _r(completeness, 1), "validity_pct": _r(validity, 1), "spike_rate_pct": _r(spike_rate, 2), "quality_pct": _r(quality, 1),
                    "received": int(received), "expected": int(expected_total), "invalid_buckets": len(invalid), "spikes": spikes, "zeros": zeros,
                    "stuck": stuck, "note": const_note or (f"{zeros} valid zero reading(s)" if zeros else None), "reasons": reasons})
    return out


def bins_for(a, b, nb=96):
    w = max(1.0, (b - a) / nb)
    return [(a + k * w, a + (k + 1) * w) for k in range(nb)], w


def bin_quality(inv, fs, a, b, cfg, critical=None):
    """Per time bin: per-sensor class (Good / Warning / Bad / Missing) and counts."""
    interval = cfg.get("health_expected_interval_s") or 1.0
    bins, w = bins_for(a, b)
    exp = max(1.0, w / interval)
    res = []
    for (x0, x1) in bins:
        res.append({"t": _r((x0 + x1) / 2, 0), "Healthy": 0, "Warning": 0, "Faulty": 0, "Offline": 0, "q": []})
    for s in inv:
        d = fs.get(s["tag"]) or {"t": [], "n": [], "avg": [], "min": [], "max": []}
        lo, hi = (s.get("min"), s.get("max")) if s.get("min") is not None and s.get("max") is not None else PLAUSIBLE.get(s.get("kind") or "", (None, None))
        got = [0.0] * len(bins)
        bad = [0] * len(bins)
        tot = [0] * len(bins)
        for t, n, av, mn, mx in zip(d["t"], d["n"], d["avg"], d["min"], d["max"]):
            k = int((t - a) / w)
            if 0 <= k < len(bins) and n:
                got[k] += n
                tot[k] += 1
                if lo is not None and av is not None and ((mn if mn is not None else av) < lo or (mx if mx is not None else av) > hi):
                    bad[k] += 1
        for k in range(len(bins)):
            comp = min(1.0, got[k] / exp)
            val = 1 - bad[k] / tot[k] if tot[k] else 0.0
            q = comp * val
            if critical is None or s.get("kind") in critical:
                res[k]["q"].append(q)
            cls = "Offline" if got[k] == 0 else "Faulty" if val < 0.95 else "Warning" if comp < 0.95 else "Healthy"
            res[k][cls] += 1
    for r in res:
        q = r.pop("q")
        m = sum(q) / len(q) if q else None
        r["quality_pct"] = _r(100 * m, 1) if m is not None else None
        r["class"] = None if m is None else "Good" if m >= 0.95 else "Warning" if m >= 0.80 else "Bad"
    return res, w


# ================================================================== accuracy / agreement

def _pairs_summary(pairs, tol, tol_kind, floor):
    """pairs: list of (t, live, ref). Near-zero references (|ref| < floor) are judged on absolute deviation only."""
    if not pairs:
        return None
    devs = [l - r for _, l, r in pairs]
    within = within2 = 0
    pct_err = []
    for _, l, r in pairs:
        dv = abs(l - r)
        lim = tol * abs(r) / 100.0 if tol_kind == "pct" else tol
        if tol_kind == "pct" and abs(r) < floor:
            lim = tol * floor / 100.0
        within += dv <= lim
        within2 += dv <= 2 * lim
        if abs(r) >= floor:
            pct_err.append(100.0 * dv / abs(r))
    n = len(pairs)
    mae = sum(abs(x) for x in devs) / n
    rmse = math.sqrt(sum(x * x for x in devs) / n)
    refs = [r for _, _, r in pairs]
    mr = sum(refs) / n
    ss_tot = sum((r - mr) ** 2 for r in refs)
    ss_res = sum((l - r) ** 2 for _, l, r in pairs)
    last = pairs[-1]
    return {"n": n, "mae": _r(mae, 3), "rmse": _r(rmse, 3), "bias": _r(sum(devs) / n, 3), "r2": _r(1 - ss_res / ss_tot, 3) if ss_tot > 0 and n >= 5 else None,
            "within_pct": _pct(within, n), "within2_pct": _pct(within2, n), "mape": _r(sum(pct_err) / len(pct_err), 2) if pct_err else None,
            "pct_valid": len(pct_err), "live": _r(last[1], 2), "ref": _r(last[2], 2), "diff": _r(last[1] - last[2], 2),
            "pct_err": _r(100.0 * abs(last[1] - last[2]) / abs(last[2]), 2) if abs(last[2]) >= floor else None}


def accuracy(rows, ops, cfg, records, wellbore, drillstring, a, b, simulated):
    from services.wellbore import _pump_output
    checks = []
    flow_on = cfg.get("flow_on") or 50
    from services.wellbore import active_bit_record
    from services import well_mgmt as _wm
    eq = active_bit_record(records, b) or max((r for r in records if r.get("kind") == "equipment" and (r.get("payload") or {}).get("liner_in")),
                                             key=lambda r: r.get("event_time") or 0, default=None)
    eqp = dict((eq or {}).get("payload") or {})
    rq = _wm.rig_equipment_at(records, b) or {}
    for k in ("liner_in", "stroke_in", "pump_eff_pct"):          # Records › Rig, pumps & surface lines takes precedence
        if rq.get(k):
            eqp[k] = rq[k]

    def add(key, label, unit, ref_type, independent, pairs, tol, tol_kind, floor, reason=None, tol_src="configured"):
        summ = _pairs_summary(pairs, tol, tol_kind, floor) if pairs else None
        if summ and summ["n"] < 5:
            reason, summ = f"only {summ['n']} aligned pair(s) (< 5)", None
        st = "No reference" if not summ else ("Within tolerance" if summ["within_pct"] >= 90 else "Partly outside" if summ["within_pct"] >= 70 else "Out of tolerance")
        checks.append({"key": key, "label": label, "unit": unit, "reference": ref_type, "independent": independent, "kind": "accuracy" if independent else "agreement",
                       "tolerance": tol, "tolerance_kind": tol_kind, "tolerance_source": tol_src, "status": st, "reason": reason if not summ else None,
                       "pairs": pairs, **(summ or {})})
    # 1. pump-calculated flow vs flow meter (two independent measurements)
    pairs = []
    if eqp.get("liner_in") and eqp.get("stroke_in") and eqp.get("pump_eff_pct"):
        for r in rows:
            if (r.get("flow_in") or 0) > flow_on and (r.get("spm1") is not None or r.get("spm") is not None):
                q = None
                if r.get("spm1") is not None and r.get("spm2") is not None:
                    q = (_pump_output(eqp, r["spm1"]) or 0) + (_pump_output(eqp, r["spm2"]) or 0)
                elif r.get("spm") is not None:
                    q = _pump_output(eqp, r["spm"])
                if q:
                    pairs.append((r["t"], r["flow_in"], q))
    add("flow_in", "Flow in (meter vs pump strokes)", "gpm", "pump strokes × liner × stroke × efficiency", True, pairs, cfg.get("acc_tol_flow_pct") or 5.0, "pct", 50.0,
        None if pairs else "needs pump liner, stroke and efficiency (Records › Rig, pumps & surface lines)")
    # 2. hook load in slips vs configured travelling block weight
    bw = _num(cfg.get("block_weight_t"))
    codes, thr = cfg.get("slips_in_codes"), cfg.get("slips_hookload_t")
    pairs = []
    if bw is not None and (codes or thr is not None):
        for r in rows:
            insl = (r.get("slips") in codes) if codes else (r.get("hookload") is not None and r["hookload"] < thr)
            if insl and r.get("hookload") is not None:
                pairs.append((r["t"], r["hookload"], bw))
    add("hookload", "Hook load in slips vs block weight", "t", "configured travelling block weight", True, pairs, cfg.get("acc_tol_block_t") or 2.0, "abs", 1.0,
        None if pairs else ("needs block weight" if bw is None else "needs slips status or threshold"))
    # 3. manual depth records vs sensor hole depth (crew-entered references)
    pairs = []
    times = [r["t"] for r in rows]
    import bisect
    for rec in records:
        if rec.get("kind") in ("mud_check", "event") and _num(rec.get("md")) is not None and a <= (rec.get("event_time") or 0) <= b:
            i = bisect.bisect_left(times, rec["event_time"])
            cand = [j for j in (i - 1, i) if 0 <= j < len(rows) and abs(rows[j]["t"] - rec["event_time"]) <= 120 and rows[j].get("depth") is not None]
            if cand:
                j = min(cand, key=lambda j: abs(rows[j]["t"] - rec["event_time"]))
                pairs.append((rec["event_time"], rows[j]["depth"], float(rec["md"])))
    add("depth", "Hole depth vs crew-recorded depth", "m", "manual records (mud checks / events) within ±2 min", True, pairs, cfg.get("acc_tol_depth_m") or 1.0, "abs", 1.0,
        None if pairs else "no crew records with depth in the period")
    # 4. sensor ROP vs depth-derived ROP (consistency, same depth sensor -> not independent)
    pairs = []
    drill = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
    j = 0
    for i in range(len(rows)):
        if ops[i] not in drill or rows[i].get("rop") is None or rows[i].get("depth") is None:
            continue
        while j < i and rows[i]["t"] - rows[j]["t"] > 300:
            j += 1
        if rows[i]["t"] - rows[j]["t"] >= 240 and all(ops[k] in drill for k in range(j, i + 1)) and rows[j].get("depth") is not None:
            der = (rows[i]["depth"] - rows[j]["depth"]) / (rows[i]["t"] - rows[j]["t"]) * 3600
            if der > 0:
                pairs.append((rows[i]["t"], _mean([rows[k]["rop"] for k in range(j, i + 1)]), der))
    add("rop", "ROP sensor vs depth-derived ROP", "m/hr", "derived from the depth sensor (consistency, not independent)", False, pairs[::3], cfg.get("acc_tol_rop_pct") or 15.0, "pct", 2.0)
    # 5. hydraulics model SPP vs measured SPP (agreement)
    pairs = [(s["t"], s["spp"], s["model_spp_psi"]) for s in (wellbore or {}).get("series") or [] if s.get("spp") is not None and s.get("model_spp_psi") is not None]
    add("spp", "SPP measured vs hydraulics model", "psi", "API RP 13D model (agreement, not accuracy)", False, pairs, cfg.get("acc_tol_spp_pct") or 10.0, "pct", 100.0,
        None if pairs else "hydraulics model inputs missing")
    # 6. torque & drag model hook load vs measured ROB hook load at connections
    pairs = [(d["t"], d["rob_t"], d["model_rob_t"]) for d in ((drillstring or {}).get("torque_drag") or {}).get("drag_series") or []
             if d.get("rob_t") is not None and d.get("model_rob_t") is not None]
    add("hookload_td", "ROB hook load vs torque & drag model", "t", "soft-string model (agreement, not accuracy)", False, pairs, cfg.get("acc_tol_td_pct") or 10.0, "pct", 5.0,
        None if pairs else "needs connections with rotating-off-bottom weight and the T&D model inputs")
    # trend per bin
    bins, w = bins_for(a, b, 48)
    trend = []
    for (x0, x1) in bins:
        row = {"t": _r((x0 + x1) / 2, 0)}
        for grp, flt in (("independent", lambda c: c["independent"]), ("model", lambda c: not c["independent"]), ("overall", lambda c: True)):
            n = wn = 0
            for c in checks:
                if not flt(c) or not c.get("n"):
                    continue
                for t, l, r in c["pairs"]:
                    if x0 <= t < x1:
                        n += 1
                        lim = c["tolerance"] * max(abs(r), 1e-9) / 100.0 if c["tolerance_kind"] == "pct" else c["tolerance"]
                        wn += abs(l - r) <= lim
            row[grp] = _pct(wn, n) if n else None
        trend.append(row)
    ind = [c for c in checks if c["independent"] and c.get("n")]
    tot = sum(c["n"] for c in ind)
    # each check weighs equally (a high-rate check must not dominate a sparse manual-record check)
    overall = {"within_pct": _r(sum(c["within_pct"] for c in ind) / len(ind), 1) if ind else None,
               "within2_pct": _r(sum(c["within2_pct"] for c in ind) / len(ind), 1) if ind else None, "pairs": tot, "checks": len(ind),
               "method": "mean over independent-reference checks of the share of aligned pairs within tolerance (equal weight per check)"}
    mod = [c for c in checks if not c["independent"] and c.get("n")]
    overall["agreement_pct"] = _r(sum(c["within_pct"] for c in mod) / len(mod), 1) if mod else None
    overall["agreement_checks"] = len(mod)
    vals = [x["overall"] for x in trend if x["overall"] is not None]
    stats = {"current": next((x["overall"] for x in reversed(trend) if x["overall"] is not None), None), "min": min(vals) if vals else None,
             "avg": _r(sum(vals) / len(vals), 1) if vals else None, "max": max(vals) if vals else None}
    for c in checks:
        c["sample"] = [{"t": _r(t, 0), "live": _r(l, 2), "ref": _r(r, 2)} for t, l, r in c["pairs"][:: max(1, len(c["pairs"]) // 200)]]
        c.pop("pairs")
    return {"checks": checks, "overall": overall, "trend": trend, "trend_stats": stats, "bin_s": w}


def _mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


# ================================================================== models

def evaluate_models(rows, ops, cfg, accuracy_block, timings, wellbore, an_events, truth, extrap_fn, theil_sen, simulated):
    """Registered (implemented) analytics models, their service state and evaluation."""
    chk = {c["key"]: c for c in accuracy_block["checks"]}
    syn = "SYNTHETIC GROUND TRUTH (demo) - not real-world validation"
    models = []

    def reg(mid, name, version, mtype, purpose, inputs, latency, state, metrics, validation, method):
        models.append({"id": mid, "name": name, "version": version, "type": mtype, "purpose": purpose, "inputs": inputs, "latency_ms": latency,
                       "service": state, "metrics": metrics, "validation": validation, "method": method})
    # operation classifier
    m = None
    if truth and truth.get("ops"):
        pairs = [(truth["ops"][i], ops[i]) for i in range(len(ops)) if truth["ops"][i] is not None]
        classes = sorted({t for t, _ in pairs})
        if pairs:
            acc = 100.0 * sum(1 for t, p in pairs if t == p) / len(pairs)
            f1s, precs, recs = [], [], []
            for c in classes:
                tp = sum(1 for t, p in pairs if t == c and p == c)
                fp = sum(1 for t, p in pairs if t != c and p == c)
                fn = sum(1 for t, p in pairs if t == c and p != c)
                pr = tp / (tp + fp) if tp + fp else 0.0
                rc = tp / (tp + fn) if tp + fn else 0.0
                precs.append(pr)
                recs.append(rc)
                f1s.append(2 * pr * rc / (pr + rc) if pr + rc else 0.0)
            m = {"kind": "classification", "accuracy_pct": _r(acc, 1), "precision_pct": _r(100 * sum(precs) / len(precs), 1),
                 "recall_pct": _r(100 * sum(recs) / len(recs), 1), "f1_pct": _r(100 * sum(f1s) / len(f1s), 1), "n": len(pairs), "classes": len(classes), "averaging": "macro"}
    reg("opclass", "Operation classifier", "rules v1 (hysteresis + smoothing)", "classification (rule-based)", "Activity, connections, trips (all pages)",
        ["hook load", "block", "bit depth", "hole depth", "RPM", "flow / SPM", "slips"], timings.get("analysis"), "Running" if ops else "No data", m,
        syn if m else "Not evaluated - needs labelled operations (e.g. crew-coded activity log)", "Primitive states with hysteresis, smoothed; connection / trip segmentation")
    # hydraulics
    c = chk.get("spp") or {}
    m = {"kind": "regression", "mae": c.get("mae"), "rmse": c.get("rmse"), "r2": c.get("r2"), "bias": c.get("bias"), "within_pct": c.get("within_pct"), "n": c.get("n"), "unit": "psi"} if c.get("n") else None
    reg("hydraulics", "Hydraulics (API RP 13D power law)", "v1", "regression (physics)", "Wellbore: ECD, losses, SPP model", ["flow", "mud check (MW, PV, YP)", "string geometry", "nozzles", "trajectory"],
        timings.get("wellbore"), "Running" if wellbore and wellbore.get("available") else "Missing inputs", m,
        "Compared with live SPP in this window (agreement); no independent validation; no training data" if m else "Not evaluated - model inputs missing",
        "Power-law rheology, Fanning friction, bit pressure drop; SPP = string + bit + annulus")
    c = chk.get("hookload_td") or {}
    m = {"kind": "regression", "mae": c.get("mae"), "rmse": c.get("rmse"), "r2": c.get("r2"), "bias": c.get("bias"), "within_pct": c.get("within_pct"), "n": c.get("n"), "unit": "t"} if c.get("n") else None
    reg("td", "Torque & drag (soft-string)", "v1 (Johancsik)", "regression (physics)", "Drillstring: drag, downhole torque", ["string components", "mud weight", "trajectory", "friction factors", "block weight"],
        timings.get("drillstring"), "Running" if m or timings.get("drillstring") else "Missing inputs", m,
        "Compared with measured ROB hook load at connections (agreement)" if m else "Not evaluated - needs friction factors, block weight and connections", "Buoyed soft-string, Coulomb friction")
    # anomaly detector
    m = None
    if truth and truth.get("episodes") is not None:
        eps = truth["episodes"]
        evs = [e for e in an_events if e["key"] in ("spp", "torque")]
        tp_e = [e for e in evs if any(e["start"] <= y + 300 and (e["end"] or e["start"]) >= x for x, y in eps)]
        det = [ep for ep in eps if any(e["start"] <= ep[1] + 300 and (e["end"] or e["start"]) >= ep[0] for e in evs)]
        if eps or evs:
            pr = len(tp_e) / len(evs) if evs else None
            rc = len(det) / len(eps) if eps else None
            m = {"kind": "classification", "precision_pct": _r(100 * pr, 1) if pr is not None else None, "recall_pct": _r(100 * rc, 1) if rc is not None else None,
                 "f1_pct": _r(100 * 2 * pr * rc / (pr + rc), 1) if pr and rc else None, "n": len(eps), "events": len(evs), "averaging": "event-level"}
    reg("anomaly", "Anomaly detector", "ROBUST-Z v1", "event detection", "Predictive: anomalies, risk trend", ["torque", "RPM", "flow", "SPP", "hook load", "WOB", "return flow"],
        timings.get("anomaly"), "Running" if ops else "No data", m, syn if m else "Not evaluated - needs labelled events", "Robust z vs same-operation baseline, persistence + hysteresis")
    # extrapolation backtest (time-split, out-of-sample)
    m = None
    errs = []
    drill = ("DRILLING_ROTARY", "DRILLING_SLIDE", "DRILLING_UNKNOWN")
    H = 30.0
    if rows:
        t_end = rows[-1]["t"]
        tk = rows[0]["t"] + 3 * 3600
        while tk <= t_end:
            fit_pts = [((r["t"] - (tk - H * 60)) / 60, r["spp"]) for r, o in zip(rows, ops) if tk - H * 60 - 5400 <= r["t"] <= tk - H * 60 and o in drill and r.get("spp") is not None]
            act = [r["spp"] for r, o in zip(rows, ops) if abs(r["t"] - tk) <= 120 and o in drill and r.get("spp") is not None]
            if len(fit_pts) >= 20 and act:
                f = theil_sen([p[0] for p in fit_pts], [p[1] for p in fit_pts])
                if f:
                    errs.append((tk, f[0] * H + f[1], sum(act) / len(act)))
            tk += 1800
    if len(errs) >= 3:
        mae = sum(abs(p - a) for _, p, a in errs) / len(errs)
        rmse = math.sqrt(sum((p - a) ** 2 for _, p, a in errs) / len(errs))
        m = {"kind": "regression", "mae": _r(mae, 1), "rmse": _r(rmse, 1), "n": len(errs), "unit": "psi", "horizon_min": H, "target": "SPP"}
    reg("extrap", "Parameter extrapolation", "Theil-Sen v1", "regression (time series)", "Predictive: parameter forecast", ["recent drilling samples"],
        timings.get("extrap"), "Running" if rows else "No data", m,
        f"Time-split backtest in this window: fit on 90 min, predict +{H:.0f} min SPP, compare with actual (fit data precedes evaluation)" if m else "Not evaluated - needs ≥ 3 drilling backtest points (≥ 3 h window)",
        "Robust linear trend with residual band")
    reg("stuck", "Stuck-pipe indicator score", "rules v1", "rule-based score", "Predictive: stuck pipe risk", ["wellbore indicators", "drag", "anomalies"],
        timings.get("predictive"), "Running" if ops else "No data", None, "Not evaluated - needs labelled stuck-pipe / tight-hole events", "Highest contributor level + 10 per additional raised contributor")
    for x in models:
        x["status"] = ("Faulty" if x["service"] == "Error" else "Warning" if x["service"] in ("Missing inputs", "No data") else
                       "Healthy" if x["metrics"] or x["service"] == "Running" else "Unknown")
        x["evaluated"] = bool(x["metrics"])
        x["synthetic"] = bool(x["metrics"]) and x["validation"] == syn
    return models


def sensitivity(state, compute):
    """One-at-a-time ±10 % local sensitivity of the hydraulics model SPP. Not causation; model-internal only."""
    base = compute(state).get("model_spp_psi")
    if not base:
        return []
    out = []
    for label, path in (("Flow rate", ("q_gpm",)), ("Mud weight", ("mud", "mud_weight_sg")), ("Plastic viscosity", ("mud", "pv_cp")), ("Yield point", ("mud", "yp_lb100ft2")),
                        ("Nozzle TFA", ("string", "tfa_in2")), ("Bit depth", ("md",)), ("Drill pipe ID", ("string", "dp_id_in"))):
        vals = []
        for f in (0.9, 1.1):
            s2 = {**state, "mud": dict(state.get("mud") or {}), "string": dict(state.get("string") or {})}
            tgt = s2
            for k in path[:-1]:
                tgt = tgt[k]
            v = _num(tgt.get(path[-1]))
            if v is None:
                break
            tgt[path[-1]] = v * f
            r = compute(s2).get("model_spp_psi")
            if r is None:
                break
            vals.append(r)
        if len(vals) == 2:
            out.append({"feature": label, "effect_pct": _r(100 * abs(vals[1] - vals[0]) / 2 / base, 1)})
    tot = sum(x["effect_pct"] for x in out) or 1
    for x in out:
        x["share_pct"] = _r(100 * x["effect_pct"] / tot, 0)
    return sorted(out, key=lambda x: -x["effect_pct"])


# ================================================================== assemble

def build(inv, fs, bucket, a, b, now, cfg, rows, ops, records, wellbore, drillstring, an, truth, timings, db_info, flow, simulated,
          extrap_fn, theil_sen, hyd_state=None, hyd_compute=None):
    t0 = time.time()
    calib = {}
    for r in records:
        if r.get("kind") == "calibration":
            p = r.get("payload") or {}
            tag = p.get("tag")
            if tag and (tag not in calib or (r.get("event_time") or 0) > calib[tag]["t"]):
                iv = _num(p.get("interval_days"))
                calib[tag] = {"t": r.get("event_time") or 0, "due_t": (r.get("event_time") or 0) + iv * 86400 if iv else None, "result": p.get("result")}
    sensors = sensor_health(inv, fs, a, b, bucket, cfg, rows, now, calib)
    physical = [s for s in sensors if not s.get("derived")]
    counts = {k: sum(1 for s in physical if s["status"] == k) for k in ("Healthy", "Warning", "Faulty", "Offline", "Unknown")}
    binq, bw = bin_quality([s for s in inv if not s.get("derived")], fs, a, b, cfg, set(CRITICAL))
    crit = [s for s in physical if s.get("kind") in CRITICAL]
    conf = _r(sum(s["quality_pct"] for s in crit) / len(crit), 1) if crit else None
    stale_s = max(cfg.get("health_stale_s") or 60.0, 2.5 * bucket)
    fresh = _pct(sum(1 for s in crit if s["age_s"] is not None and s["age_s"] <= stale_s), len(crit)) if crit else None
    future = flow.get("future_records", 0)
    comp = {"completeness_pct": _r(_mean([s["completeness_pct"] for s in crit]), 1), "validity_pct": _r(_mean([s["validity_pct"] for s in crit]), 1),
            "freshness_pct": fresh, "timestamp_alignment_pct": _pct(flow.get("records", 0) - future, flow.get("records", 0)) if flow.get("records") else None,
            "quality_coverage_pct": _pct(sum(1 for s in physical if s["received"] >= 10), len(physical)) if physical else None}
    dist = {"Good": 0.0, "Warning": 0.0, "Bad": 0.0}
    for x in binq:
        if x["class"]:
            dist[x["class"]] += bw
    # events from sensor bin transitions and device gaps
    events = []
    for g in flow.get("gaps", []):
        events.append({"t": g["start"], "event": f"Data stream interrupted ({int(g['duration_s'] // 60)} min)", "severity": "Warning", "source": "Telemetry"})
        if g["end"] < b:
            events.append({"t": g["end"], "event": "Data stream restored", "severity": "Info", "source": "Telemetry"})
    for s in physical:
        if s["stuck"]:
            events.append({"t": s["stuck"]["start"], "event": f"{s['name']}: constant while {s['stuck']['driver']} active ({s['stuck']['minutes']:.0f} min)", "severity": "Critical", "source": s["tag"]})
        if s["status"] == "Offline" and s["last_t"]:
            events.append({"t": s["last_t"], "event": f"{s['name']}: no update since this time", "severity": "Warning", "source": s["tag"]})
        if s["invalid_buckets"]:
            events.append({"t": b, "event": f"{s['name']}: {s['invalid_buckets']} out-of-range bucket(s) in period", "severity": "Warning", "source": s["tag"]})
        if s["calibration"] == "Overdue":
            events.append({"t": s["calibration_due"] or b, "event": f"{s['name']}: calibration overdue", "severity": "Warning", "source": s["tag"]})
    events.sort(key=lambda e: -e["t"])
    acc = accuracy(rows, ops, cfg, records, wellbore, drillstring, a, b, simulated)
    models = evaluate_models(rows, ops, cfg, acc, timings, wellbore, an.get("events") if an else [], truth, extrap_fn, theil_sen, simulated)
    sens = sensitivity(hyd_state, hyd_compute) if hyd_state and hyd_compute else []
    mlat = [m["latency_ms"] for m in models if m["latency_ms"] is not None]
    inputs = model_inputs(records, wellbore, physical, cfg, now)
    hyd_pairs = next((c.get("sample") for c in acc["checks"] if c["key"] == "spp"), []) or []
    timings["health"] = _r((time.time() - t0) * 1000, 0)
    insights = []
    if counts["Offline"]:
        insights.append(f"{counts['Offline']} sensor(s) offline or stale in this window (communication state).")
    if counts["Faulty"]:
        insights.append(f"{counts['Faulty']} sensor(s) with invalid or stuck data - see Sensor Health.")
    if comp["completeness_pct"] is not None:
        insights.append(f"Critical-signal completeness {comp['completeness_pct']:.1f} % of expected at {cfg.get('health_expected_interval_s') or 1:g} s sampling.")
    if flow.get("gaps"):
        insights.append(f"{len(flow['gaps'])} telemetry gap(s); longest {int(max(g['duration_s'] for g in flow['gaps']) // 60)} min.")
    if acc["overall"]["within_pct"] is None:
        insights.append("No independent reference available - accuracy not determined; model checks show agreement only.")
    insights.append("Model confidence and detection accuracy are not validated with real labelled outcomes.")
    return {
        "sensors": sensors, "counts": counts, "total_physical": len(physical), "derived_tags": len(sensors) - len(physical),
        "confidence": {"score": conf, "band": None if conf is None else "High" if conf >= 95 else "Medium" if conf >= 80 else "Low", "components": comp,
                       "critical": len(crit), "method": "Mean signal quality (completeness × validity × (1 − spike rate)) of the configured analytics-critical signals"},
        "bins": binq, "bin_s": bw, "distribution": [{"class": k, "s": _r(v, 0), "pct": _pct(v, b - a)} for k, v in dist.items()],
        "events": events[:60], "flow": {k: v for k, v in flow.items() if k != "gaps"}, "gaps": flow.get("gaps", []), "db": db_info,
        "accuracy": acc, "models": models, "sensitivity": sens, "model_inputs": inputs, "prediction_pairs": hyd_pairs,
        "timings_ms": timings, "insights": insights, "latency_avg_ms": _r(sum(mlat) / len(mlat), 0) if mlat else None,
        "settings": {k: cfg.get(k) for k in ("health_expected_interval_s", "health_stale_s", "health_stuck_s", "health_spike_z", "acc_tol_flow_pct", "acc_tol_block_t",
                                              "acc_tol_depth_m", "acc_tol_rop_pct", "acc_tol_spp_pct", "acc_tol_td_pct")},
        "definitions": {
            "completeness": "samples received / (window ÷ expected sampling interval), capped at 100 %",
            "validity": "share of present buckets whose min/max stay inside the register range (else the signal's plausible range)",
            "spike_rate": "share of bucket-to-bucket changes with robust z > spike threshold",
            "quality": "completeness × validity × (1 − spike rate)",
            "freshness": "last sample within the stale limit of the window end",
            "timestamp_alignment": "share of telemetry records not dated in the future (> 5 s ahead of the server clock)",
            "confidence": "mean quality of the configured analytics-critical signals (freshness, alignment and coverage shown separately, not mixed in)",
            "status": "Offline = no samples or stale (communication); Faulty = validity < 95 % or stuck; Warning = completeness < 95 %, invalid samples, spikes or calibration overdue; Unknown = < 10 samples",
            "stuck": "exactly constant for ≥ stuck time while its process driver (pumps / rotation / block movement) is active; constant readings without a driver are valid",
            "accuracy": "share of time-aligned pairs within tolerance of an INDEPENDENT reference; model comparisons are reported as agreement",
            "percent_error": "|live − reference| / |reference|; not computed when |reference| is below the check's floor (absolute deviation used)"},
    }


def model_inputs(records, wellbore, physical, cfg, now):
    def latest(kind):
        r = [x for x in records if x.get("kind") == kind]
        return max(r, key=lambda x: x.get("event_time") or 0) if r else None
    rows = []
    crit = [s for s in physical if s.get("kind") in CRITICAL]
    rows.append({"source": "Rig sensors (critical signals)", "detail": f"{sum(1 for s in crit if s['status'] == 'Healthy')} / {len(crit)} healthy",
                 "quality_pct": _r(_mean([s["quality_pct"] for s in crit]), 1), "missing_pct": _r(100 - (_mean([s["completeness_pct"] for s in crit]) or 0), 1) if crit else None,
                 "status": "Healthy" if crit and all(s["status"] == "Healthy" for s in crit) else "Warning" if crit else "Unknown"})
    for kind, label, max_age in (("mud_check", "Mud check", 86400), ("equipment", "Bit / BHA / pumps record", None), ("survey", "Surveys", None)):
        r = latest(kind)
        age = (now - r["event_time"]) if r and r.get("event_time") else None
        st = "Missing" if not r else ("Warning" if max_age and age and age > max_age else "Healthy")
        rows.append({"source": label, "detail": f"latest {int(age // 3600)} h ago" if age is not None else "none recorded", "quality_pct": None, "missing_pct": None, "status": st})
    miss = ((wellbore or {}).get("current") or {}).get("missing") or []
    rows.append({"source": "Hydraulics model inputs", "detail": "complete" if wellbore and wellbore.get("available") and not miss else ", ".join(miss) or "not available",
                 "quality_pct": None, "missing_pct": None, "status": "Healthy" if wellbore and wellbore.get("available") and not miss else "Warning"})
    lim = [k for k in ("connection_target_min", "torque_limit_knm", "drag_max_t", "trip_speed_limit_mps", "ff_open", "ff_cased", "block_weight_t") if cfg.get(k) is not None]
    rows.append({"source": "Approved limits & model settings", "detail": f"{len(lim)} / 7 set", "quality_pct": None, "missing_pct": None, "status": "Healthy" if len(lim) == 7 else "Warning"})
    return rows
