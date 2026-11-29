import React, { useMemo, useState } from 'react';
import { CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Badge, Empty } from './RigShell';
import { OP_COLORS, STATUS_TONE, TREND_CHOICES, TREND_COLORS, fmt, fmtDur, fmtMs, fmtTime, isNum, signalMeta, tickTime } from './format';

const GRID = 'rgba(148, 163, 184, 0.10)';
const AXIS = '#8a9bb0';
const TOOLTIP = { backgroundColor: '#0f1724', border: '1px solid #2a3a50', borderRadius: 4, fontSize: 11, padding: '4px 8px' };

export function hasValues(rows, key) {
    return rows.some(row => isNum(row[key]));
}

// Drag across any chart to zoom all charts on the page.
export function useZoomDrag(setZoom) {
    const [drag, setDrag] = useState(null);
    const handlers = {
        onMouseDown: e => { if (e && isNum(e.activeLabel)) setDrag({ a: e.activeLabel, b: e.activeLabel }); },
        onMouseMove: e => { if (drag && e && isNum(e.activeLabel)) setDrag(d => ({ ...d, b: e.activeLabel })); },
        onMouseUp: () => {
            if (drag && Math.abs(drag.b - drag.a) > 5000) setZoom([Math.min(drag.a, drag.b), Math.max(drag.a, drag.b)]);
            setDrag(null);
        },
        onMouseLeave: () => setDrag(null),
    };
    const area = drag ? <ReferenceArea x1={drag.a} x2={drag.b} strokeOpacity={0} fill="#60a5fa" fillOpacity={0.15} /> : null;
    return [handlers, area];
}

export function domainFor(data, zoom) {
    if (zoom) return zoom;
    return [data.start * 1000, data.stop * 1000];
}

export function ZoomBar({ zoom, setZoom }) {
    if (!zoom) return <span className="ra-hint">Drag across a chart to zoom</span>;
    return <span className="ra-hint">Zoomed {fmtMs(zoom[0])} – {fmtMs(zoom[1])} <button type="button" className="ra-link" onClick={() => setZoom(null)}>Reset zoom</button></span>;
}

export function ParamPicker({ rows, value, onChange, max = 8 }) {
    const available = TREND_CHOICES.filter(key => hasValues(rows, key));
    return <div className="ra-params" role="group" aria-label="Trend parameters">
        {TREND_CHOICES.map(key => {
            const on = value.includes(key);
            const disabled = !available.includes(key) || (!on && value.length >= max);
            return <button key={key} type="button" aria-pressed={on} disabled={disabled && !on}
                title={!available.includes(key) ? 'No data in the selected period' : undefined}
                style={{ '--c': TREND_COLORS[key] }}
                onClick={() => onChange(on ? value.filter(k => k !== key) : [...value, key])}>{key === 'active_vol' ? 'Active vol' : key.replace(/_/g, ' ').replace('pct', '%')}</button>;
        })}
    </div>;
}

