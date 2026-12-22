import React, { useEffect, useState } from 'react';
import { Badge, Card, Empty } from './RigShell';
import { apiErr, useApiGet, useEffective } from './rigApi';
import { History, SaveBar, saveConfigPart } from './ConfigSettings';
import { ALERT_FIELDS, changedFields } from './configFields';

// Operational alerts (Drilling Overview): the configuration path. Server = values as saved on THIS PC, with their source and
// prerequisites; edits are saved with "Save changes". A rule can be switched on only when everything it needs is set
// and an approver is named. Approved limits are never filled in automatically.
const ALERT_SELECT = { trip_pipe_fill: [['', 'Not set'], ['open', 'Open-end (pipe fills / drains)'], ['closed', 'Closed-end (float / wet)']] };
const ALERT_ELSEWHERE = { active_tanks: 'set in Targets & limits (trip tank NOT ticked)', slips_in_codes: 'set in Ratings & sensors' };
function alertValue(d, k) {
    if (k === 'active_tanks') return (d.active_tanks || []).length ? d.active_tanks.join(', ') : null;
    if (k === 'slips_in_codes') return String(d.slips_in_codes || '').trim() || null;
    return d[k] ?? null;
}
function AlertRulesCard({ d, setD, num, ro, savedAt }) {
    const q = useApiGet('/analytics/alerts/config', {}, [savedAt]);
    const rules = q.data?.rules || [];
    const rc = id => (d.alert_rules || {})[id] || {};
    const setRc = (id, patch) => setD(x => ({ ...x, alert_rules: { ...(x.alert_rules || {}), [id]: { ...((x.alert_rules || {})[id] || {}), ...patch } } }));
    const pre = q.data?.prerequisites || {};
    return <Card title="Operational alerts (Drilling Overview, beside the bit)" info="Each alert runs only when its approved settings are entered, its prerequisites are met and it is switched on with an approver named. Nothing is assumed: an empty setting keeps that alert off. Values and sources shown are this PC's saved configuration.">
        {q.error && <p className="ra-err">{q.error}</p>}
        <p className="ra-foot">Prerequisites on this PC: bit/BHA record with drill-pipe OD/ID: <b>{pre.string_record ? 'yes' : 'missing'}</b> · hook-load zero check: <b>{pre.hookload_zero || 'not checked yet'}</b>{pre.hookload_zero_detail ? ` (${pre.hookload_zero_detail})` : ''}.
            Torque, return-flow and model-based alerts stay unavailable: {(q.data?.unavailable || []).map(u => u.title).join(', ')}.</p>
        <div className="ra-table-wrap"><table className="ra-table ra-alerts-cfg"><thead><tr><th>Operational alert</th><th>Required setting (unit)</th><th>Value</th><th>Saved value / source</th><th>Missing</th><th>Ready</th><th>Switch on</th><th>Approved by / reference / operator instruction</th></tr></thead>
            <tbody>{rules.map(r => {
                const preOk = !r.missing.some(m => /record|Signal not mapped|zero check/.test(m));
                const canOn = preOk && !!(rc(r.id).approved_by || '').trim();   // the server still keeps it off until every setting is saved
                return r.settings.map((s_, i) => <tr key={r.id + s_.key}>
                    {i === 0 && <td rowSpan={r.settings.length}><b>{r.title}</b><br /><small>{r.phase} · {r.kind === 'limit' ? 'Limit exceeded' : 'Abnormal trend'}</small></td>}
                    <td>{s_.label} <small>({s_.unit})</small></td>
                    <td>{ALERT_ELSEWHERE[s_.key] ? <small>{alertValue(d, s_.key) || '--'} · {ALERT_ELSEWHERE[s_.key]}</small>
                        : ALERT_SELECT[s_.key] ? <select disabled={ro} value={d[s_.key] || ''} onChange={e => setD({ ...d, [s_.key]: e.target.value || null })}>{ALERT_SELECT[s_.key].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                            : <input type="number" step="any" min="0" disabled={ro} value={d[s_.key] ?? ''} placeholder="not set" onChange={e => num(s_.key, e.target.value)} />}</td>
                    <td><small>{s_.set ? `${Array.isArray(s_.value) ? s_.value.join(', ') : s_.value} · ${s_.source || ''}` : 'not set'}</small></td>
                    {i === 0 && <td rowSpan={r.settings.length}><small>{r.missing.length ? r.missing.join('; ') : '--'}</small></td>}
                    {i === 0 && <td rowSpan={r.settings.length}><Badge tone={r.ready ? 'ok' : 'warn'}>{r.ready ? 'Ready' : 'Not ready'}</Badge>{r.enabled && <><br /><Badge tone="ok">Enabled</Badge></>}</td>}
                    {i === 0 && <td rowSpan={r.settings.length}><input type="checkbox" disabled={ro || (!canOn && !rc(r.id).enabled)} checked={!!rc(r.id).enabled} title={canOn ? '' : 'Enter the required settings and the approver first'}
                        onChange={e => setRc(r.id, { enabled: e.target.checked })} /></td>}
                    {i === 0 && <td rowSpan={r.settings.length}><input disabled={ro} placeholder="approved by" value={rc(r.id).approved_by || ''} onChange={e => setRc(r.id, { approved_by: e.target.value })} />
                        <input disabled={ro} placeholder="reference (e.g. well programme section)" value={rc(r.id).reference || ''} onChange={e => setRc(r.id, { reference: e.target.value })} />
                        <input disabled={ro} placeholder="approved operator check (optional)" value={rc(r.id).instruction || ''} onChange={e => setRc(r.id, { instruction: e.target.value })} />
                        <input type="number" min="0" disabled={ro} placeholder="escalate to critical after (s, optional)" value={rc(r.id).escalate_after_s ?? ''} onChange={e => setRc(r.id, { escalate_after_s: e.target.value === '' ? null : Number(e.target.value) })} /></td>}
                </tr>);
            })}</tbody></table></div>
        <p className="ra-foot">"Saved value / source" and "Ready" update after saving. Method settings (freshness {q.data?.method?.alert_fresh_s ?? '--'} s, steady pump band {q.data?.method?.alert_pump_steady_pct ?? '--'} %,
            baseline stands {q.data?.method?.alert_baseline_stands ?? '--'}, cooldown {q.data?.method?.alert_cooldown_s ?? '--'} s) are detection settings, not limits.</p>
    </Card>;
}

const KEYS = Object.keys(ALERT_FIELDS);

export default function AlertSettings({ onDirty }) {
    const { sel, role, mode, src } = useEffective();
    const q = useApiGet('/analytics/config', sel.rig ? { rig: sel.rig } : {}, [sel.rig]);
    const [edits, setEdits] = useState({});
    const [msg, setMsg] = useState(null);
    const [busy, setBusy] = useState(false);
    useEffect(() => { setEdits({}); setMsg(null); }, [sel.rig, mode]);
    const saved = q.data?.effective;
    const changed = saved ? changedFields(edits, saved) : [];
    useEffect(() => { onDirty(changed.length > 0); return () => onDirty(false); }, [changed.length]); // eslint-disable-line react-hooks/exhaustive-deps
    if (!saved) return <Empty>{q.error || 'Loading…'}</Empty>;
    const d = { ...saved, ...edits };
    // Keep only what differs from the saved configuration, so a save never carries another tab's values.
    const setD = next => { setMsg(null); setEdits(prev => { const base = { ...saved, ...prev }; const all = typeof next === 'function' ? next(base) : next; return Object.fromEntries(changedFields(all, saved).map(k => [k, all[k]])); }); };
    const num = (k, v) => setD(x => ({ ...x, [k]: v === '' ? null : Number(v) }));
    const save = async e => {
        e.preventDefault(); setMsg(null);
        const pair = [['alert_overpull_t', 'alert_overpull_crit_t'], ['alert_slackoff_t', 'alert_slackoff_crit_t'], ['trip_dev_watch_m3', 'trip_dev_alert_m3']]
            .find(([lo, hi]) => typeof d[lo] === 'number' && typeof d[hi] === 'number' && d[lo] > d[hi]);
        if (pair) { setMsg({ tone: 'bad', text: `"${ALERT_FIELDS[pair[0]]}" must not exceed "${ALERT_FIELDS[pair[1]]}".` }); return; }
        setBusy(true);
        try {
            const patch = Object.fromEntries(changed.map(k => [k, edits[k]]));
            await saveConfigPart(sel.rig, effective => ({ payload: { ...effective, ...patch } }));
            setEdits({}); setMsg({ tone: 'ok', text: 'Saved. In force from now; earlier periods keep the values they had.' }); q.reload();
        } catch (err) { setMsg({ tone: 'bad', text: err?.response ? apiErr(err) : err.message || 'Not saved.' }); } finally { setBusy(false); }
    };
    const well = (src.data?.wells || []).find(w => w.ref === sel.well);
    const ro = role !== 'admin';
    return <form onSubmit={save}>
        <SaveBar data={q.data} mode={mode} well={well?.name || 'none selected'} msg={msg} ro={ro} busy={busy} count={changed.length} onDiscard={() => { setEdits({}); setMsg(null); }}
            note="Approved alert limits for this well. Review at each new well, hole section or BHA; they do not reset when another well is selected." />
        <AlertRulesCard d={d} setD={setD} num={num} ro={ro} savedAt={q.data} />
        <History data={q.data} keys={KEYS} labels={ALERT_FIELDS} />
    </form>;
}
