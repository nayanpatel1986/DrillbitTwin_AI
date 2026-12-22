// Which analytics settings belong to the well and which to the rig.
//   WELL_GROUPS  change with the well, hole section, bit or programme: reviewed often.
//   RIG_GROUPS   constants of the rig, its sensors and the detection rules: changed when equipment changes.
// Both are saved in the same rig configuration (revisioned), so every save sends the full configuration.
// Field = [key, label, unit, type?]. Groups may also hold a special editor (see ConfigSettings.jsx).

export const WELL_GROUPS = [
    { title: 'Approved targets', info: 'Only approved engineering values. Nothing is inferred from data or copied from GTO ranges.', fields: [
        ['targets.target_rop', 'Target ROP', 'm/hr'], ['connection_target_min', 'Approved connection target', 'min'],
        ['trip_rate_target_mph', 'Target trip rate incl. connections (ILT benchmark)', 'm/hr'], ['trip_speed_target_mps', 'Target string speed while tripping', 'm/s'],
        ['targets.max_trip_speed', 'Maximum trip speed', 'm/min'], ['optimization_goal', 'Optimization goal', 'shown on Predictive', 'text']] },
    { title: 'Current section', info: 'Review at every new hole section, bit run or direction change.', fields: [
        ['bit_diameter_in', 'Fallback bit diameter (if no bit record)', 'in'], ['vs_azimuth_deg', 'Vertical-section azimuth (used when no wellbore record sets it)', 'deg'],
        ['ff_cased', 'Friction factor, cased hole', '-'], ['ff_open', 'Friction factor, open hole', '-']] },
    { title: 'Mud window & wellbore limits', info: 'Approved limits. No indicator level is shown for a limit that is not set.', fields: [
        ['overbalance_min_sg', 'Minimum overbalance MW to pore pressure', 'sg'], ['frac_margin_min_sg', 'Minimum margin ECD to fracture gradient', 'sg'],
        ['spp_change_max_pct', 'SPP change at steady flow (30 min)', '%'], ['torque_change_max_pct', 'Torque change while rotating (30 min)', '%'],
        ['drag_max_t', 'Maximum drag (pick-up minus rotating off bottom)', 't']] },
    { title: 'Hole cleaning', fields: [['cuttings_ds_in', 'Cuttings size (equivalent diameter)', 'in'], ['cuttings_sg', 'Cuttings density', 'sg'],
        ['av_min_mps', 'Minimum open-hole annular velocity', 'm/s'], ['cuttings_max_pct', 'Maximum cuttings concentration', '%']] },
    { title: 'Mud volume & trip sheet', special: 'active_tanks', fields: [['volume_window_min', 'Volume change window', 'min'], ['volume_change_m3', 'Indicator when change exceeds', 'm³'],
        ['trip_dev_watch_m3', 'Trip sheet: cumulative deviation — watch', 'm³'], ['trip_dev_alert_m3', 'Trip sheet: cumulative deviation — alert', 'm³'],
        ['trip_pipe_fill', 'Pipe-fill assumption for expected displacement', 'open-end = steel only; closed-end = float / wet pull', 'select',
            [['', 'Not set (no deviation computed)'], ['open', 'Open-end (pipe fills / drains)'], ['closed', 'Closed-end (float / wet)']]]] },
    { title: 'Drilling dysfunction limits', info: 'Approved for the current bit and BHA. Indicators without a limit stay "no limit set".', fields: [
        ['doc_min_mmrev', 'Minimum depth of cut', 'mm/rev'], ['doc_max_mmrev', 'Maximum depth of cut', 'mm/rev'],
        ['ssi_watch', 'Surface stick-slip index — watch', '-'], ['ssi_alert', 'Surface stick-slip index — alert', '-'],
        ['tqosc_watch', 'Torque oscillation — watch', '%'], ['tqosc_alert', 'Torque oscillation — alert', '%'], ['vib_watch', 'Vibration RMS — watch', 'g'], ['vib_alert', 'Vibration RMS — alert', 'g'],
        ['surge_watch', 'Pressure surge index — watch', '-'], ['surge_alert', 'Pressure surge index — alert', '-'], ['flowinst_watch', 'Flow instability — watch', '%'], ['flowinst_alert', 'Flow instability — alert', '%']] },
    { title: 'Cost inputs', info: 'Used in scenarios only.', fields: [['cost_per_day', 'Spread cost per day', 'per day'], ['cost_currency', 'Cost currency label', 'e.g. USD, INR', 'text'], ['fuel_l_per_day', 'Fuel per drilling day', 'L/day']] },
    { title: 'Section targets', info: 'Approved targets per hole section (keyed by hole size). They override the limits on this page for that section.', special: 'section_targets', wide: true, fields: [] },
];

