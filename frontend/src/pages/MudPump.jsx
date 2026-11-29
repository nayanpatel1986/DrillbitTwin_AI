import React, { useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, ArrowRight, CheckCircle2, Cog, Droplet, Gauge, Settings2, Thermometer, Timer, Wrench, Zap } from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { getMudPumpHistory, getMudPumpLive, saveMudPumpConfiguration } from '../api';
import { getStoredRole } from '../auth';
import { numeric, resetAwareDelta, withHistoryGaps } from '../telemetry';

// Last values per pump kept while the app is open, so switching pages shows them at once (refreshed by polling).
const MP_CACHE = { live: {}, hist: {} };
import './MudPump.css';

const n = value => numeric(value);
const value = (input, digits = 1) => n(input) == null ? '--' : n(input).toLocaleString(undefined, { maximumFractionDigits: digits });
const timestamp = input => input ? new Date(input).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '--';
const tones = { normal: 'text-emerald-400', warning: 'text-yellow-300', alarm: 'text-rose-400', none: 'text-slate-500' };

function Panel({ title, icon: Icon = Gauge, children, className = '' }) {
    return <section className={`overflow-hidden rounded border border-cyan-400/35 bg-[#061b2a] shadow-[inset_0_1px_0_rgba(34,211,238,.08)] ${className}`}>
        <header className="flex items-center gap-2 border-b border-cyan-400/25 px-3 py-2 text-xs font-black uppercase tracking-wide text-cyan-300"><Icon size={16} />{title}</header>
        <div className="p-3">{children}</div>
    </section>;
}

