import React, { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ChevronDown, ChevronLeft, ChevronsDown, ChevronsUp, Clock3, Minus, Plus, Ruler, Settings, Trash2, X } from 'lucide-react';
import { getRigData, getRigHistory, getRigHistoryRange, getPowerPlantSeries } from '../api';
import { getStoredRole } from '../auth';
import GeneratorAnalytics, { GeneratorSelector } from './GeneratorAnalytics';

function extractEngineData(id, rawData) {
    // Each power pack publishes under its own slot (gs1..gs4), written by the edge server from
    // that controller alone. The flat PP<n>_ names below are kept as a fallback for a rig whose
    // generator data still arrives that way.
    const slot = rawData?.[`gs${id}`] || null;
    const prefix = `PP${id}_`;
    const fromSlot = (slotKey, flatKey) => {
        const value = slot ? slot[slotKey] : undefined;
        if (value !== undefined && value !== null) return value;
        return rawData?.[`${prefix}${flatKey}`] ?? null;
    };
    const data = {
        RPM: fromSlot('speed', 'RPM'),
        OilPressure: fromSlot('oil_pressure_kpa', 'OilPressure'),
        CoolantTemp: fromSlot('coolant_temp', 'CoolantTemp'),
        ExhaustTemp: fromSlot('exhaust_temp', 'ExhaustTemp'),
        OilTemperature: fromSlot('oil_temp', 'OilTemperature'),
        FuelRate: fromSlot('fuel_rate', 'FuelRate'),
        RunHours: fromSlot('run_hours', 'RunHours'),
        LoadPercent: fromSlot('load_percent', 'LoadPercent'),
        InstFuelCons: fromSlot('fuel_rate', 'InstFuelCons'),
        TotalFuelCons: fromSlot('fuel_consumption', 'TotalFuelCons'),
        TotalPercentKW: fromSlot('load_percent', 'TotalPercentKW'),
        kWOutput: fromSlot('active_power_in_use', 'kWOutput'),
        TotalReactivePow: fromSlot('react_power_in_use', 'TotalReactivePow'),
        OverallPowerFact: fromSlot('power_factor', 'OverallPowerFact'),
        PedalPosition: rawData?.[`${prefix}PedalPosition`] ?? null,
        FuelPressure: rawData?.[`${prefix}FuelPressure`] ?? null,
        FuelTemp: rawData?.[`${prefix}FuelTemp`] ?? null,
        BatteryVoltage: fromSlot('battery_voltage', 'BatteryVoltage'),
        CoolantLevel: rawData?.[`${prefix}CoolantLevel`] ?? null,   // not on the CAT register set
        FuelLevel: fromSlot('fuel_level', 'FuelLevel'),
        _state: slot?._state ?? null,
        _state_label: slot?._state_label ?? null,
        _why: slot?._why ?? null,
        _connected: slot?._connected ?? null,
    };
    if (id === '1') {
        // Rigs that publish a single unprefixed engine fall back to those names. A channel that is
        // absent stays absent: defaulting it to zero would show an unconfigured sensor as a
        // measured zero.
        const fallback = (current, key) => (current ?? rawData?.[key] ?? null);
        data.RPM = fallback(data.RPM, 'RPM');
        data.LoadPercent = fallback(data.LoadPercent, 'LoadPercent');
        data.FuelRate = fallback(data.FuelRate, 'FuelRate');
        data.OilPressure = fallback(data.OilPressure, 'OilPressure');
        data.CoolantTemp = fallback(data.CoolantTemp, 'CoolantTemp');
    }

    // Active power is read from the controller. It was previously estimated as load percentage
    // times eleven when no power channel was present, which produced a kW figure that no
    // instrument had measured and that no rating supported.

    return data;
}

const TIME_WINDOWS = [
    { label: '1m', range: '-1m', title: 'Last 1 minute' },
    { label: '5m', range: '-5m', title: 'Last 5 minutes' },
    { label: '15m', range: '-15m', title: 'Last 15 minutes' },
    { label: '30m', range: '-30m', title: 'Last 30 minutes' },
    { label: '1H', range: '-1h', title: 'Last 1 hour' },
    { label: '2H', range: '-2h', title: 'Last 2 hours' },
    { label: '4H', range: '-4h', title: 'Last 4 hours' },
    { label: '6H', range: '-6h', title: 'Last 6 hours' },
    { label: '12H', range: '-12h', title: 'Last 12 hours' },
    { label: '24H', range: '-24h', title: 'Last 24 hours' },
];