const RATINGS = [
    { title: 'Rig ratings', info: 'Equipment limits of this rig. Update after a derating or an equipment change.', fields: [['hookload_limit_t', 'Hook load limit (rig rating / derated)', 't'], ['spp_limit_psi', 'SPP limit (pump / surface rating)', 'psi'],
        ['torque_limit_knm', 'Surface torque limit (make-up / rig)', 'kNm'], ['trip_speed_limit_mps', 'String speed limit (surge/swab)', 'm/s'],
        ['block_weight_t', 'Travelling block + top drive weight', 't'], ['stand_length_m', 'Stand length', 'm']] },
    { title: 'Slips and torque signals', info: 'Confirm with the DAQ setup sheet.', fields: [['slips_in_codes', 'Slips status codes meaning "in slips"', 'comma separated, confirm with DAQ', 'text'], ['slips_hookload_t', 'In slips when hook load below (optional)', 't'],
        ['torque_unit', 'Torque tag unit (verified)', 'MSE stays off until set', 'select', [['', 'Not verified'], ['kNm', 'kN·m'], ['daNm', 'daN·m'], ['Nm', 'N·m'], ['ft-lbf', 'ft-lbf']]]] },
    { title: 'Return-flow paddle calibration', info: 'Verified calibration (paddle % → gpm). Without it, paddle % is shown separately and never compared with flow in.', fields: [
        ['flow_out_cal', 'Calibration points', 'paddle %:gpm, comma separated', 'text'], ['flow_out_cal_ref', 'Calibration reference', 'certificate, date, by', 'text']] },
];
const RULES = [
    { title: 'State detection', fields: [['on_bottom_enter_m', 'On bottom when bit is within', 'm'], ['on_bottom_exit_m', 'Off bottom when bit is more than', 'm'],
        ['wob_on', 'WOB on above', 't'], ['wob_off', 'WOB off below', 't'], ['rpm_on', 'Rotating above', 'rpm'], ['rpm_off', 'Not rotating below', 'rpm'],
        ['spm_on', 'Pumping above', 'spm'], ['spm_off', 'Pumps off below', 'spm'], ['flow_on', 'Flow on above', 'gpm'], ['flow_off', 'Flow off below', 'gpm'],
        ['spp_on', 'Pressure on above', 'psi'], ['spp_off', 'Pressure off below', 'psi'], ['bit_move_mpm', 'Bit moving above', 'm/min'], ['bit_move_off_mpm', 'Bit stopped below', 'm/min'], ['state_hold_s', 'Hold state through a missing reading for', 's'],
        ['bit_below_hole_tol_m', 'Bit deeper than hole depth = invalid beyond', 'm'], ['bit_stuck_s', 'Bit depth frozen if constant (block moving, out of slips) for', 's'],
        ['min_state_s', 'Minimum state duration', 's'], ['gap_s', 'Data gap after', 's'], ['kpi_min_classified_pct', 'Efficiency KPIs need classified time of at least', '% of period']] },
    { title: 'Sensor warnings', info: 'Shown on the Rig Analytics pages. Off until approved values are entered.', fields: [['warn_wob_over_hookload_t', 'Warn when WOB exceeds hook load by more than', 't, e.g. 2'],
        ['warn_wob_offbottom_t', 'Warn when WOB is above', 't, e.g. 5'], ['warn_wob_offbottom_m', '... with the bit off bottom more than', 'm, e.g. 3'],
        ['warn_return_zero_flow_lpm', 'Warn when return flow is 0 % while flow in is above', 'L/min, e.g. 500'], ['warn_return_zero_s', '... for at least', 's, e.g. 120']] },
    { title: 'Connections and trips', fields: [['connection_min_s', 'Shortest connection', 's'], ['connection_max_s', 'Longest connection', 's'], ['connection_max_offbottom_m', 'Max bit lift during connection', 'm'],
        ['connection_circ_split_s', 'Circulation before a connection counted separately after', 's'], ['trip_offbottom_m', 'Trip when bit more than', 'm off bottom'], ['trip_min_s', 'Minimum trip duration', 's'], ['long_stationary_s', 'Exclude stationary periods longer than', 's']] },
    { title: 'Depth & ROP validation', fields: [['max_rop_mph', 'Reject depth steps faster than', 'm/hr'], ['depth_reset_m', 'Depth reset when it drops by', 'm'], ['rop_bin_m', 'ROP vs depth interval', 'm']] },
    { title: 'Flow balance & flowback', fields: [['flow_balance_lag_s', 'Return-flow lag behind flow in', 's'], ['flow_balance_steady_s', 'Steady pump rate required for', 's'], ['flow_balance_tol_pct', 'Approved flow-balance tolerance', '%'],
        ['trip_tank_step_m3', 'Trip-tank step treated as refill / transfer', 'm³'], ['flowback_window_min', 'Flowback comparison window', 'min'], ['flowback_min_events', 'Comparable events needed for an envelope', 'events']] },
    { title: 'Anomaly detection', fields: [['anomaly_z_watch', 'Watch threshold |z|', '-'], ['anomaly_z_crit', 'Critical threshold |z|', '-'], ['anomaly_z_clear', 'Clear below |z|', '-'],
        ['anomaly_persist_s', 'Persistence to open / clear', 's'], ['anomaly_baseline_min', 'Baseline window (same operation)', 'min'], ['anomaly_guard_s', 'Ignore after operation change', 's'], ['forecast_horizon_min', 'Extrapolation horizon', 'min']] },
    { title: 'Dysfunction processing', fields: [['dysf_window_s', 'Indicator window', 's'], ['dysf_max_interval_s', 'Required sample interval (max)', 's'], ['dysf_persist_windows', 'Persistence to open/clear an event', 'windows']] },
    { title: 'Data-quality rules', fields: [['health_expected_interval_s', 'Expected sampling interval (collector)', 's'], ['health_stale_s', 'Stale after', 's'],
        ['health_stuck_s', 'Stuck: constant with driver active for', 's'], ['health_spike_z', 'Spike threshold (robust z)', '-']] },
    { title: 'Comparison tolerances', fields: [['acc_tol_flow_pct', 'Flow meter vs pump strokes', '%'], ['acc_tol_block_t', 'Hook load in slips vs block weight', 't'],
        ['acc_tol_depth_m', 'Hole depth vs crew record', 'm'], ['acc_tol_rop_pct', 'ROP sensor vs depth-derived', '%'], ['acc_tol_spp_pct', 'SPP vs hydraulics model', '%'], ['acc_tol_td_pct', 'ROB hook load vs T&D model', '%']] },
    { title: 'Risk matrix method', info: 'Approved likelihood / consequence method. Without it the matrix shows "not configured".', special: 'risk_matrix', fields: [] },
];
export const RIG_GROUPS = { 'Ratings & sensors': RATINGS, 'Detection rules': RULES };

