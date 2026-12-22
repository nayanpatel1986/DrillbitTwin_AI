import React from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import './StackedTrends.css';

export const finite = (value) => (value === null || value === undefined || value === '' || !Number.isFinite(Number(value)) ? null : Number(value));
export const show = (value, digits = 0) => {
    const parsed = finite(value);
    return parsed === null ? '--' : parsed.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
};

const MINUTE = 60000;
const clock = (value, span) => new Date(value).toLocaleString([], span > 20 * 3600000
    ? { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }
    : span > 20 * MINUTE ? { hour: '2-digit', minute: '2-digit' } : { hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** One panel per channel, each on its own scale in its own unit, over one shared time axis. Two units never share a scale. */
export default function StackedTrends({ rows, start, stop, channels, syncId, height = 92 }) {
    const span = stop - start;
    return channels.map((t, i) => {
        const values = rows.map(row => finite(row[t.key])).filter(v => v !== null);
        const last = i === channels.length - 1;
        return <div className="st-row" key={t.key}>
            <div className="st-head"><b>{t.label}</b>{values.length
                ? <span>latest <strong>{show(values[values.length - 1], t.digits)}</strong> {t.unit} · low {show(Math.min(...values), t.digits)} · high {show(Math.max(...values), t.digits)}</span>
                : <span>not recorded in this period</span>}</div>
            {!!values.length && <div style={{ height: height + (last ? 20 : 0) }}><ResponsiveContainer width="100%" height="100%">
                <LineChart data={rows} syncId={syncId} syncMethod="value" margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                    <CartesianGrid stroke="rgba(148,163,184,.14)" vertical={false} />
                    <XAxis dataKey="timestamp" type="number" scale="time" domain={[start, stop]} allowDataOverflow hide={!last} height={20}
                        tickFormatter={v => clock(v, span)} tick={{ fill: '#a8b5c5', fontSize: 11 }} stroke="rgba(148,163,184,.3)" minTickGap={46} />
                    <YAxis width={48} domain={['auto', 'auto']} tickCount={3} tick={{ fill: '#a8b5c5', fontSize: 11 }} stroke="rgba(148,163,184,.3)" tickFormatter={v => show(v, Math.abs(v) < 50 ? 1 : 0)} />
                    <Tooltip isAnimationActive={false} labelFormatter={v => new Date(v).toLocaleString()} formatter={v => [`${show(v, t.digits)} ${t.unit}`, t.label]}
                        contentStyle={{ background: '#0f1a2b', border: '1px solid #38506f', borderRadius: 6, fontSize: 12 }} itemStyle={{ color: '#f1f5f9' }} labelStyle={{ color: '#cbd5e1' }} />
                    <Line dataKey={t.key} stroke="#38bdf8" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />
                </LineChart>
            </ResponsiveContainer></div>}
        </div>;
    });
}
