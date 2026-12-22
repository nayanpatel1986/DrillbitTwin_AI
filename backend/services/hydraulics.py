"""Drilling hydraulics, ECD and hole-cleaning calculations (field units, read-only).

Methods (documented so results are reproducible):
- Rheology: power-law from Fann 600/300 readings (theta600 = 2*PV + YP, theta300 = PV + YP).
- Pressure losses: API RP 13D power-law approach with Reynolds-number dependent Fanning friction
  factor (laminar 16/Re pipe, 24/Re annulus; turbulent a/Re^b with a=(log n + 3.93)/50,
  b=(1.75 - log n)/7). dP/dL [psi/ft] = f * v^2 * rho / (25.81 * D).
- Bit: dP = Q^2 * rho / (10858 * TFA^2) (Cd 0.95); jet velocity = 0.32 * Q / TFA; HHP = dP * Q / 1714.
- ECD [ppg] = MW + annular loss / (0.052 * TVD[ft]).
- Slip velocity: Moore correlation; transport ratio Rt = 1 - vs/va;
  cuttings concentration Ca = qs / (qs + Q*Rt), qs [gpm] = ROP[ft/h] * Dh^2 / 1471.
Units: Q gpm, D in, rho ppg, v ft/s, P psi. Inputs missing -> result None with a reason.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

SG_TO_PPG = 8.33
PSI_TO_BAR = 0.0689476
FT = 0.3048


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def mud_ppg(mud: Dict[str, Any]) -> Optional[float]:
    sg = _num(mud.get("mud_weight_sg"))
    if sg is not None:
        return sg * SG_TO_PPG
    return _num(mud.get("mud_weight_ppg"))


def power_law(pv: float, yp: float) -> Tuple[float, float]:
    t600, t300 = 2 * pv + yp, pv + yp
    n = 3.32 * math.log10(t600 / t300)
    k = 5.11 * t300 / (511 ** n)  # dyne*s^n/cm2 * 100 -> "eq. cP" scale used below
    return n, k


def _mu_e_pipe(k, n, v, d):
    return 100 * k * (96 * v / d) ** (n - 1) * ((3 * n + 1) / (4 * n)) ** n


def _mu_e_ann(k, n, v, dh):
    return 100 * k * (144 * v / dh) ** (n - 1) * ((2 * n + 1) / (3 * n)) ** n


def _friction(re, n, annulus):
    lam = (24.0 if annulus else 16.0) / re
    a = (math.log10(n) + 3.93) / 50
    b = (1.75 - math.log10(n)) / 7
    turb = a / re ** b
    crit = 3470 - 1370 * n
    return (lam, "laminar") if re < crit else (turb, "turbulent")


def pipe_loss(q, rho, n, k, d_in, length_ft):
    v = 0.408 * q / d_in ** 2
    mu = _mu_e_pipe(k, n, v, d_in)
    re = 928 * rho * v * d_in / mu
    f, regime = _friction(re, n, False)
    return f * v ** 2 * rho / (25.81 * d_in) * length_ft, v, regime


def ann_loss(q, rho, n, k, d_hole, d_pipe, length_ft):
    dh = d_hole - d_pipe
    v = 0.408 * q / (d_hole ** 2 - d_pipe ** 2)
    mu = _mu_e_ann(k, n, v, dh)
    re = 928 * rho * v * dh / mu
    f, regime = _friction(re, n, True)
    return f * v ** 2 * rho / (25.81 * dh) * length_ft, v, regime, mu


def moore_slip(va_fts, rho, n, k, d_hole, d_pipe, ds_in, rho_s):
    """Moore slip velocity (ft/s). k converted to field 'consistency index' (eq cP)."""
    kc = k * 100  # consistency index in equivalent cP (Bourgoyne)
    mu_a = (kc / 144) * ((d_hole - d_pipe) / max(va_fts, 1e-6)) ** (1 - n) * ((2 + 1 / n) / 0.0208) ** n
    mu_a = max(mu_a, 1.0)
    vs = 1.54 * math.sqrt(ds_in * (rho_s - rho) / rho)  # turbulent guess
    for _ in range(3):
        re = 928 * rho * vs * ds_in / mu_a
        if re > 300:
            vs = 1.54 * math.sqrt(ds_in * (rho_s - rho) / rho)
        elif re > 3:
            vs = 2.90 * ds_in * (rho_s - rho) ** 0.667 / (rho ** 0.333 * mu_a ** 0.333)
        else:
            vs = 82.87 * ds_in ** 2 * (rho_s - rho) / mu_a
    return vs, mu_a


def tvd_at(md: float, surveys: List[Dict[str, float]]) -> Tuple[Optional[float], str]:
    """Minimum-curvature TVD from accepted surveys (or planned stations); vertical above the first."""
    pts = sorted([(s["md"], s["inc"], s.get("azi") or 0.0) for s in surveys if _num(s.get("md")) is not None and _num(s.get("inc")) is not None])
    if not pts:
        return md, "vertical assumed (no surveys)"
    tvd, prev = 0.0, (0.0, 0.0, 0.0)
    for md2, inc2, azi2 in pts + [(md, None, None)]:
        md1, inc1, azi1 = prev
        if md2 > md:
            md2 = md
        if inc2 is None:
            inc2, azi2 = inc1, azi1
        dmd = md2 - md1
        if dmd <= 0:
            prev = (md2, inc2, azi2)
            continue
        i1, i2, a1, a2 = map(math.radians, (inc1, inc2, azi1, azi2))
        cos_dl = math.cos(i2 - i1) - math.sin(i1) * math.sin(i2) * (1 - math.cos(a2 - a1))
        dl = math.acos(max(-1.0, min(1.0, cos_dl)))
        rf = 1.0 if dl < 1e-9 else 2 / dl * math.tan(dl / 2)
        tvd += dmd / 2 * (math.cos(i1) + math.cos(i2)) * rf
        prev = (md2, inc2, azi2)
        if md2 >= md:
            break
    return tvd, f"minimum curvature from {len(pts)} survey(s)"


def compute(state: Dict[str, Any]) -> Dict[str, Any]:
    """state: md, q_gpm, spp_psi, rop_mph, mud{...}, string{...}, hole_in, casing_id_in, casing_shoe_md,
    tvd_m, cuttings{ds_in, sg}. Returns results + list of missing inputs."""
    missing = []
    mud, st = state.get("mud") or {}, state.get("string") or {}
    rho = mud_ppg(mud)
    from services.well_mgmt import rheology
    rh = rheology(mud)
    q, md, hole = _num(state.get("q_gpm")), _num(state.get("md")), _num(state.get("hole_in"))
    dp_od, dp_id = _num(st.get("dp_od_in")), _num(st.get("dp_id_in"))
    dc_od, dc_id = _num(st.get("dc_od_in")), _num(st.get("dc_id_in"))
    bha_len = _num(st.get("bha_length_m"))
    tfa = _num(st.get("tfa_in2"))
    for name, val in [("mud weight (mud check)", rho), ("rheology: PV/YP or Fann 600/300 (mud check)", rh["available"] or None), ("flow in", q), ("measured depth", md),
                      ("hole / bit size", hole), ("drill pipe OD/ID (bit/BHA record)", dp_od and dp_id), ("collar OD/ID (bit/BHA record)", dc_od and dc_id),
                      ("BHA length (bit/BHA record)", bha_len)]:
        if val is None:
            missing.append(name)
    out: Dict[str, Any] = {"missing": missing, "method": "API RP 13D power law (pipe θ600/θ300, annulus θ100/θ3 when measured); Moore slip velocity; ECD at TVD; surface lines when configured"}
    if missing or q is None or q <= 0 or md is None or md <= 0:
        if q is not None and q <= 0 and not missing:
            out["note"] = "Pumps off: no circulating losses."
        return out
    n, k = rh["n_pipe"], rh["k_pipe"]
    n_a, k_a = rh["n_ann"], rh["k_ann"]
    md_ft = md / FT
    bha_ft = min(bha_len / FT, md_ft)
    dp_ft = md_ft - bha_ft
    casing_id = _num(state.get("casing_id_in"))
    shoe_ft = (_num(state.get("casing_shoe_md")) or 0) / FT if casing_id else 0
    # annular intervals: [length, hole/casing ID, pipe OD]
    intervals = []
    top = 0.0
    for length, pipe_od in ((dp_ft, dp_od), (bha_ft, dc_od)):
        bottom = top + length
        if casing_id and shoe_ft > top:
            cased = min(bottom, shoe_ft) - top
            if cased > 0:
                intervals.append((cased, casing_id, pipe_od))
            if bottom > shoe_ft:
                intervals.append((bottom - shoe_ft, hole, pipe_od))
        else:
            intervals.append((length, hole, pipe_od))
        top = bottom
    p_dp, v_dp, reg_dp = pipe_loss(q, rho, n, k, dp_id, dp_ft) if dp_ft > 0 else (0.0, None, None)
    p_dc, v_dc, reg_dc = pipe_loss(q, rho, n, k, dc_id, bha_ft)
    p_ann, ann_detail = 0.0, []
    for length, d2, d1 in intervals:
        if d2 <= d1:
            out["note"] = "Annulus geometry invalid (pipe OD >= hole ID)."
            return out
        dp_, va, reg, mu = ann_loss(q, rho, n_a, k_a, d2, d1, length)
        p_ann += dp_
        ann_detail.append({"length_m": round(length * FT, 1), "d_hole_in": d2, "d_pipe_in": d1, "va_mps": round(va * FT, 3), "regime": reg, "loss_psi": round(dp_, 1)})
    p_bit = q ** 2 * rho / (10858 * tfa ** 2) if tfa else None  # nozzle Cd = 0.95
    jet = 0.32 * q / tfa if tfa else None
    spp_meas = _num(state.get("spp_psi"))
    p_surf, surf_detail = None, []
    lines = state.get("surface_lines") or []
    if lines:
        p_surf = 0.0
        for ln in lines:
            L, d = _num(ln.get("length_m")), _num(ln.get("id_in"))
            if not L or not d:
                continue
            ps, _v, _rg = pipe_loss(q, rho, n, k, d, L / FT)
            p_surf += ps
            surf_detail.append({"name": ln.get("name") or "line", "length_m": L, "id_in": d, "loss_psi": round(ps, 1)})
    p_model = p_dp + p_dc + p_ann + (p_bit or 0) + (p_surf or 0)
    tvd_m = _num(state.get("tvd_m")) or md
    ecd = rho + p_ann / (0.052 * tvd_m / FT)
    # hole cleaning uses the slowest OPEN-HOLE annular interval (cased intervals excluded when the casing ID is known)
    oh = [(a["va_mps"] / FT, a["d_pipe_in"]) for a, iv in zip(ann_detail, intervals) if iv[1] == hole] or [(a["va_mps"] / FT, a["d_pipe_in"]) for a in ann_detail]
    va_oh, oh_pipe = min(oh) if oh else (None, None)
    out.update({
        "n": round(n, 3), "k": round(k, 4), "n_ann": round(n_a, 3), "k_ann": round(k_a, 4), "rheology_source": rh["source"], "ann_rheology_source": rh["ann_source"],
        "surface_loss_psi": round(p_surf, 0) if p_surf is not None else None, "surface_lines": surf_detail,
        "mw_ppg": round(rho, 2), "mw_sg": round(rho / SG_TO_PPG, 3),
        "string_loss_psi": round(p_dp + p_dc, 0), "dp_loss_psi": round(p_dp, 0), "bha_loss_psi": round(p_dc, 0),
        "annulus_loss_psi": round(p_ann, 0), "bit_loss_psi": round(p_bit, 0) if p_bit is not None else None,
        "model_spp_psi": round(p_model, 0) if p_bit is not None else None,
        "measured_spp_psi": spp_meas, "unaccounted_psi": round(spp_meas - p_model, 0) if (spp_meas is not None and p_bit is not None) else None,
        "jet_velocity_fts": round(jet, 0) if jet else None,
        "hhp_bit": round(p_bit * q / 1714, 0) if p_bit is not None else None,
        "hhp_total": round(spp_meas * q / 1714, 0) if spp_meas is not None else None,
        "bit_hhp_pct": round(100 * p_bit / spp_meas, 1) if (p_bit is not None and spp_meas) else None,
        "hsi": round((p_bit * q / 1714) / (math.pi / 4 * hole ** 2), 2) if p_bit is not None else None,
        "ecd_ppg": round(ecd, 2), "ecd_sg": round(ecd / SG_TO_PPG, 3), "tvd_m": round(tvd_m, 1),
        "apl_gradient_ppg": round(ecd - rho, 3),
        "va_openhole_mps": round(va_oh * FT, 3) if va_oh else None,
        "va_min_mps": min((a["va_mps"] for a in ann_detail), default=None),
        "annulus": ann_detail, "pipe_velocity_mps": round(v_dp * FT, 2) if v_dp else None,
        "regimes": {"drill_pipe": reg_dp, "bha": reg_dc},
    })
    if p_bit is None:
        out["missing"].append("nozzle TFA (bit/BHA record) for bit loss and model SPP")
    # hole cleaning (open hole, around drill pipe if BHA shorter than open hole)
    cut = state.get("cuttings") or {}
    ds, sgs = _num(cut.get("ds_in")), _num(cut.get("sg"))
    rop = _num(state.get("rop_mph"))
    if ds and sgs and va_oh:
        d_pipe = oh_pipe
        vs, mu_a = moore_slip(va_oh, rho, n_a, k_a, hole, d_pipe, ds, sgs * SG_TO_PPG)
        rt = max(0.0, 1 - vs / va_oh)
        out.update({"slip_velocity_mps": round(vs * FT, 3), "transport_ratio": round(rt, 3), "apparent_viscosity_cp": round(mu_a, 1)})
        if rop is not None:
            qs = (rop / FT) * hole ** 2 / 1471
            ca = qs / (qs + q * rt) if rt > 0 else 1.0
            out.update({"cuttings_rate_gpm": round(qs, 2), "cuttings_conc_pct": round(100 * ca, 2)})
    else:
        out["cleaning_missing"] = "cuttings size and density (Configure › Targets & limits › Hole cleaning)"
    return out
