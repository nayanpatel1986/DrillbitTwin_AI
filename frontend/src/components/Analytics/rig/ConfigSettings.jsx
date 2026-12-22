import React, { useEffect, useMemo, useState } from 'react';
import { Badge, Card, Empty } from './RigShell';
import { api, apiErr, apiPut, useApiGet, useEffective } from './rigApi';
import { RIG_GROUPS, WELL_GROUPS, applyForm, changedFields, diffKeys, groupKeys, toForm } from './configFields';
import { fmtTime } from './format';

const TANKS = [['tank1', 'Tank 1'], ['tank2', 'Tank 2'], ['tank3', 'Tank 3'], ['trip_tank', 'Trip tank']];
const SECTION_COLS = [['size', 'Hole (in)'], ['av_min_mps', 'Min AV (m/s)'], ['cuttings_max_pct', 'Max cuttings (%)'], ['overbalance_min_sg', 'Min overbalance (sg)'], ['frac_margin_min_sg', 'Min frac margin (sg)']];
const RISKS = [['loss', 'Loss'], ['influx', 'Influx'], ['packoff', 'Packoff'], ['stuck', 'Stuck pipe']];

/**
 * Save part of the rig configuration. The backend stores exactly what it is sent as the new revision, so the latest
 * configuration is read first and only the given part is changed; the other tabs' values are kept.
 */
export async function saveConfigPart(rig, change) {
    const params = rig ? { rig } : {};
    const { data } = await api.get('/analytics/config', { params });
    const result = change(data.effective);
    if (result.error) throw new Error(result.error);
    await apiPut('/analytics/config', result.payload, params);
}