// Settings of the Operational alerts tab. The trip-sheet limits are also on Targets & limits; both save the same value.
export const ALERT_FIELDS = {
    alert_rules: 'Alert switches and approvals', alert_spp_rise_pct: 'SPP rise', alert_spp_fall_pct: 'SPP drop', alert_spp_include_drilling: 'Also judge on-bottom drilling',
    alert_pit_change_m3: 'Active-pit change', alert_pit_window_min: 'Active-pit change window', trip_speed_limit_out_mps: 'Trip-out speed limit', trip_speed_limit_in_mps: 'Trip-in speed limit',
    alert_overpull_t: 'Overpull', alert_overpull_crit_t: 'Overpull, critical level', alert_slackoff_t: 'Slack-off', alert_slackoff_crit_t: 'Slack-off, critical level',
    trip_speed_limit_mps: 'String speed limit (both directions)', trip_pipe_fill: 'Pipe-fill assumption', trip_dev_watch_m3: 'Trip-tank deviation, watch', trip_dev_alert_m3: 'Trip-tank deviation, alert',
};
// Method constants kept out of the page on purpose (shown read-only on Operational alerts, or set by the server).
export const NOT_SHOWN = ['classify_lookback_s', 'alert_fresh_s', 'alert_pump_steady_pct', 'alert_pump_steady_s', 'alert_spp_baseline_min', 'alert_settle_s', 'alert_baseline_stands', 'alert_accel_skip_s', 'alert_cooldown_s'];

