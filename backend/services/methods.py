"""Formula / model catalogue per page, with versions. Shown in the evidence drawer so every result names its method."""
METHODS = {
    "common": [
        ("Operation state", "Rule-based classifier on bit depth, hole depth, WOB, RPM, flow/SPM, SPP with hysteresis and minimum state duration", "classifier v3"),
        ("Validated footage", "Sum of hole-depth increases ≤ max step per sample, depth resets and gaps rejected", "footage v2"),
        ("Data quality", "Per-tag sample coverage, staleness (> 60 s), gaps (> gap limit), flat-line and spike checks", "quality v2"),
    ],
    "overview": [
        ("Drilling Intelligence Index", "Count of indicators within approved limits / indicators with inputs - not a probability", "index v1"),
        ("Interval ROP / on-bottom ROP", "footage ÷ elapsed time; footage while drilling ÷ drilling time", "rop v2"),
        ("ILT / efficiency", "duration above approved benchmark; benchmark time ÷ actual time", "rig-performance v2"),
    ],
    "drilling-performance": [
        ("On-bottom ROP", "validated footage while drilling ÷ drilling time", "rop v2"),
        ("MSE (Teale 1965)", "4·WOB/(π·d²) + 480·T·RPM/(d²·ROP) psi → MPa; needs bit size, torque unit and confirmed WOB/RPM units", "mse v2"),
        ("Depth of cut", "ROP ÷ (60·RPM) mm/rev", "doc v1"),
        ("Parameter associations", "least-squares sensitivity over comparable 1-m bins - association, not cause", "sensitivity v1"),
        ("Dysfunction indicators", "stick-slip index, torque-oscillation %, surge, flow instability vs approved thresholds", "dysfunction v1"),
    ],
    "wellbore": [
        ("Hydraulics / ECD", "API RP 13D power-law pipe & annulus losses, Fann 600/300 pipe and 100/3 annulus rheology", "hydraulics v3"),
        ("Cuttings transport", "Moore slip velocity, transport ratio, concentration from ROP and AV", "cuttings v2"),
        ("Flow balance", "flow in vs calibrated paddle return flow", "flow-balance v1"),
        ("Pump-stop flowback", "aligned pump stops vs P10–P90 envelope of ≥ 5 comparable stops", "flowback v1"),
    ],
    "drillstring": [
        ("Connections", "off-bottom interval between drilling periods, bit within limit of bottom, min/max duration, no boundary gap", "connections v3"),
        ("Connection phases", "bottom→slips, in slips, slips→bottom from slips codes or hook-load threshold", "phases v1"),
        ("Trips", "bit > trip limit off bottom; split at shallowest point into trip out / trip in; long stationary excluded", "trips v2"),
        ("Trip sheet", "stand length × open- or closed-end pipe area vs trip-tank change; refills excluded", "trip-sheet v1"),
        ("Torque & drag", "soft-string model (Johancsik) with entered friction factors, buoyed weights, surveys", "t&d v2"),
    ],
    "rig-performance": [
        ("Time base", "NPT records > ILT vs approved benchmarks > classified activity", "rig-performance v2"),
        ("Stand sheet", "per stand footage, on-bottom time, ROP, plan adherence, connection phases", "stand-sheet v1"),
    ],
    "predictive": [
        ("Risk indicators", "rule-based levels; score = max level + 10 per extra raised indicator - not a probability", "risk v1"),
        ("Trend extrapolation", "Theil–Sen slope over the window with an 80 % band - not validated", "extrapolation v1"),
        ("Anomalies", "robust z-score vs same-operation baseline", "robust-z v1"),
    ],
    "health": [("Sensor health / accuracy checks", "freshness, gaps, spikes, calibration records, model-vs-measurement comparisons", "health v2")],
    "reports": [("Reports", "same calculations as the pages for the report window in rig time", "reports v1")],
}

PAGE_TAGS = {
    "overview": ["depth", "bit_depth", "wob", "rpm", "torque", "spp", "flow_in", "hookload", "rop", "tank1", "tank2", "tank3"],
    "drilling-performance": ["depth", "bit_depth", "wob", "rpm", "torque", "spp", "flow_in", "rop"],
    "wellbore": ["depth", "bit_depth", "flow_in", "flow_out_pct", "spp", "tank1", "tank2", "tank3", "torque", "hookload"],
    "drillstring": ["depth", "bit_depth", "hookload", "block", "slips", "torque", "spp", "flow_in", "trip_tank"],
    "rig-performance": ["depth", "bit_depth", "wob", "rpm", "flow_in", "slips", "hookload"],
    "predictive": ["depth", "bit_depth", "wob", "rpm", "torque", "spp", "flow_in", "hookload"],
    "health": [], "reports": ["depth", "bit_depth", "wob", "rpm", "spp", "flow_in"],
}

PAGE_FEATURE = {"overview": "Overview", "drilling-performance": "Drilling Performance", "wellbore": "Wellbore Intelligence", "drillstring": "Drillstring",
                "rig-performance": "Rig Performance", "predictive": "Predictive", "health": "Analytics Health", "reports": "Reports"}