function Dot({ tone = 'none' }) { return <i className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${tone === 'normal' ? 'bg-emerald-400 shadow-[0_0_8px_#34d399]' : tone === 'warning' ? 'bg-yellow-300' : tone === 'alarm' ? 'bg-rose-400' : 'bg-slate-600'}`} />; }

function statusTone(input) {
    const text = String(input || '').toLowerCase();
    if (!text) return 'none';
    if (/(fault|alarm|trip|critical|bad)/.test(text)) return 'alarm';
    if (/(watch|warning|low|high)/.test(text)) return 'warning';
    if (/(ok|normal|running|good|active)/.test(text)) return 'normal';
    return 'none';
}

function StatusRow({ label, displayValue, tone = 'none', unit = '' }) {
    const present = displayValue != null && displayValue !== '';
    return <div className="flex items-center justify-between gap-2 border-b border-white/5 py-1.5 text-xs last:border-0"><span className="text-slate-300">{label}</span><span className={`flex items-center gap-2 font-black tabular-nums ${tones[present ? tone : 'none']}`}><Dot tone={present ? tone : 'none'} />{present ? (typeof displayValue === 'number' ? value(displayValue) : displayValue) : '--'}{present && unit ? ` ${unit}` : ''}</span></div>;
}

function Kpi({ label, displayValue, unit, tone = 'cyan', min = 0, max }) {
    const color = tone === 'green' ? '#34d399' : tone === 'yellow' ? '#facc15' : tone === 'red' ? '#fb7185' : '#22d3ee';
    const reading = n(displayValue);
    const rangeMin = n(min);
    const rangeMax = n(max);
    const hasValue = displayValue != null && displayValue !== '';
    const hasRange = reading != null && rangeMin != null && rangeMax != null && rangeMax > rangeMin;
    const statusFill = typeof displayValue === 'string' && /running|normal|active|ok/i.test(displayValue) ? 100 : 0;
    const fillPercent = hasRange ? Math.max(0, Math.min(100, ((reading - rangeMin) / (rangeMax - rangeMin)) * 100)) : reading != null ? 100 : statusFill;
    const formatted = displayValue == null || displayValue === '' ? '--' : typeof displayValue === 'number' ? value(displayValue, 0) : displayValue;
    return <article className="group relative flex min-h-[76px] min-w-0 flex-col items-center justify-center overflow-hidden rounded-xl border border-white/5 bg-white/[0.03] p-2 transition-colors hover:bg-white/[0.06]">
        <span className="w-full truncate text-center text-[9px] font-bold uppercase tracking-wide text-slate-400">{label}</span>
        <div className="mt-1 flex max-w-full items-baseline justify-center gap-1">
            <strong className="truncate text-xl font-black uppercase leading-none tabular-nums" style={{ color }}>{formatted}</strong>
            {unit && <span className="shrink-0 text-[10px] font-bold uppercase tracking-wide text-slate-500">{unit}</span>}
        </div>
        <span className="absolute inset-x-2 bottom-1 h-1 overflow-hidden rounded-full bg-slate-800/90">
            <span className="block h-full rounded-full transition-[width] duration-500" style={{ width: `${hasValue ? fillPercent : 0}%`, backgroundColor: color, boxShadow: hasValue ? `0 0 7px ${color}` : 'none' }} />
        </span>
    </article>;
}

function SemiGauge({ label, reading, unit, tone = 'none', min, max }) {
    const valid = n(reading) != null && n(min) != null && n(max) != null && n(max) > n(min);
    const percent = valid ? Math.max(0, Math.min(100, ((n(reading) - n(min)) / (n(max) - n(min))) * 100)) : 0;
    const color = tone === 'alarm' ? '#fb7185' : tone === 'warning' ? '#facc15' : tone === 'normal' ? '#34d399' : '#38546a';
    return <div className="w-56 max-w-[46%] shrink-0 rounded border border-cyan-400/20 bg-[#051827] p-2 text-center"><p className="text-[10px] font-black uppercase text-slate-300">{label}</p><svg viewBox="0 0 180 112" className="mx-auto block h-28 w-full" role="img" aria-label={`${label} gauge`}><path d="M20 90 A70 70 0 0 1 160 90" fill="none" stroke="#18354b" strokeWidth="14" pathLength="100" /><path d="M20 90 A70 70 0 0 1 160 90" fill="none" stroke={color} strokeWidth="14" strokeLinecap="round" pathLength="100" strokeDasharray={`${valid ? percent : 0} 100`} style={{ filter: valid ? `drop-shadow(0 0 5px ${color})` : 'none', transition: 'stroke-dasharray 500ms ease' }} /><text x="90" y="72" textAnchor="middle" fill="#ffffff" fontSize="23" fontWeight="900">{value(reading, 1)}</text><text x="90" y="88" textAnchor="middle" fill="#b8c9d5" fontSize="10" fontWeight="800">{unit}</text><text x="16" y="106" textAnchor="start" fill="#8293a4" fontSize="8">{n(min) == null ? '--' : value(min, 0)}</text><text x="164" y="106" textAnchor="end" fill="#8293a4" fontSize="8">{n(max) == null ? '--' : value(max, 0)}</text></svg><div className={`border border-current py-1 text-[10px] font-black uppercase ${tones[tone]}`}><Dot tone={tone} /> <span className="ml-1">{tone === 'none' ? 'No data / limits' : tone}</span></div></div>;
}

function PressureStatusGauge({ title, reading, unit, tone, min, max, target, color = 'cyan', footer }) {
    const validRange = n(reading) != null && n(min) != null && n(max) != null && n(max) > n(min);
    const percent = validRange ? Math.max(0, Math.min(100, ((n(reading) - n(min)) / (n(max) - n(min))) * 100)) : 0;
    const accent = color === 'red' ? '#fb4b4b' : '#27c7ff';
    const needleAngle = -90 + (percent * 1.8);
    const targetText = n(target) == null ? 'Target: not configured' : `Target: ${value(target, 1)} ${unit}`;
    return <div className="min-w-0 overflow-hidden rounded border border-cyan-400/30 bg-[#051a2a]"><div className="flex items-center gap-1.5 border-b border-cyan-400/15 px-2 py-1.5 text-[10px] font-black uppercase text-slate-100"><ArrowRight size={17} style={{ color: accent }} />{title}</div><svg viewBox="0 0 200 128" className="mx-auto block h-[108px] w-full max-w-[170px]" role="img" aria-label={`${title} pressure gauge`}><path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#17354b" strokeWidth="14" strokeLinecap="butt" /><path d="M20 100 A80 80 0 0 1 58 33" fill="none" stroke="#29e89b" strokeWidth="14" /><path d="M58 33 A80 80 0 0 1 124 23" fill="none" stroke="#fde047" strokeWidth="14" /><path d="M124 23 A80 80 0 0 1 180 100" fill="none" stroke="#fb4b4b" strokeWidth="14" />{validRange && <g transform={`rotate(${needleAngle} 100 100)`}><path d="M100 100 L100 31" stroke="#f8fafc" strokeWidth="3" strokeLinecap="round" /><circle cx="100" cy="100" r="6" fill={accent} stroke="#e0f2fe" strokeWidth="2" /></g>}<text x="100" y="77" textAnchor="middle" fill="#ffffff" fontSize="21" fontWeight="800">{value(reading, 1)}</text><text x="100" y="93" textAnchor="middle" fill="#b8c9d5" fontSize="10" fontWeight="700">{unit}</text><text x="16" y="114" textAnchor="start" fill="#94a3b8" fontSize="9">{n(min) == null ? '--' : value(min, 0)}</text><text x="184" y="114" textAnchor="end" fill="#94a3b8" fontSize="9">{n(max) == null ? '--' : value(max, 0)}</text></svg><p className="min-h-6 border-t border-cyan-400/15 px-1 py-1 text-center text-[9px] font-bold leading-3 text-slate-400">{targetText}</p><div className={`flex items-center justify-between border-t border-cyan-400/15 px-2 py-1 text-[10px] font-black ${tones[tone]}`}><span>Condition</span><span className="flex items-center gap-1"><Dot tone={tone} />{tone === 'none' ? 'No data' : tone.toUpperCase()}</span></div>{footer?.value != null && <div className="flex justify-between border-t border-cyan-400/15 px-2 py-1 text-[10px] text-slate-300"><span>{footer.label}</span><b className="text-cyan-200">{footer.value}</b></div>}</div>;
}

function ConditionGauge({ label, reading, unit, tone, min, max, icon: Icon = Gauge }) {
    const validRange = n(reading) != null && n(min) != null && n(max) != null && n(max) > n(min);
    const percent = validRange ? Math.max(0, Math.min(100, ((n(reading) - n(min)) / (n(max) - n(min))) * 100)) : 0;
    const needleAngle = -90 + (percent * 1.8);
    return <div className="min-w-0 overflow-hidden rounded border border-cyan-400/20 bg-[#051827] p-1.5 text-center"><div className="flex h-8 items-start justify-center gap-1 text-[9px] font-black uppercase leading-4 text-slate-300"><Icon size={12} className="mt-0.5 shrink-0 text-cyan-300" /><span>{label}</span></div><svg viewBox="0 0 140 100" className="mx-auto block h-[82px] w-full max-w-[135px]" role="img" aria-label={`${label} condition gauge`}><path d="M12 78 A58 58 0 0 1 128 78" fill="none" stroke="#17354b" strokeWidth="10" /><path d="M12 78 A58 58 0 0 1 40 28" fill="none" stroke="#29e89b" strokeWidth="10" /><path d="M40 28 A58 58 0 0 1 88 20" fill="none" stroke="#fde047" strokeWidth="10" /><path d="M88 20 A58 58 0 0 1 128 78" fill="none" stroke="#fb4b4b" strokeWidth="10" />{validRange && <g transform={`rotate(${needleAngle} 70 78)`}><path d="M70 78 L70 28" stroke="#f8fafc" strokeWidth="2" strokeLinecap="round" /><circle cx="70" cy="78" r="4" fill="#22d3ee" /></g>}<text x="70" y="64" textAnchor="middle" fill="#fff" fontSize="16" fontWeight="800">{value(reading, 1)}</text><text x="70" y="76" textAnchor="middle" fill="#b8c9d5" fontSize="8" fontWeight="700">{unit}</text></svg><div className={`border border-current py-0.5 text-[9px] font-black uppercase ${tones[tone]}`}><Dot tone={tone} /> <span className="ml-1">{tone === 'none' ? 'No data' : tone}</span></div></div>;
}

function PistonTable({ read }) {
    const cells = ['A', 'B', 'C'];
    const row = (label, getter, status = false) => <tr><th className="py-1.5 text-left text-slate-300">{label}</th>{cells.map(id => { const item = getter(id); const tone = status ? statusTone(item) : 'none'; return <td key={id} className={`border-l border-white/10 px-2 text-center font-black ${status ? tones[tone] : 'text-slate-100'}`}>{status && <Dot tone={tone} />}{status ? ` ${item || 'N/A'}` : item == null ? 'N/A' : item}</td>; })}</tr>;
    return <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="border-b border-cyan-400/20"><th className="pb-2 text-left text-slate-400">Triplex</th>{cells.map(id => <th key={id} className="pb-2 text-cyan-200">{id}</th>)}</tr></thead><tbody>{row('Piston status', id => read(`piston_${id.toLowerCase()}_status`, `piston${id}Status`), true)}{row('Liner status', id => read(`liner_${id.toLowerCase()}_status`, `liner${id}Status`), true)}{row('Liner size', id => { const v = read(`liner_${id.toLowerCase()}_size`, `liner${id}Size`, 'liner_size'); return n(v) == null ? null : `${value(v, 1)} in`; })}{row('Liner temperature', id => { const v = read(`liner_${id.toLowerCase()}_temperature`, `liner${id}Temperature`); return n(v) == null ? null : `${value(v, 1)} °C`; })}</tbody></table></div>;
}

function metricTone(input, limits = {}) {
    if (n(input) == null) return 'none';
    if (n(limits.min) != null && n(input) < n(limits.min)) return 'alarm';
    if (n(limits.max) != null && n(input) > n(limits.max)) return 'alarm';
    return 'normal';
}

export default function MudPump() {
    const { pumpId: requestedId } = useParams();
    const navigate = useNavigate();
    const pumpId = String(requestedId) === '2' || String(requestedId).toUpperCase() === 'MP2' ? 'MP2' : 'MP1';
    const [liveState, setLiveState] = useState(() => (MP_CACHE.live[pumpId] && Date.now() - MP_CACHE.live[pumpId].at < 30000 ? { data: MP_CACHE.live[pumpId].data, loading: false } : { data: null, loading: true }));
    const [history, setHistory] = useState(() => MP_CACHE.hist[pumpId]?.data || []);
    const [configure, setConfigure] = useState(false);
    const [saving, setSaving] = useState(false);
    const canConfigure = ['admin', 'operator'].includes(getStoredRole());

    useEffect(() => { let active = true; const load = () => getMudPumpLive(pumpId).then(data => { MP_CACHE.live[pumpId] = { data, at: Date.now() }; if (active) setLiveState({ data, loading: false }); }).catch(() => active && setLiveState({ data: null, loading: false })); load(); const interval = window.setInterval(load, 5000); return () => { active = false; window.clearInterval(interval); }; }, [pumpId]);
    useEffect(() => { let active = true; getMudPumpHistory(pumpId, '-24h').then(data => { MP_CACHE.hist[pumpId] = { data, at: Date.now() }; if (active) setHistory(data); }).catch(() => active && setHistory([])); return () => { active = false; }; }, [pumpId]);

    const live = liveState.data?.data || {};
    const fields = live.fields || {};
    const config = liveState.data?.configuration || {};
    const limits = config.limits || {};
    const read = (...keys) => keys.map(key => fields[key] ?? live[key]).find(item => item !== undefined && item !== null);
    const spm = n(read('spm', 'SPM'));
    const discharge = n(read('standpipe_pressure', 'discharge_pressure', 'StandpipePressure', 'DischargePressure'));
    const flow = n(read('flow_rate', 'FlowRate', 'Flow'));
    const power = n(read('motor_power', 'MotorPower', 'Power'));
    const runHours = n(read('run_hours', 'RunHours'));
    const suction = n(read('suction_pressure', 'SuctionPressure'));
    const vibration = n(read('gearbox_vibration', 'motor_vibration_de', 'GearboxVibration', 'Vibration'));
    const oilPressure = n(read('lube_oil_pressure', 'LubeOilPressure'));
    const bearingTemp = n(read('bearing_temp_de', 'BearingTempDE'));
    const powerEndTemp = n(read('gearbox_temp', 'GearboxTemperature'));
    const fluidEndTemp = n(read('fluid_end_temp', 'FluidEndTemperature'));
    const rawStatus = read('run_status', 'RunStatus', 'Status', 'PumpStatus');
    const runningStatus = rawStatus || (spm == null ? null : spm > 0 ? 'RUNNING' : 'STOPPED');
    const stale = live._stale || !liveState.data;
    const connected = !stale && !liveState.loading;
    const today = useMemo(() => withHistoryGaps(history.map(row => ({ time: Date.parse(row.time), spm: n(row.spm ?? row.SPM), pressure: n(row.standpipe_pressure ?? row.discharge_pressure ?? row.StandpipePressure ?? row.DischargePressure), flow: n(row.flow_rate ?? row.FlowRate), strokes: n(row.stroke_count ?? row.StrokeCount ?? row.TotalStrokes) }))), [history]);
    const average = key => { const samples = today.map(item => n(item[key])).filter(item => item != null); return samples.length ? samples.reduce((sum, item) => sum + item, 0) / samples.length : null; };
    const pressureSamples = today.map(item => n(item.pressure)).filter(item => item != null);
    const pressureVariation = pressureSamples.length > 1 && average('pressure') ? ((Math.max(...pressureSamples) - Math.min(...pressureSamples)) / average('pressure')) * 100 : null;
    const strokesToday = resetAwareDelta(today.map(item => item.strokes));
    const displacement = n(config.displacement?.litersPerStroke);
    const efficiency = displacement != null && spm != null && flow != null && displacement * spm > 0 ? Math.min(100, (flow / (displacement * spm)) * 100) : null;
    const dischargeTone = metricTone(discharge, { max: limits.maxDischargePressure });
    const suctionTone = metricTone(suction, { min: limits.minSuctionPressure, max: limits.maxSuctionPressure });
    const vibrationTone = metricTone(vibration, { max: limits.maxVibration });
    const oilTone = metricTone(oilPressure, { min: limits.minLubricationOilPressure, max: limits.maxLubricationOilPressure });
    const tempTone = metricTone(powerEndTemp, { max: limits.maxPowerEndTemperature });
    const maintenance = config.maintenance || {};
    const maintenanceRows = [['Piston replacement', maintenance.lastPistonChange], ['Liner replacement', maintenance.lastLinerChange], ['Valve replacement', maintenance.lastValveChange]].filter(([, item]) => item);
    const fluidMud = [['Mud density', read('mud_density', 'MudDensity'), 'ppg'], ['Mud temperature', read('mud_temperature', 'MudTemperature'), '°C'], ['Solids content', read('solids_content', 'SolidsContent'), '%'], ['Funnel viscosity', read('funnel_viscosity', 'FunnelViscosity'), 'sec']].filter(([, item]) => item != null);
    const insights = [
        suctionTone === 'alarm' ? ['warning', 'Suction pressure outside configured operating limit', 'Check suction line and strainer.'] : null,
        vibrationTone === 'alarm' ? ['warning', 'Vibration above configured operating limit', 'Inspect power end and bearings.'] : null,
        dischargeTone === 'alarm' ? ['warning', 'Discharge pressure above configured limit', 'Review pressure losses and pump operation.'] : null,
        connected && [spm, discharge, flow].every(item => item != null) && ![suctionTone, vibrationTone, dischargeTone].includes('alarm') ? ['normal', 'Pump operating normally', 'Key monitored parameters are within configured limits.'] : null,
        pressureVariation != null && n(limits.maxPressureVariation) != null && pressureVariation <= n(limits.maxPressureVariation) ? ['normal', 'Pressure stable', 'Pressure variation is within configured tolerance.'] : null,
    ].filter(Boolean);

    const save = async event => { event.preventDefault(); const form = new FormData(event.currentTarget); const num = key => form.get(key) === '' ? null : Number(form.get(key)); const next = { ...config, limits: { ...limits, maxDischargePressure: num('maxDischargePressure'), minSuctionPressure: num('minSuctionPressure'), maxSuctionPressure: num('maxSuctionPressure'), maxVibration: num('maxVibration'), maxPowerEndTemperature: num('maxPowerEndTemperature'), minLubricationOilPressure: num('minLubricationOilPressure'), maxLubricationOilPressure: num('maxLubricationOilPressure'), maxPressureVariation: num('maxPressureVariation') }, operating: { ...config.operating, targetDischargePressure: num('targetDischargePressure'), targetSuctionPressure: num('targetSuctionPressure') }, displacement: { ...config.displacement, litersPerStroke: num('litersPerStroke') } }; setSaving(true); try { const saved = await saveMudPumpConfiguration(pumpId, next); setLiveState(state => ({ ...state, data: { ...state.data, configuration: saved } })); setConfigure(false); } finally { setSaving(false); } };

    return <div className="mud-pump-page min-h-full bg-[#041522] px-3 py-3 text-white sm:px-4">
        <div className="mb-2 flex flex-wrap items-center gap-3 rounded border border-cyan-400/35 bg-[#061d2c] px-3 py-2"><div><h1 className="text-xl font-black uppercase tracking-tight">Mud Pump-{pumpId === 'MP2' ? '2' : '1'}</h1><p className="text-[10px] font-bold uppercase tracking-widest text-cyan-300">{config.equipment?.type || 'Triplex Mud Pump'} <span className="mx-2 text-slate-600">|</span> Rig: {config.equipment?.rigName || '--'}</p></div><div className="flex overflow-hidden rounded border border-cyan-400/40 bg-[#03131f] p-0.5" role="group" aria-label="Select mud pump">{['MP1', 'MP2'].map(id => <button key={id} type="button" onClick={() => navigate(`/mud-pump/${id === 'MP2' ? '2' : '1'}`)} className={`min-w-14 rounded px-3 py-1.5 text-[10px] font-black tracking-wider transition-colors ${pumpId === id ? 'bg-cyan-400 text-[#03131f] shadow-[0_0_10px_rgba(34,211,238,.35)]' : 'text-slate-400 hover:bg-white/5 hover:text-cyan-200'}`} aria-pressed={pumpId === id}>{id}</button>)}</div><div className="ml-auto flex items-center gap-3 text-xs"><span className="text-slate-400">Last data: {timestamp(live.time || live.timestamp)}</span><span className={`flex items-center gap-2 font-black uppercase ${connected ? 'text-emerald-400' : stale ? 'text-rose-400' : 'text-yellow-300'}`}><Dot tone={connected ? 'normal' : stale ? 'alarm' : 'warning'} />{connected ? 'Connected' : stale ? 'Offline / stale' : 'No data'}</span>{canConfigure && <button onClick={() => setConfigure(true)} className="border border-cyan-400/40 px-2 py-1 text-[10px] font-black uppercase text-cyan-200">Configure limits</button>}</div></div>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-7"><Kpi label="Pump status" displayValue={runningStatus} tone={statusTone(runningStatus) === 'normal' ? 'green' : statusTone(runningStatus) === 'alarm' ? 'red' : 'yellow'} icon={Cog} variant="status" /><Kpi label="Standpipe pressure" displayValue={discharge} unit="psi" icon={Gauge} min={limits.minDischargePressure ?? 0} max={limits.maxDischargePressure ?? config.equipment?.pressureRating} target={config.operating?.targetDischargePressure} /><Kpi label="Stroke rate" displayValue={spm} unit="SPM" tone="green" icon={Activity} min={limits.minSpm ?? 0} max={limits.maxSpm ?? config.equipment?.ratedSpm} target={config.operating?.targetSpm} /><Kpi label="Flow rate" displayValue={flow} unit="LPM" tone="yellow" icon={Droplet} min={limits.minFlowRate ?? 0} max={limits.maxFlowRate ?? config.equipment?.ratedFlowRate} target={config.operating?.targetFlowRate} /><Kpi label="Motor power" displayValue={power} unit="kW" tone="yellow" icon={Zap} min={limits.minMotorPower ?? 0} max={limits.maxMotorPower ?? config.equipment?.ratedPower} /><Kpi label="Run hours" displayValue={runHours} unit="hrs" icon={Timer} variant="clock" /><Kpi label="Pump availability" displayValue={n(read('pump_availability', 'PumpAvailability'))} unit="%" icon={Settings2} variant="ring" min={0} max={100} /></div>
        <div className="mt-2 grid gap-2 xl:grid-cols-12"><Panel title="Power End Status" icon={Cog} className="xl:col-span-3"><StatusRow label="Gearbox" displayValue={read('gearbox_status', 'GearboxStatus')} tone={statusTone(read('gearbox_status', 'GearboxStatus'))} /><StatusRow label="Crankshaft" displayValue={read('crankshaft_status', 'CrankshaftStatus')} tone={statusTone(read('crankshaft_status', 'CrankshaftStatus'))} /><StatusRow label="Lubrication" displayValue={read('lubrication_status', 'lube_pump_status', 'LubricationStatus')} tone={statusTone(read('lubrication_status', 'lube_pump_status', 'LubricationStatus'))} /><StatusRow label="Oil pressure" displayValue={oilPressure} unit="bar" tone={oilTone} /><StatusRow label="Bearing temperature" displayValue={bearingTemp} unit="°C" tone="normal" /><StatusRow label="Vibration RMS" displayValue={vibration} unit="mm/s" tone={vibrationTone} /></Panel><Panel title="Piston & Liner Analytics" icon={Gauge} className="xl:col-span-3"><PistonTable read={read} /></Panel><Panel title="Fluid End Status" icon={Droplet} className="xl:col-span-3"><StatusRow label="Valves" displayValue={read('valve_status', 'ValveStatus')} tone={statusTone(read('valve_status', 'ValveStatus'))} /><StatusRow label="Type" displayValue={config.equipment?.fluidEndType} /><StatusRow label="Fluid end temperature" displayValue={fluidEndTemp} unit="°C" tone="normal" /><StatusRow label="Pressure rating" displayValue={n(config.equipment?.pressureRating)} unit="psi" /><StatusRow label="Condition" displayValue={config.equipment?.fluidEndCondition} tone={statusTone(config.equipment?.fluidEndCondition)} /></Panel><Panel title="Discharge & Suction Status" icon={Gauge} className="xl:col-span-3"><div className="grid grid-cols-2 gap-2"><PressureStatusGauge title="Discharge" reading={discharge} unit="psi" tone={dischargeTone} min={limits.minDischargePressure} max={limits.maxDischargePressure} target={config.operating?.targetDischargePressure} color="red" footer={{ label: 'Pressure variation', value: pressureVariation == null ? null : `${value(pressureVariation)}%` }} /><PressureStatusGauge title="Suction" reading={suction} unit="bar" tone={suctionTone} min={limits.minSuctionPressure} max={limits.maxSuctionPressure} target={config.operating?.targetSuctionPressure} footer={{ label: 'Flow rate', value: flow == null ? null : `${value(flow, 0)} LPM` }} /></div></Panel></div>
        <div className="mt-2 grid gap-2 xl:grid-cols-12"><Panel title="Operating Summary" icon={Timer} className="xl:col-span-4"><StatusRow label="Total strokes today" displayValue={strokesToday} unit="strokes" /><StatusRow label="Total lifetime strokes" displayValue={read('stroke_count', 'StrokeCount', 'TotalStrokes')} unit="strokes" /><StatusRow label="Run hours" displayValue={runHours} unit="hrs" /><StatusRow label="Average SPM today" displayValue={average('spm')} unit="SPM" /><StatusRow label="Average SPP today" displayValue={average('pressure')} unit="psi" /><StatusRow label="Average flow today" displayValue={average('flow')} unit="LPM" /></Panel><Panel title="Pump Condition" icon={Thermometer} className="xl:col-span-5"><div className="grid grid-cols-2 gap-2 xl:grid-cols-4"><ConditionGauge label="Power end temp" reading={powerEndTemp} unit="°C" tone={tempTone} min={limits.minPowerEndTemperature} max={limits.maxPowerEndTemperature} icon={Thermometer} /><ConditionGauge label="Vibration RMS" reading={vibration} unit="mm/s" tone={vibrationTone} min={limits.minVibration} max={limits.maxVibration} icon={Activity} /><ConditionGauge label="Lube oil pressure" reading={oilPressure} unit="bar" tone={oilTone} min={limits.minLubricationOilPressure} max={limits.maxLubricationOilPressure} icon={Droplet} /><ConditionGauge label="Suction condition" reading={suction} unit="bar" tone={suctionTone} min={limits.minSuctionPressure} max={limits.maxSuctionPressure} icon={Gauge} /></div></Panel><Panel title="Maintenance Timeline" icon={Wrench} className="xl:col-span-3">{maintenanceRows.length ? <div className="space-y-3">{maintenanceRows.map(([label, date]) => <div key={label} className="flex items-center gap-2 border-l-2 border-cyan-400 pl-2"><CheckCircle2 size={15} className="text-cyan-300" /><div><b className="block text-xs text-white">{label}</b><span className="text-[10px] text-slate-400">{timestamp(date)}</span></div></div>)}</div> : <p className="py-8 text-center text-xs font-bold uppercase text-slate-500">No maintenance records available</p>}</Panel></div>
        <div className="mt-2 grid gap-2 xl:grid-cols-12"><Panel title="Performance Summary" icon={Zap} className="xl:col-span-4"><div className="flex items-center gap-4"><SemiGauge label="Overall performance" reading={efficiency} unit="%" tone={efficiency == null ? 'none' : 'normal'} min={0} max={100} /><div className="flex-1"><StatusRow label="Volumetric efficiency" displayValue={efficiency} unit="%" /><StatusRow label="Mechanical efficiency" displayValue={null} unit="%" /><StatusRow label="Energy utilization" displayValue={null} unit="%" /><StatusRow label="Pump availability" displayValue={null} unit="%" /></div></div></Panel><Panel title="Fluid And Mud Overview" icon={Droplet} className="xl:col-span-4">{fluidMud.length ? <div className="grid grid-cols-2 gap-2">{fluidMud.map(([label, item, unit]) => <div key={label} className="rounded border border-cyan-400/20 bg-[#051827] p-3"><p className="text-[10px] font-bold uppercase text-slate-400">{label}</p><b className="text-lg text-cyan-200">{value(item)} <small className="text-[10px] text-slate-400">{unit}</small></b></div>)}</div> : <p className="py-8 text-center text-xs font-bold uppercase text-slate-500">No mud-system tags available</p>}</Panel><Panel title="Insights & Recommendations" icon={AlertTriangle} className="xl:col-span-4">{insights.length ? <div className="space-y-2">{insights.map(([kind, title, action]) => <div key={title} className="flex gap-2 text-xs"><span className={kind === 'normal' ? 'text-emerald-400' : 'text-yellow-300'}>{kind === 'normal' ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}</span><p><b className={kind === 'normal' ? 'text-emerald-300' : 'text-yellow-200'}>{title}</b><br /><span className="text-slate-400">{action}</span></p></div>)}</div> : <p className="py-8 text-center text-xs font-bold uppercase text-slate-500">Waiting for configured live conditions</p>}</Panel></div>
        {configure && <div className="fixed inset-0 z-[120] grid place-items-center bg-black/70 p-4"><form onSubmit={save} className="w-full max-w-2xl rounded border border-cyan-400/40 bg-[#061d2c] p-5"><div className="mb-4 flex justify-between"><div><h2 className="text-base font-black text-cyan-200">{pumpId} operating limits</h2><p className="text-xs text-slate-400">Gauges and rule-based recommendations use these saved engineering limits.</p></div><button type="button" onClick={() => setConfigure(false)} className="text-sm text-slate-400">Close</button></div><div className="grid gap-3 sm:grid-cols-3">{[['maxDischargePressure', 'Max discharge pressure', limits.maxDischargePressure], ['targetDischargePressure', 'Target discharge pressure', config.operating?.targetDischargePressure], ['minSuctionPressure', 'Min suction pressure', limits.minSuctionPressure], ['maxSuctionPressure', 'Max suction pressure', limits.maxSuctionPressure], ['targetSuctionPressure', 'Target suction pressure', config.operating?.targetSuctionPressure], ['maxVibration', 'Max vibration', limits.maxVibration], ['maxPowerEndTemperature', 'Max power end temperature', limits.maxPowerEndTemperature], ['minLubricationOilPressure', 'Min lube oil pressure', limits.minLubricationOilPressure], ['maxLubricationOilPressure', 'Max lube oil pressure', limits.maxLubricationOilPressure], ['maxPressureVariation', 'Max pressure variation %', limits.maxPressureVariation], ['litersPerStroke', 'Pump displacement (L/stroke)', config.displacement?.litersPerStroke]].map(([name, label, initial]) => <label key={name} className="text-xs text-slate-300">{label}<input name={name} type="number" step="any" min="0" defaultValue={initial ?? ''} className="mt-1 w-full border border-slate-600 bg-slate-950 p-2 text-white" /></label>)}</div><div className="mt-5 flex justify-end gap-2"><button type="button" onClick={() => setConfigure(false)} className="border border-slate-600 px-3 py-2 text-xs font-bold">Cancel</button><button disabled={saving} className="border border-cyan-300 bg-cyan-400/15 px-3 py-2 text-xs font-black text-cyan-100">{saving ? 'Saving...' : 'Save limits'}</button></div></form></div>}
    </div>;
}