const DEFAULT_RANGE = '-5m';
const ENGINE_TREND_DEFAULT = {
    title: 'Engine',
    pens: [
        { key: 'rpm', label: 'Engine RPM (rpm)', shortLabel: 'RPM', unit: 'rpm', color: '#38bdf8', min: 0, max: 2000 },
        { key: 'coolant', label: 'Coolant Temp (C)', shortLabel: 'C', unit: 'C', color: '#f97316', min: 0, max: 120 },
        { key: 'oilPressure', label: 'Oil Pressure (kPa)', shortLabel: 'kPa', unit: 'kPa', color: '#fbbf24', min: 0, max: 800 },
    ],
};

const ENGINE_TREND_OPTIONS = [
    { key: 'rpm', label: 'Engine RPM (rpm)', unit: 'rpm', min: 0, max: 2000 },
    { key: 'coolant', label: 'Coolant Temp (C)', unit: 'C', min: 0, max: 120 },
    { key: 'oilPressure', label: 'Oil Pressure (kPa)', unit: 'kPa', min: 0, max: 800 },
];

const ENGINE_CARD_STYLES = {
    rpm: { color: '#49b8ff', progressBg: 'rgba(73,184,255,0.18)', max: 2000 },
    load: { color: '#53e27d', progressBg: 'rgba(83,226,125,0.18)', max: 100 },
    pedal: { color: '#b26bff', progressBg: 'rgba(178,107,255,0.18)', max: 100 },
    fuelRate: { color: '#34d3eb', progressBg: 'rgba(52,211,235,0.18)', max: 120 },
    fuelPressure: { color: '#49b8ff', progressBg: 'rgba(73,184,255,0.18)', max: 20 },
    fuelLevel: { color: '#49b8ff', progressBg: 'rgba(73,184,255,0.18)', max: 100 },
    oilTemp: { color: '#fb923c', progressBg: 'rgba(251,146,60,0.18)', max: 150 },
    fuelTemp: { color: '#ff7a1a', progressBg: 'rgba(255,122,26,0.18)', max: 120 },
    totalFuel: { color: '#a78bfa', progressBg: 'rgba(167,139,250,0.18)', max: 10000 },
    battery: { color: '#53e27d', progressBg: 'rgba(83,226,125,0.18)', max: 32 },
    oilPressure: { color: '#ffc533', progressBg: 'rgba(255,197,51,0.18)', max: 800 },
    coolant: { color: '#ff8b3d', progressBg: 'rgba(255,139,61,0.18)', max: 120 },
    coolantLevel: { color: '#36d7ef', progressBg: 'rgba(54,215,239,0.18)', max: 100 },
};

function formatHistory(id, history) {
    return (history || []).slice(-24).map((item) => {
        const dt = new Date(item.time);
        // Rows come from this generator's own device, so the values need no slot prefix.
        const rawRpm = Number(item.speed ?? item[`PP${id}_RPM`] ?? 0);
        const rawCoolant = Number(item.coolant_temp ?? item[`PP${id}_CoolantTemp`] ?? 0);
        const rawOilPressure = Number(item.oil_pressure_kpa ?? item[`PP${id}_OilPressure`] ?? 0);
        return {
            timestamp: item.time,
            time: dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
            timeWithDate: dt.toLocaleString([], {
                day: '2-digit',
                month: 'short',
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
            }),
            rawRpm,
            rawCoolant,
            rawOilPressure,
            rpmScaled: Math.max(0, Math.min(100, (rawRpm / 2000) * 100)),
            coolantScaled: Math.max(0, Math.min(100, (rawCoolant / 120) * 100)),
            oilPressureScaled: Math.max(0, Math.min(100, (rawOilPressure / 800) * 100)),
        };
    });
}