const SPECIAL_KEYS = ['active_tanks', 'section_targets', 'risk_matrix'];
const keyOf = path => path.split('.')[0];
export const groupKeys = groups => [...new Set(groups.flatMap(g => [...g.fields.map(f => keyOf(f[0])), ...(SPECIAL_KEYS.includes(g.special) ? [g.special] : [])]))];

// ---- page tabs
export const TAB_GROUPS = [
    { id: 'well', label: 'Well settings', hint: 'Set for each well, section or bit run', tabs: ['Targets & limits', 'Operational alerts', 'Well programme', 'Records', 'Well management', 'Offset wells'] },
    { id: 'rig', label: 'Rig constants', hint: 'Change only with rig, sensor or rule changes', tabs: ['Rig profile', 'Ratings & sensors', 'Detection rules'] },
    { id: 'system', label: 'System', hint: 'Guided setup, data source and input check', tabs: ['Quick setup', 'Data source', 'Requirements'] },
];
export const DEFAULT_TAB = 'Targets & limits';
const OLD_NAMES = { Thresholds: 'Detection rules' };       // names used by saved links before the page was split
export function resolveTab(name) {
    const tab = OLD_NAMES[name] || name;
    return TAB_GROUPS.some(g => g.tabs.includes(tab)) ? tab : null;
}
export const groupOf = tab => TAB_GROUPS.find(g => g.tabs.includes(tab));

// ---- form <-> configuration
const calText = cal => (cal || []).map(([a, b]) => `${a}:${b}`).join(', ');
export function toForm(effective, groups) {
    const form = {};
    groups.forEach(g => {
        g.fields.forEach(([path]) => {
            const [key, sub] = path.split('.');
            const v = sub ? effective[key]?.[sub] : effective[key];
            form[path] = key === 'flow_out_cal' ? calText(v) : key === 'slips_in_codes' ? (v || []).join(', ') : v == null ? '' : String(v);
        });
        if (g.special === 'active_tanks') form.active_tanks = [...(effective.active_tanks || [])];
        if (g.special === 'section_targets') form.section_targets = Object.entries(effective.section_targets || {}).map(([size, v]) => ({ size, ...v }));
        if (g.special === 'risk_matrix') form.risk_matrix = { bands: (effective.risk_matrix?.likelihood_bands || []).join(', '), consequence: { ...(effective.risk_matrix?.consequence || {}) }, reference: effective.risk_matrix?.reference || '' };
    });
    return form;
}
export const changedFields = (form, saved) => Object.keys(form).filter(k => JSON.stringify(form[k]) !== JSON.stringify(saved[k]));