// One aligned panel per parameter, each with its own axis and unit; shared time axis + hover.
export function SyncTrends({ data, rows, params, zoom, setZoom, panelHeight = 74 }) {
    const [handlers, area] = useZoomDrag(setZoom);
    const domain = domainFor(data, zoom);
    const span = domain[1] - domain[0];
    if (!rows.length) return <Empty>No samples in the selected period.</Empty>;
    if (!params.length) return <Empty>Select at least one parameter.</Empty>;
    return <div className="ra-sync">
        {params.map((key, index) => {
            const meta = signalMeta(data, key);
            const last = index === params.length - 1;
            const present = hasValues(rows, key);
            const latest = [...rows].reverse().find(row => isNum(row[key]))?.[key];
            return <div className="ra-sync-row" key={key}>
                <div className="ra-sync-label" style={{ '--c': TREND_COLORS[key] }}>
                    <b>{meta.label}</b><span>{present ? fmt(latest, 1) : 'no data'} <small>{meta.unit}</small></span>
                </div>
                <div className="ra-sync-chart" style={{ height: panelHeight + (last ? 18 : 0) }}>
                    {present ? <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={rows} syncId="rig-trends" syncMethod="value" margin={{ top: 4, right: 8, bottom: 0, left: 0 }} {...handlers}>
                            <CartesianGrid stroke={GRID} vertical={false} />
                            <XAxis dataKey="t" type="number" domain={domain} allowDataOverflow scale="time" hide={!last}
                                tickFormatter={v => tickTime(v, span)} tick={{ fill: AXIS, fontSize: 10 }} stroke={GRID} minTickGap={40} height={18} />
                            <YAxis width={46} tick={{ fill: AXIS, fontSize: 10 }} stroke={GRID} domain={['auto', 'auto']} tickCount={3}
                                tickFormatter={v => Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(1)}k` : fmt(v, Math.abs(v) < 10 ? 1 : 0)} />
                            <Tooltip contentStyle={TOOLTIP} labelFormatter={v => fmtMs(v)} formatter={v => [`${fmt(v, 2)} ${meta.unit}`, meta.label]} isAnimationActive={false} />
                            <Line dataKey={key} stroke={TREND_COLORS[key]} dot={false} strokeWidth={1.4} isAnimationActive={false} connectNulls={false} />
                            {area}
                        </LineChart>
                    </ResponsiveContainer> : <div className="ra-sync-none">No data for {meta.label} in this period</div>}
                </div>
            </div>;
        })}
    </div>;
}

export function DepthChart({ data, rows, zoom, setZoom, height = 190 }) {
    const [handlers, area] = useZoomDrag(setZoom);
    const domain = domainFor(data, zoom);
    if (!hasValues(rows, 'depth') && !hasValues(rows, 'bit_depth')) return <Empty>Hole depth and bit depth are not available for this period.</Empty>;
    return <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
            <LineChart data={rows} margin={{ top: 6, right: 10, bottom: 0, left: 4 }} syncId="rig-trends" syncMethod="value" {...handlers}>
                <CartesianGrid stroke={GRID} />
                <XAxis dataKey="t" type="number" domain={domain} allowDataOverflow scale="time" tickFormatter={v => tickTime(v, domain[1] - domain[0])} tick={{ fill: AXIS, fontSize: 10 }} stroke={GRID} minTickGap={40} />
                <YAxis reversed width={52} tick={{ fill: AXIS, fontSize: 10 }} stroke={GRID} domain={['auto', 'auto']} tickFormatter={v => fmt(v, 0)} label={{ value: 'm', angle: -90, position: 'insideLeft', fill: AXIS, fontSize: 10 }} />
                <Tooltip contentStyle={TOOLTIP} labelFormatter={v => fmtMs(v)} formatter={(v, name) => [`${fmt(v, 2)} m`, name]} isAnimationActive={false} />
                <Line dataKey="depth" name="Hole depth" stroke={TREND_COLORS.depth} dot={false} strokeWidth={1.6} isAnimationActive={false} connectNulls={false} />
                <Line dataKey="bit_depth" name="Bit depth" stroke={TREND_COLORS.bit_depth} dot={false} strokeWidth={1.2} isAnimationActive={false} connectNulls={false} />
                {area}
            </LineChart>
        </ResponsiveContainer>
    </div>;
}

export function OperationTimeline({ data, zoom }) {
    const [a, b] = domainFor(data, zoom).map(v => v / 1000);
    const span = Math.max(1, b - a);
    const segments = (data.segments || []).filter(s => s.end > a && s.start < b);
    const gaps = (data.quality?.gaps || []).filter(g => g.end > a && g.start < b);
    return <div className="ra-timeline">
        <div className="ra-timeline-bar" aria-label="Operation timeline">
            {gaps.map((g, i) => <i key={`g${i}`} className="is-gap" style={{ left: `${(Math.max(g.start, a) - a) / span * 100}%`, width: `${(Math.min(g.end, b) - Math.max(g.start, a)) / span * 100}%` }} title={`No data: ${fmtDur(g.duration_s)}`} />)}
            {segments.map((s, i) => <i key={i} style={{ left: `${(Math.max(s.start, a) - a) / span * 100}%`, width: `${Math.max(0.15, (Math.min(s.end, b) - Math.max(s.start, a)) / span * 100)}%`, background: OP_COLORS[s.op] }}
                title={`${s.label}: ${fmtTime(s.start)} – ${fmtTime(s.end)} (${fmtDur(s.duration_s)})`} />)}
        </div>
        <div className="ra-timeline-axis">{[0, 0.25, 0.5, 0.75, 1].map(f => <span key={f}>{tickTime((a + span * f) * 1000, span * 1000)}</span>)}</div>
    </div>;
}

export function Breakdown({ data }) {
    const totals = data.operation_totals || [];
    const sum = totals.reduce((acc, item) => acc + item.duration_s, 0);
    if (!sum) return <Empty>No classified time in this period.</Empty>;
    return <div className="ra-breakdown">
        {totals.map(item => <div key={item.op}>
            <i style={{ background: OP_COLORS[item.op] || '#555', border: item.op === 'NO_DATA' ? '1px dashed #667' : undefined }} />
            <span>{item.label}</span>
            <b>{fmtDur(item.duration_s)}</b>
            <em>{fmt(100 * item.duration_s / sum, 0)}%</em>
        </div>)}
    </div>;
}

export function EventsTable({ events = [], limit = 12, types }) {
    const list = (types ? events.filter(e => types.includes(e.type)) : events).slice(0, limit);
    if (!list.length) return <Empty>No notable events detected in this period.</Empty>;
    return <div className="ra-table-wrap"><table className="ra-table">
        <thead><tr><th>Time</th><th>Event</th><th>Duration</th><th>Evidence</th><th>Status</th></tr></thead>
        <tbody>{list.map((e, i) => <tr key={i}>
            <td className="ra-nowrap">{fmtTime(e.t, true)}</td><td className="ra-nowrap">{e.type}</td><td className="ra-nowrap">{e.duration_s ? fmtDur(e.duration_s) : '--'}</td>
            <td className="ra-evidence">{e.evidence}</td><td><Badge tone={STATUS_TONE[e.status] || 'muted'}>{e.status}</Badge></td>
        </tr>)}</tbody>
    </table></div>;
}

export function TargetLine({ y, label }) {
    return isNum(y) ? <ReferenceLine y={y} stroke="#e0a53a" strokeDasharray="4 3" label={{ value: label, fill: '#e0a53a', fontSize: 10, position: 'insideTopRight' }} /> : null;
}

export const chartStyle = { GRID, AXIS, TOOLTIP };

export function useDefaultParams(rows) {
    return useMemo(() => ['rop', 'wob', 'rpm', 'torque', 'spp'].filter(key => hasValues(rows, key)).concat(
        ['hookload', 'flow_in', 'spm'].filter(key => hasValues(rows, key))).slice(0, 5), [rows.length > 0]); // eslint-disable-line react-hooks/exhaustive-deps
}