function getRangeDurationMs(selectedRange, customStart, customEnd) {
    if (selectedRange === 'custom' && customStart && customEnd) {
        const startMs = new Date(customStart).getTime();
        const endMs = new Date(customEnd).getTime();
        if (Number.isFinite(startMs) && Number.isFinite(endMs) && endMs > startMs) {
            return endMs - startMs;
        }
    }

    const rangeMap = {
        '-1m': 60 * 1000,
        '-5m': 5 * 60 * 1000,
        '-15m': 15 * 60 * 1000,
        '-30m': 30 * 60 * 1000,
        '-1h': 60 * 60 * 1000,
        '-2h': 2 * 60 * 60 * 1000,
        '-4h': 4 * 60 * 60 * 1000,
        '-6h': 6 * 60 * 60 * 1000,
        '-12h': 12 * 60 * 60 * 1000,
        '-24h': 24 * 60 * 60 * 1000,
    };

    return rangeMap[selectedRange] || 5 * 60 * 1000;
}

// A chart with no recorded history stays empty. Drawing a flat line across the window from the
// current reading would show hours of data that was never recorded.

function MiniSummary({ label, value, unit, tone = 'text-cyan-300' }) {
    return (
        <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
            <div className="text-[8px] font-black uppercase tracking-[0.14em] text-gray-500">{label}</div>
            <div className="mt-1 flex items-baseline gap-1">
                <span className={`text-xl font-black leading-none tracking-tight ${tone}`}>{value}</span>
                <span className="text-[9px] font-black uppercase text-gray-500">{unit}</span>
            </div>
        </div>
    );
}

function MetricStatCard({ label, value, unit, color, progressBg, max }) {
    const numeric = Number(value || 0);
    const progress = Math.max(0, Math.min(100, max > 0 ? (numeric / max) * 100 : 0));

    return (
        <div className="min-h-[118px] rounded-xl border border-white/10 bg-[#344155] px-4 py-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]">
            <div className="text-[0.82rem] font-black uppercase tracking-[0.05em]" style={{ color }}>
                {label}
            </div>
            <div className="mt-2.5 flex items-baseline gap-1.5">
                <span className="text-[2.15rem] font-black leading-none tracking-tight" style={{ color }}>{value}</span>
                <span className="text-[0.82rem] font-black uppercase text-slate-300">{unit}</span>
            </div>
            <div className="mt-3 h-2 rounded-full" style={{ backgroundColor: progressBg }}>
                <div
                    className="h-full rounded-full transition-all duration-500"
                    style={{ width: `${progress}%`, backgroundColor: color }}
                />
            </div>
        </div>
    );
}