const PAIRS = [['bit_move_off_mpm', 'bit_move_mpm'], ['on_bottom_enter_m', 'on_bottom_exit_m'], ['wob_off', 'wob_on'], ['rpm_off', 'rpm_on'], ['spm_off', 'spm_on'], ['flow_off', 'flow_on'], ['spp_off', 'spp_on'], ['connection_min_s', 'connection_max_s'],
    ['doc_min_mmrev', 'doc_max_mmrev'], ['trip_dev_watch_m3', 'trip_dev_alert_m3'], ['ssi_watch', 'ssi_alert'], ['tqosc_watch', 'tqosc_alert'], ['vib_watch', 'vib_alert'], ['surge_watch', 'surge_alert'], ['flowinst_watch', 'flowinst_alert'], ['anomaly_z_watch', 'anomaly_z_crit']];
const SECTION_KEYS = ['av_min_mps', 'cuttings_max_pct', 'overbalance_min_sg', 'frac_margin_min_sg'];
const list = text => String(text || '').split(/[,;\n]+/).map(x => x.trim()).filter(Boolean);

/** Put the edited fields on top of the current configuration. Returns { error } or { payload } (always the full configuration). */
export function applyForm(effective, form, groups, only = Object.keys(form)) {
    const next = { ...effective, targets: { ...(effective.targets || {}) } };
    const labels = Object.fromEntries(groups.flatMap(g => g.fields.map(f => [f[0], f[1]])));
    for (const g of groups) for (const [path, label, , type] of g.fields) {
        if (!only.includes(path)) continue;
        const raw = form[path];
        const [key, sub] = path.split('.');
        let v = raw === '' || raw == null ? null : raw;
        if (path === 'slips_in_codes') {
            const codes = list(raw).map(Number);
            if (codes.some(n => !Number.isFinite(n))) return { error: `${label}: enter numbers separated by commas.` };
            v = codes.length ? codes : null;
        } else if (path === 'flow_out_cal') {
            const cal = list(raw).map(x => x.split(':').map(Number));
            if (cal.length && (cal.length < 2 || cal.some(p => p.length !== 2 || p.some(n => !Number.isFinite(n))))) return { error: 'Paddle calibration: enter at least two pairs "paddle %:gpm", e.g. 0:0, 100:1600.' };
            v = cal.length ? cal : null;
        } else if (!type && v !== null) {
            v = Number(v);
            if (!Number.isFinite(v) || v < 0) return { error: `${label}: enter a number of 0 or more.` };
        }
        if (sub) next[key][sub] = v; else next[key] = v;
    }
    if (only.includes('active_tanks')) next.active_tanks = form.active_tanks;
    if (only.includes('section_targets')) next.section_targets = Object.fromEntries(form.section_targets.filter(r => Number(r.size) > 0)
        .map(r => [String(r.size), Object.fromEntries(SECTION_KEYS.filter(k => r[k] !== '' && r[k] != null).map(k => [k, Number(r[k])]))]));
    if (only.includes('risk_matrix')) {
        const { bands: text, consequence, reference } = form.risk_matrix;
        const bands = list(text).map(Number);
        const cons = Object.fromEntries(Object.entries(consequence).filter(([, v]) => v));
        if (bands.length && (bands.length !== 3 || !(bands[0] < bands[1] && bands[1] < bands[2]) || !Object.keys(cons).length)) return { error: 'Risk matrix: three increasing score bands (e.g. 25, 50, 75) and at least one consequence.' };
        next.risk_matrix = bands.length ? { likelihood_bands: bands, consequence: cons, reference: reference || null } : null;
    }
    for (const [lo, hi] of PAIRS) {
        if (!only.includes(lo) && !only.includes(hi)) continue;
        if (typeof next[lo] === 'number' && typeof next[hi] === 'number' && next[lo] > next[hi]) return { error: `"${labels[lo]}" must not exceed "${labels[hi]}".` };
    }
    return { payload: next };
}

/** Keys whose value differs between two saved revisions. */
export const diffKeys = (now = {}, before = {}) => [...new Set([...Object.keys(now), ...Object.keys(before)])].filter(k => JSON.stringify(now[k] ?? null) !== JSON.stringify(before[k] ?? null));