function SpecialEditor({ kind, value, onChange, ro }) {
    if (kind === 'active_tanks') return <fieldset className="ra-checks"><legend>Active system tanks</legend>{TANKS.map(([k, l]) => <label key={k}>
        <input type="checkbox" disabled={ro} checked={value.includes(k)} onChange={e => onChange(e.target.checked ? [...value, k] : value.filter(x => x !== k))} /> {l}</label>)}</fieldset>;
    if (kind === 'section_targets') return <>
        {value.length ? <div className="ra-table-wrap"><table className="ra-table"><thead><tr>{SECTION_COLS.map(([k, l]) => <th key={k}>{l}</th>)}{!ro && <th />}</tr></thead>
            <tbody>{value.map((r, i) => <tr key={i}>{SECTION_COLS.map(([k, l]) => <td key={k}>
                <input type="number" step="any" min="0" aria-label={`${l}, row ${i + 1}`} disabled={ro} value={r[k] ?? ''} style={{ width: '5.5em' }} onChange={e => onChange(value.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} /></td>)}
                {!ro && <td><button type="button" className="ra-link" onClick={() => onChange(value.filter((_, j) => j !== i))}>remove</button></td>}</tr>)}</tbody></table></div>
            : <p className="ra-foot">No section targets. The limits on this page apply to every section.</p>}
        {!ro && <div className="ra-actions"><button type="button" onClick={() => onChange([...value, { size: '' }])}>Add section</button></div>}
    </>;
    if (kind === 'risk_matrix') return <>
        <label className="ra-field"><span>Likelihood score bands<small>3 increasing values: Low | Moderate | High | Very High</small></span>
            <input disabled={ro} value={value.bands} placeholder="not configured" onChange={e => onChange({ ...value, bands: e.target.value })} /></label>
        {RISKS.map(([k, l]) => <label className="ra-field" key={k}><span>Consequence — {l}</span>
            <select disabled={ro} value={value.consequence[k] || ''} onChange={e => onChange({ ...value, consequence: { ...value.consequence, [k]: e.target.value || undefined } })}>
                <option value="">not set</option>{['Low', 'Moderate', 'High', 'Critical'].map(o => <option key={o}>{o}</option>)}</select></label>)}
        <label className="ra-field"><span>Method reference<small>document / approval</small></span>
            <input disabled={ro} maxLength={120} value={value.reference} placeholder="not set" onChange={e => onChange({ ...value, reference: e.target.value })} /></label>
    </>;
    return null;
}

const showValue = v => (v == null || v === '' || (typeof v === 'object' && !Object.keys(v).length) ? 'not set' : typeof v === 'object' ? JSON.stringify(v) : String(v));
// Targets are stored in one object: list each changed target under its own name.
const flat = cfg => { const { targets, ...rest } = cfg; return { ...rest, ...Object.fromEntries(Object.entries(targets || {}).map(([k, v]) => [`targets.${k}`, v])) }; };

export function History({ data, keys, labels }) {
    const revs = data.revisions || [];
    // Older revisions may hold only part of the values; the missing ones had their default.
    const full = r => flat({ ...data.defaults, ...r.payload });
    const rows = revs.map((r, i) => {
        const before = revs[i + 1];
        if (!before && r.revision > 1) return null;      // list is cut at 50: nothing to compare with
        const now = full(r), old = before ? full(before) : flat(data.defaults);
        return { r, now, changed: diffKeys(now, old).filter(k => keys.includes(k.split('.')[0])) };
    }).filter(x => x && x.changed.length);
    if (!rows.length) return null;
    return <Card title="Change history" info="Only revisions that changed values on this tab."><div className="ra-table-wrap ra-scroll-240"><table className="ra-table">
        <thead><tr><th>Rev</th><th>Status</th><th>Effective from</th><th>Until</th><th>By</th><th>Changed to</th></tr></thead>
        <tbody>{rows.map(({ r, now, changed }) => <tr key={r.id}><td>r{r.revision}</td><td><Badge tone={r.status === 'active' ? 'ok' : 'muted'}>{r.status}</Badge></td>
            <td>{fmtTime(r.effective_from, true)}</td><td>{fmtTime(r.effective_to, true)}</td><td>{r.created_by}</td>
            <td>{changed.map(k => `${labels[k] || k}: ${showValue(now[k])}`).join(' · ')}</td></tr>)}</tbody></table></div></Card>;
}

export function SaveBar({ data, mode, well, note, msg, ro, busy, count, onDiscard }) {
    const rev = data.active_revision;
    return <div className="ra-config-bar ra-save-bar">
        <span>Rig <strong>{data.rig.replace(/^rig:/, '')}</strong>{well && <> · Well <strong>{well}</strong></>} · {mode === 'demo' ? 'demo values, stored separately' : 'real configuration'}
            {' · '}{rev ? `revision r${rev.revision} from ${fmtTime(rev.effective_from, true)}` : 'defaults, nothing saved yet'}<br />{note}</span>
        {msg && <em className={`is-${msg.tone}`} role="status">{msg.text}</em>}
        {ro ? <Badge>Read only: administrators change these values</Badge> : <>
            {count > 0 && <Badge tone="info">{count} unsaved</Badge>}
            <button type="button" disabled={!count || busy} onClick={onDiscard}>Discard</button>
            <button type="submit" className="is-primary" disabled={!count || busy}>{busy ? 'Saving…' : 'Save changes'}</button></>}
    </div>;
}

function SettingsForm({ groups, note, onDirty, children }) {
    const { sel, role, mode, src } = useEffective();
    const q = useApiGet('/analytics/config', sel.rig ? { rig: sel.rig } : {}, [sel.rig]);
    const [edits, setEdits] = useState({});
    const [msg, setMsg] = useState(null);
    const [busy, setBusy] = useState(false);
    const saved = useMemo(() => (q.data ? toForm(q.data.effective, groups) : null), [q.data, groups]);
    const changed = saved ? changedFields({ ...saved, ...edits }, saved) : [];
    useEffect(() => { setEdits({}); setMsg(null); }, [sel.rig, mode]);
    useEffect(() => { onDirty(changed.length > 0); return () => onDirty(false); }, [changed.length]); // eslint-disable-line react-hooks/exhaustive-deps
    if (!saved) return <Empty>{q.error || 'Loading…'}</Empty>;

    const form = { ...saved, ...edits };
    const ro = role !== 'admin';
    const set = (k, v) => { setMsg(null); setEdits(e => ({ ...e, [k]: v })); };
    const save = async e => {
        e.preventDefault(); setMsg(null); setBusy(true);
        try {
            await saveConfigPart(sel.rig, effective => applyForm(effective, form, groups, changed));
            setEdits({}); setMsg({ tone: 'ok', text: 'Saved. In force from now; earlier periods keep the values they had.' }); q.reload();
        } catch (err) { setMsg({ tone: 'bad', text: err?.response ? apiErr(err) : err.message || 'Not saved.' }); } finally { setBusy(false); }
    };
    const keys = groupKeys(groups);
    const labels = { active_tanks: 'Active tanks', section_targets: 'Section targets', risk_matrix: 'Risk matrix', ...Object.fromEntries(groups.flatMap(g => g.fields.map(f => [f[0], f[1]]))) };
    const well = (src.data?.wells || []).find(w => w.ref === sel.well);
    const defaultOf = path => { const v = path.includes('.') ? null : q.data.defaults?.[path]; return v == null || typeof v === 'object' ? 'not set' : `default ${v}`; };
    return <form onSubmit={save}>
        <SaveBar data={q.data} mode={mode} well={note.showWell ? well?.name || 'none selected' : null} note={note.text} msg={msg} ro={ro} busy={busy} count={changed.length} onDiscard={() => { setEdits({}); setMsg(null); }} />
        <div className="ra-settings">
            {groups.map(g => {
                const unset = g.fields.filter(f => form[f[0]] === '').length;
                return <Card key={g.title} title={g.title} info={g.info} className={g.wide ? 'is-wide' : ''} action={unset > 0 && <Badge>{unset} not set</Badge>}><div className="ra-fields">
                    {g.fields.map(([k, l, u, type, options]) => <label className={`ra-field ${changed.includes(k) ? 'is-changed' : ''}`} key={k}><span>{l}{u !== '-' && <small>{u}</small>}</span>
                        {type === 'select' ? <select disabled={ro} value={form[k]} onChange={e => set(k, e.target.value)}>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>
                            : <input type={type === 'text' ? 'text' : 'number'} step="any" min="0" maxLength={type === 'text' && k !== 'flow_out_cal' ? (k === 'flow_out_cal_ref' ? 120 : 40) : undefined} disabled={ro} value={form[k]} placeholder={defaultOf(k)} onChange={e => set(k, e.target.value)} />}</label>)}
                    {g.special && <SpecialEditor kind={g.special} value={form[g.special]} ro={ro} onChange={v => set(g.special, v)} />}
                </div></Card>;
            })}
        </div>
        {children}
        <History data={q.data} keys={keys} labels={labels} />
    </form>;
}

export const WellSettings = ({ onDirty }) => <SettingsForm groups={WELL_GROUPS} onDirty={onDirty}
    note={{ showWell: true, text: 'Review at each new well, hole section or bit run. Values stay in force until changed; they do not reset when another well is selected.' }} />;
export const RigSettings = ({ tab, onDirty }) => <SettingsForm key={tab} groups={RIG_GROUPS[tab]} onDirty={onDirty}
    note={{ text: tab === 'Ratings & sensors' ? 'Change only when equipment or a sensor changes.' : 'How raw signals are turned into rig states and data checks. Changing these affects every page of Rig Analytics.' }} />;
