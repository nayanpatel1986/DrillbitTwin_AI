import React, { useState } from 'react';
import RigShell, { Badge, Card, Empty, Kpi, Loading } from './RigShell';
import { apiErr, apiPost, useEffective, useRigAnalytics } from './rigApi';
import { Breakdown, OperationTimeline } from './charts';
import { OP_COLORS, fmt, fmtDur, fmtTime } from './format';

export const NPT_REASONS = ['Equipment repair - rig', 'Equipment repair - third party', 'Waiting on materials', 'Waiting on weather', 'Hole problem', 'Well control', 'Fishing', 'Other'];

export function NptForm({ onSaved }) {
    const { sel, role } = useEffective();
    const [form, setForm] = useState({ start: '', minutes: '', reason: NPT_REASONS[0], text: '', md: '' });
    const [msg, setMsg] = useState('');
    if (!['admin', 'operator'].includes(role)) return <p className="ra-foot">Only operators and administrators can record NPT.</p>;
    const save = async e => {
        e.preventDefault();
        const t = new Date(form.start).getTime() / 1000;
        if (!Number.isFinite(t) || !(Number(form.minutes) > 0)) return setMsg('Enter a start time and a duration.');
        try {
            await apiPost('/analytics/records', { kind: 'event', well: sel.well, event_time: t, md: form.md === '' ? null : Number(form.md),
                payload: { category: 'NPT', reason: form.reason, text: form.text || form.reason, duration_s: Number(form.minutes) * 60 } });
            setMsg('Saved.'); setForm({ ...form, text: '', minutes: '' }); onSaved?.();
        } catch (err) { setMsg(apiErr(err)); }
    };
    return <form className="ra-inline-form" onSubmit={save}>
        <label>Start<input type="datetime-local" value={form.start} onChange={e => setForm({ ...form, start: e.target.value })} required /></label>
        <label>Duration (min)<input type="number" min="1" value={form.minutes} onChange={e => setForm({ ...form, minutes: e.target.value })} required /></label>
        <label>Reason<select value={form.reason} onChange={e => setForm({ ...form, reason: e.target.value })}>{NPT_REASONS.map(r => <option key={r}>{r}</option>)}</select></label>
        <label>MD (m)<input type="number" step="any" value={form.md} onChange={e => setForm({ ...form, md: e.target.value })} /></label>
        <label className="ra-grow">Description<input value={form.text} onChange={e => setForm({ ...form, text: e.target.value })} /></label>
        <button type="submit">Add NPT event</button>{msg && <span>{msg}</span>}
    </form>;
}

export default function RigNpt({ part = 'all' }) {
    const PARTS = { summary: ['kpi', 'timeline'], npt: ['kpi', 'nptreason', 'nptevents'] };
    const show = k => part === 'all' || (PARTS[part] || []).includes(k);
    const { data, loading, error, refresh, selection } = useRigAnalytics();
    const npt = data?.npt_events || [];
    const nptS = npt.reduce((s, r) => s + (r.payload.duration_s || 0), 0);
    const byReason = npt.reduce((m, r) => { const k = r.payload.reason || 'Unspecified'; m[k] = (m[k] || 0) + (r.payload.duration_s || 0); return m; }, {});
    const totals = Object.fromEntries((data?.operation_totals || []).map(t => [t.op, t.duration_s]));
    const span = data ? data.stop - data.start : 0;
    const drilling = (totals.DRILLING_ROTARY || 0) + (totals.DRILLING_SLIDE || 0);
    return <RigShell title="Rig time & NPT" data={data} loading={loading} error={error} refresh={refresh} selection={selection}>
        <Loading data={data} loading={loading} error={error} />
        {data && <>
            {show('kpi') && <>
            <div className="ra-kpis">
                <Kpi label="Period" value={fmtDur(span)} sub={`${fmt(data.quality.coverage_pct, 0)}% covered by data`} />
                <Kpi label="Drilling time" value={fmtDur(drilling)} sub={span ? `${fmt(100 * drilling / span, 0)}% of period` : ''} />
                <Kpi label="Connection time" value={fmtDur(data.connections?.total_s)} sub={`${data.connections?.count || 0} connections`} />
                <Kpi label="NPT (recorded)" value={fmtDur(nptS)} sub={`${npt.length} event(s) entered by the crew`} info="NPT is only what people record with a reason. It is never inferred from sensor data." />
                <Kpi label="Unknown / no data" value={`${fmtDur(totals.UNKNOWN || 0)} / ${fmtDur(totals.NO_DATA || 0)}`} sub="Not classified" tone={(totals.NO_DATA || 0) > 0 ? 'warn' : undefined} />
                <Kpi label="Invisible lost time" value="Not calculated" sub="Needs approved performance targets" tone="muted" info="ILT compares actual against approved benchmark durations. None are configured, and none are invented." />
            </div>
            </>}
            <div className={part === 'all' ? 'ra-grid ra-grid-ov' : 'ra-grid'}>
                {show('timeline') && <>
                <Card title="Operation timeline & time breakdown" info="Classified from sensor data. Productive/non-productive is NOT inferred from these states.">
                    <OperationTimeline data={data} zoom={null} />
                    <Breakdown data={data} />
                </Card>
                </>}
                {show('nptreason') && <>
                <Card title="NPT by reason (recorded)">
                    {Object.keys(byReason).length ? <div className="ra-breakdown">{Object.entries(byReason).sort((a, b) => b[1] - a[1]).map(([k, v]) => <div key={k}>
                        <i style={{ background: OP_COLORS.CONNECTION }} /><span>{k}</span><b>{fmtDur(v)}</b><em>{nptS ? fmt(100 * v / nptS, 0) : 0}%</em></div>)}</div>
                        : <Empty>No NPT recorded in this period.</Empty>}
                </Card>
                </>}
            </div>
            {show('nptevents') && <>
            <Card title="NPT events" info="Entered in Records or below. Voided entries are kept in the audit history.">
                {npt.length ? <div className="ra-table-wrap"><table className="ra-table">
                    <thead><tr><th>Start</th><th>Duration</th><th>Reason</th><th>MD</th><th>Description</th><th>Entered by</th></tr></thead>
                    <tbody>{npt.map((r, i) => <tr key={i}><td>{fmtTime(r.event_time, true)}</td><td>{fmtDur(r.payload.duration_s)}</td><td>{r.payload.reason || '--'}</td>
                        <td>{fmt(r.md, 0)}</td><td className="ra-evidence">{r.payload.text}</td><td>{r.source === 'demo' ? <Badge tone="info">simulated</Badge> : r.created_by}</td></tr>)}</tbody>
                </table></div> : <Empty>No NPT events in the selected period.</Empty>}
                <NptForm onSaved={refresh} />
            </Card>
            </>}
        </>}
    </RigShell>;
}