function TrendSettingsModal({ open, config, onClose, onApply, onChangeTitle, onChangePen }) {
    if (!open) return null;

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 px-4">
            <div className="w-full max-w-[900px] rounded-2xl border border-white/15 bg-[#5f6d86] text-white shadow-2xl">
                <div className="flex items-center justify-between border-b border-white/15 px-8 py-6">
                    <h2 className="text-[1.1rem] font-black text-white">{`Configure "${config.title}"`}</h2>
                    <button onClick={onClose} className="text-slate-200 transition hover:text-white">
                        <X size={24} />
                    </button>
                </div>

                <div className="px-8 py-6">
                    <div className="rounded-xl border border-white/15 px-5 py-4">
                        <div className="text-sm text-slate-200">Track title</div>
                        <input
                            value={config.title}
                            onChange={(e) => onChangeTitle(e.target.value)}
                            className="mt-2 w-full rounded-lg border border-white/15 bg-transparent px-4 py-3 text-2xl outline-none"
                        />
                    </div>

                    <div className="mt-6 space-y-4">
                        {config.pens.map((pen, index) => (
                            <div key={pen.key} className="rounded-xl border border-white/15 bg-[rgba(34,45,63,0.18)] px-4 py-4 shadow-[0_4px_14px_rgba(0,0,0,0.12)]">
                                <div className="flex items-start gap-4">
                                    <div className="mt-5 h-7 w-7 rounded-md" style={{ backgroundColor: pen.color }} />
                                    <div className="flex-1">
                                        <div className="flex items-center gap-3">
                                            <div className="relative flex-1">
                                                <select
                                                    value={pen.key}
                                                    onChange={(e) => onChangePen(index, 'key', e.target.value)}
                                                    className="w-full appearance-none rounded-lg border border-white/15 bg-transparent px-5 py-4 text-[1rem] font-medium text-white outline-none"
                                                >
                                                    {ENGINE_TREND_OPTIONS.map((option) => (
                                                        <option key={option.key} value={option.key} className="bg-[#445268] text-white">
                                                            {option.label}
                                                        </option>
                                                    ))}
                                                </select>
                                                <ChevronDown size={18} className="pointer-events-none absolute right-4 top-1/2 -translate-y-1/2 text-white" />
                                            </div>
                                            <button className="mt-1 text-slate-200 transition hover:text-white">
                                                <Trash2 size={24} />
                                            </button>
                                        </div>

                                        <div className="mt-4 grid grid-cols-[1fr_1fr_240px] gap-3">
                                            <div className="rounded-lg border border-white/15 px-4 py-3">
                                                <div className="text-sm text-slate-200">Min</div>
                                                <input
                                                    type="number"
                                                    value={pen.min}
                                                    onChange={(e) => onChangePen(index, 'min', e.target.value)}
                                                    className="mt-1 w-full bg-transparent text-[1rem] font-medium outline-none"
                                                />
                                            </div>
                                            <div className="rounded-lg border border-white/15 px-4 py-3">
                                                <div className="text-sm text-slate-200">Max</div>
                                                <input
                                                    type="number"
                                                    value={pen.max}
                                                    onChange={(e) => onChangePen(index, 'max', e.target.value)}
                                                    className="mt-1 w-full bg-transparent text-[1rem] font-medium outline-none"
                                                />
                                            </div>
                                            <div className="rounded-lg border border-white/15 px-4 py-3">
                                                <div className="text-sm text-slate-200">Color</div>
                                                <input
                                                    type="color"
                                                    value={pen.color}
                                                    onChange={(e) => onChangePen(index, 'color', e.target.value)}
                                                    className="mt-2 h-10 w-full cursor-pointer rounded border-none bg-transparent"
                                                />
                                            </div>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>

                <div className="flex items-center justify-end gap-4 border-t border-white/15 px-8 py-5">
                    <button onClick={onClose} className="text-[0.95rem] font-black text-slate-100">
                        CANCEL
                    </button>
                    <button
                        onClick={onApply}
                        className="rounded-lg bg-cyan-400 px-8 py-3 text-[0.95rem] font-black text-[#102238] shadow-[0_8px_22px_rgba(52,211,235,0.24)]"
                    >
                        APPLY
                    </button>
                </div>
            </div>
        </div>
    );
}

function EngineTrendTooltip({ active, payload, label, showDate }) {
    if (!active || !payload?.length) return null;

    const point = payload[0]?.payload;
    const rows = [
        { key: 'rpm', color: '#38bdf8', name: 'Engine RPM', value: Number(point?.rawRpm || 0), unit: 'rpm', precision: 0 },
        { key: 'coolant', color: '#f97316', name: 'Coolant Temp', value: Number(point?.rawCoolant || 0), unit: 'C', precision: 1 },
        { key: 'oilPressure', color: '#fbbf24', name: 'Oil Pressure', value: Number(point?.rawOilPressure || 0), unit: 'kPa', precision: 0 },
    ];

    return (
        <div className="rounded-xl border border-slate-500/50 bg-[#2d3b52] px-4 py-3 shadow-2xl">
            <div className="mb-2 text-sm font-black text-[#e6d0b6]">
                {showDate ? label : label?.split(',').pop()?.trim() || label}
            </div>
            <div className="space-y-1.5">
                {rows.map((row) => (
                    <div key={row.key} className="flex items-center justify-between gap-4 text-sm font-black">
                        <div className="flex items-center gap-2">
                            <span className="h-3 w-3 rounded-sm" style={{ backgroundColor: row.color }} />
                            <span className="text-white">{row.name}</span>
                        </div>
                        <div className="flex items-baseline gap-1">
                            <span style={{ color: row.color }}>{row.value.toFixed(row.precision)}</span>
                            <span className="text-xs uppercase text-slate-300">{row.unit}</span>
                        </div>
                    </div>
                ))}
            </div>
        </div>
    );
}

function buildTimeColumn(data, showDate) {
    if (!data?.length) return ['--:--:--'];
    const count = Math.min(7, data.length);
    if (count === 1) return [showDate ? data[data.length - 1].timeWithDate : data[data.length - 1].time];

    const labels = [];
    for (let i = 0; i < count; i += 1) {
        const idx = Math.round((i * (data.length - 1)) / (count - 1));
        labels.push(showDate ? data[idx].timeWithDate : data[idx].time);
    }
    labels[labels.length - 1] = showDate ? data[data.length - 1].timeWithDate : data[data.length - 1].time;
    return labels;
}

function EngineTrendPanel({
    data,
    selectedRange,
    onSelectRange,
    customStart,
    customEnd,
    onCustomStart,
    onCustomEnd,
    onApplyCustom,
    showCustomInputs,
    onToggleCustom,
    config,
    onOpenSettings,
}) {
    const showDate = selectedRange === '-24h' || selectedRange === 'custom';
    const timeLabels = useMemo(() => buildTimeColumn(data, showDate), [data, showDate]);
    const lastPoint = data.length ? data[data.length - 1] : null;
    const activePens = config.pens;

    return (
        <div className="w-full max-w-[560px] rounded-2xl border border-white/10 bg-[#2f3d53] p-3.5 text-white">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="text-[0.8rem] font-black uppercase tracking-[0.12em] text-slate-100">Engine Trends</div>
                <div className="flex items-center gap-3">
                    <div className="text-[0.75rem] font-black uppercase tracking-[0.12em] text-emerald-400">Live</div>
                    <div className="text-[0.7rem] font-black text-cyan-300">{lastPoint?.time || '--:--:--'}</div>
                </div>
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
                <button className="inline-flex items-center gap-2 rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 py-1.5 text-[0.74rem] font-black text-cyan-300">
                    <Clock3 size={14} />
                    Time
                </button>
                <button className="inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-1.5 text-[0.74rem] font-black text-slate-200 opacity-90">
                    <Ruler size={14} />
                    Depth
                </button>
                <button className="inline-flex items-center rounded-lg border border-white/15 px-2.5 py-1.5 text-slate-200">
                    <Plus size={14} />
                </button>
                <button className="inline-flex items-center rounded-lg border border-white/15 px-2.5 py-1.5 text-slate-200">
                    <Minus size={14} />
                </button>
                {TIME_WINDOWS.map((window) => (
                    <button
                        key={window.range}
                        onClick={() => onSelectRange(window.range)}
                        title={window.title}
                        className={`rounded-lg border px-3 py-1.5 text-[0.74rem] font-black ${
                            selectedRange === window.range
                                ? 'border-cyan-300 bg-cyan-400 text-[#102238]'
                                : 'border-white/15 text-slate-200'
                        }`}
                    >
                        {window.label}
                    </button>
                ))}
                <button
                    onClick={onToggleCustom}
                    title="Select custom date and time range"
                    className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-[0.74rem] font-black ${
                        selectedRange === 'custom' || showCustomInputs
                            ? 'border-cyan-300 bg-cyan-400 text-[#102238]'
                            : 'border-white/15 text-slate-200'
                    }`}
                >
                    <Clock3 size={14} />
                    Custom
                </button>
                {showCustomInputs && (
                    <div className="flex flex-wrap items-center gap-2">
                        <input
                            type="datetime-local"
                            value={customStart}
                            onChange={(e) => onCustomStart(e.target.value)}
                            className="rounded-lg border border-white/15 bg-[#253146] px-3 py-1.5 text-[0.82rem] text-slate-100 outline-none"
                        />
                        <input
                            type="datetime-local"
                            value={customEnd}
                            onChange={(e) => onCustomEnd(e.target.value)}
                            className="rounded-lg border border-white/15 bg-[#253146] px-3 py-1.5 text-[0.82rem] text-slate-100 outline-none"
                        />
                        <button
                            onClick={onApplyCustom}
                            className="rounded-lg border border-cyan-300 bg-cyan-400 px-4 py-1.5 text-[0.82rem] font-black text-[#102238]"
                        >
                            Apply
                        </button>
                    </div>
                )}
            </div>

            <div className="mt-5">
                <div className="mb-2.5 flex items-center justify-between">
                    <div className="text-[0.88rem] font-black uppercase tracking-[0.05em] text-white">{config.title}</div>
                    <button onClick={onOpenSettings} className="text-slate-300 transition hover:text-white">
                        <Settings size={16} />
                    </button>
                </div>

                <div className="grid grid-cols-[88px_1fr] gap-3">
                    <div className="flex gap-1.5">
                        <div className="flex-1 rounded-xl border border-white/10 bg-[#1a2433] px-2.5 py-2.5">
                            <div className="mb-2 text-center text-[0.82rem] font-black uppercase text-slate-100">Time</div>
                            <div className="space-y-4">
                                {timeLabels.map((item, index) => (
                                    <div key={`${item}-${index}`} className="text-center text-[0.82rem] font-medium text-slate-200">
                                        {item}
                                    </div>
                                ))}
                            </div>
                        </div>
                        <div className="flex flex-col justify-between py-1">
                            <button className="rounded-lg border border-white/15 bg-[#253146] p-1.5 text-slate-100">
                                <ChevronsUp size={16} />
                            </button>
                            <button className="rounded-lg border border-white/15 bg-[#253146] p-1.5 text-slate-100">
                                <ChevronsDown size={16} />
                            </button>
                        </div>
                    </div>

                    <div className="flex flex-col">
                        <div className="rounded-xl border border-white/10 bg-[#171d28] p-2.5">
                            <div className="h-[395px]">
                                <ResponsiveContainer width="100%" height="100%">
                                    <LineChart data={data} margin={{ top: 10, right: 10, bottom: 10, left: 10 }}>
                                        <XAxis dataKey="timeWithDate" hide />
                                        <YAxis hide domain={[-4, 100]} />
                                        <CartesianGrid stroke="rgba(148,163,184,0.14)" vertical horizontal />
                                        <ReferenceLine
                                            x={lastPoint?.timeWithDate}
                                            stroke="#38bdf8"
                                            strokeWidth={1.1}
                                            ifOverflow="extendDomain"
                                        />
                                        <Tooltip
                                            content={<EngineTrendTooltip showDate={showDate} />}
                                            cursor={{ stroke: '#38bdf8', strokeWidth: 1, strokeDasharray: '0' }}
                                        />
                                        {activePens.map((pen) => {
                                            const scaleKey = pen.key === 'rpm' ? 'rpmScaled' : pen.key === 'coolant' ? 'coolantScaled' : 'oilPressureScaled';
                                            return (
                                                <Line
                                                    key={pen.key}
                                                    type="monotone"
                                                    dataKey={scaleKey}
                                                    name={pen.label}
                                                    unit={pen.unit}
                                                    stroke={pen.color}
                                                    strokeWidth={1.7}
                                                    dot={false}
                                                    isAnimationActive={false}
                                                />
                                            );
                                        })}
                                    </LineChart>
                                </ResponsiveContainer>
                            </div>
                        </div>

                        <div className="mt-2.5 rounded-xl border border-white/10 bg-[#26344a] px-3 py-2.5">
                            <div className="grid grid-cols-1 gap-2">
                                {activePens.map((pen) => (
                                    <div key={pen.key} className="flex items-center justify-between text-[0.82rem] font-black">
                                        <div className="flex items-center gap-3">
                                            <span className="h-3.5 w-3.5 rounded-sm" style={{ backgroundColor: pen.color }} />
                                            <span className="text-slate-100">{pen.shortLabel}</span>
                                        </div>
                                        <span className="text-slate-300">{pen.unit}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    );
}

export default function EngineDetails() {
    const role = getStoredRole();
    const isScrollable = role === 'admin' || role === 'viewer';
    const { id = '1' } = useParams();
    const [engineData, setEngineData] = useState({});
    const [historyData, setHistoryData] = useState([]);
    const [selectedRange, setSelectedRange] = useState(DEFAULT_RANGE);
    const [customStart, setCustomStart] = useState('');
    const [customEnd, setCustomEnd] = useState('');
    const [showCustomInputs, setShowCustomInputs] = useState(false);
    const [trendConfig, setTrendConfig] = useState(ENGINE_TREND_DEFAULT);
    const [settingsOpen, setSettingsOpen] = useState(false);
    const displayHistoryData = historyData;

    useEffect(() => {
        const fetchData = async () => {
            const rawData = await getRigData();
            setEngineData(extractEngineData(id, rawData || {}));

            // Per-generator history first: the shared history endpoint merges all four controllers,
            // which publish the same field names, so it cannot separate them.
            let history = await getPowerPlantSeries(`gs${id}`, selectedRange === 'custom' ? '-1h' : selectedRange);
            if (!history.length) {
                history = selectedRange === 'custom' && customStart && customEnd
                    ? await getRigHistoryRange(new Date(customStart).toISOString(), new Date(customEnd).toISOString())
                    : await getRigHistory(selectedRange);
            }
            setHistoryData(formatHistory(id, history));
        };

        fetchData();
        const interval = setInterval(fetchData, 2000);
        return () => clearInterval(interval);
    }, [id, selectedRange, customStart, customEnd]);

    // The edge server decides the operating state; this page reports it rather than deciding again.
    const engineState = engineData._state || null;
    const isOnline = engineState
        ? ['running_loaded', 'running_low_load', 'running_unloaded'].includes(engineState)
        : (Number(engineData.RPM) || 0) > 0 || (Number(engineData.LoadPercent) || 0) > 0;
    // There is no health model for these sets: no manufacturer limits, no baseline and no fault
    // codes are configured, so no score is shown rather than one derived from coolant temperature.
    const healthScore = null;

    const accent = isOnline ? '#22c55e' : '#f97316';
    const accentClass = isOnline ? 'text-emerald-400' : 'text-orange-400';
    // A channel the controller does not report shows as "--". Rendering it as 0 would read as a
    // measured zero: a fuel rate of nought, an oil pressure of nought.
    const reading = (value, digits) => {
        const parsed = Number(value);
        return value === null || value === undefined || !Number.isFinite(parsed) ? '--' : parsed.toFixed(digits);
    };
    const metricCards = [
        { key: 'rpm', label: 'Engine Speed', value: reading(engineData.RPM, 0), unit: 'RPM' },
        { key: 'load', label: 'Engine Load', value: reading(engineData.LoadPercent, 0), unit: '%' },
        { key: 'pedal', label: 'Accel Pedal', value: reading(engineData.PedalPosition, 0), unit: '%' },
        { key: 'fuelRate', label: 'Fuel Rate', value: reading(engineData.FuelRate, 1), unit: 'L/h' },
        { key: 'fuelLevel', label: 'Fuel Level', value: reading(engineData.FuelLevel, 0), unit: '%' },
        { key: 'fuelTemp', label: 'Fuel Temp', value: reading(engineData.FuelTemp, 0), unit: 'C' },
        { key: 'totalFuel', label: 'Total Fuel Used', value: reading(engineData.TotalFuelCons, 1), unit: 'L' },
        { key: 'battery', label: 'Battery Voltage', value: reading(engineData.BatteryVoltage, 1), unit: 'V' },
        // The CAT EMCP 4.4 reports oil pressure in kPa, which is what is stored and shown.
        { key: 'oilPressure', label: 'Oil Pressure', value: reading(engineData.OilPressure, 0), unit: 'kPa' },
        { key: 'oilTemp', label: 'Oil Temp', value: reading(engineData.OilTemperature, 0), unit: 'C' },
        { key: 'coolant', label: 'Coolant Temp', value: reading(engineData.CoolantTemp, 0), unit: 'C' },
        { key: 'coolantLevel', label: 'Coolant Level', value: reading(engineData.CoolantLevel, 0), unit: '%' },
    ];

    return (
        <div className={`w-full flex flex-col ${isScrollable ? 'overflow-y-auto custom-scrollbar min-h-fit' : 'h-full overflow-hidden'} bg-[#0a0f19] px-4 py-3 text-white`}>
            <div className="shrink-0 mb-3 flex items-center justify-between gap-4 rounded-2xl border border-white/10 bg-gradient-to-br from-white/[0.05] to-white/[0.02] px-4 py-2.5">
                <div className="flex min-w-0 items-center gap-4">
                    <Link
                        to="/energy"
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[10px] font-black uppercase tracking-[0.14em] text-gray-300 transition hover:border-white/20 hover:text-white"
                    >
                        <ChevronLeft size={12} />
                        Back
                    </Link>
                    <div>
                        <div className="text-[9px] font-black uppercase tracking-[0.18em] text-cyan-400">Power Pack Detail</div>
                        <h1 className="text-xl font-black leading-tight tracking-tight text-white">Power Pack {id}</h1>
                    </div>
                    <GeneratorSelector current={id} />
                    <div className="ml-2 flex items-center gap-2">
                        <span
                            className="h-2.5 w-2.5 shrink-0 rounded-full"
                            style={{ backgroundColor: accent, boxShadow: `0 0 12px ${accent}` }}
                        />
                        <span className={`text-xs font-black uppercase tracking-[0.16em] ${accentClass}`}>
                            {engineData._state_label || (isOnline ? 'Running' : 'Standby')}
                        </span>
                    </div>
                </div>

                <div className="flex gap-2 shrink-0">
                    <MiniSummary label="Active Power" value={(engineData.kWOutput || 0).toFixed(0)} unit="kW" tone="text-sky-300" />
                    <MiniSummary label="Load" value={reading(engineData.LoadPercent, 1)} unit="%" tone="text-amber-300" />
                    <MiniSummary label="Runtime" value={reading(engineData.RunHours, 1)} unit="hrs" tone="text-violet-300" />
                    <MiniSummary label="Health" value={healthScore === null ? '--' : healthScore.toFixed(0)} unit={healthScore === null ? '' : '%'} tone={accentClass} />
                </div>
            </div>

            <div className={`grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_560px] gap-4 ${isScrollable ? 'min-h-[560px] pb-4' : 'flex-1 min-h-0'}`}>
                <div className="flex min-h-0 flex-col gap-2.5">
                    <div className="grid shrink-0 grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-4">
                        {metricCards.map((card) => {
                            const style = ENGINE_CARD_STYLES[card.key]
                                || { color: '#94a3b8', progressBg: 'rgba(148,163,184,0.18)', max: 100 };
                            return (
                                <MetricStatCard
                                    key={card.key}
                                    label={card.label}
                                    value={card.value}
                                    unit={card.unit}
                                    color={style.color}
                                    progressBg={style.progressBg}
                                    max={style.max}
                                />
                            );
                        })}
                    </div>
                </div>

                <div className="sticky top-3 self-start">
                    <EngineTrendPanel
                        data={displayHistoryData}
                        selectedRange={selectedRange}
                        onSelectRange={(range) => {
                            setSelectedRange(range);
                            setShowCustomInputs(false);
                        }}
                        customStart={customStart}
                        customEnd={customEnd}
                        onCustomStart={setCustomStart}
                        onCustomEnd={setCustomEnd}
                        onApplyCustom={() => {
                            if (customStart && customEnd) setSelectedRange('custom');
                        }}
                        showCustomInputs={showCustomInputs}
                        onToggleCustom={() => {
                            setShowCustomInputs((prev) => !prev);
                            if (selectedRange !== 'custom') {
                                setSelectedRange(DEFAULT_RANGE);
                            }
                        }}
                        config={trendConfig}
                        onOpenSettings={() => setSettingsOpen(true)}
                    />
                </div>
            </div>

            <GeneratorAnalytics id={id} color={accent} />

            <TrendSettingsModal
                open={settingsOpen}
                config={trendConfig}
                onClose={() => setSettingsOpen(false)}
                onApply={() => setSettingsOpen(false)}
                onChangeTitle={(title) => setTrendConfig((prev) => ({ ...prev, title }))}
                onChangePen={(index, field, value) => {
                    setTrendConfig((prev) => {
                        const pens = [...prev.pens];
                        const pen = { ...pens[index] };

                        if (field === 'key') {
                            const option = ENGINE_TREND_OPTIONS.find((item) => item.key === value);
                            if (option) {
                                pen.key = option.key;
                                pen.label = option.label;
                                pen.shortLabel = option.key === 'rpm' ? 'RPM' : option.key === 'coolant' ? 'C' : 'BAR';
                                pen.unit = option.unit;
                                pen.min = option.min;
                                pen.max = option.max;
                            }
                        } else if (field === 'min' || field === 'max') {
                            pen[field] = Number(value);
                        } else {
                            pen[field] = value;
                        }

                        pens[index] = pen;
                        return { ...prev, pens };
                    });
                }}
            />
        </div>
    );
}
