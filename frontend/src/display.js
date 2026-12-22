// Display standard for the whole app: one look for values, status and alarms.
//
//   Values   white digits, grey unit. A value is coloured only when it is outside an alarm limit.
//   Missing  "--" in grey. Missing data is never shown as 0, OFF or an alarm.
//   Status   ok (green) running / healthy, info (blue) a normal state worth noting,
//            off (grey) stopped, none (grey) no data.
//   Alarms   warn (amber) H / L, alarm (red) HH / LL. Red and amber are used for nothing else.
//
// The same colours are the --st-* variables in index.css and the emerald / amber / red Tailwind scales.
import { formatReading, numeric } from './telemetry.js';

export const NO_VALUE = '--';
export const NO_DATA = 'NO DATA';

export const STATUS_HEX = Object.freeze({
    ok: '#34d399', info: '#38bdf8', warn: '#fbbf24', alarm: '#f87171', off: '#94a3b8', none: '#64748b', value: '#f8fafc',
});

const TEXT = { ok: 'text-emerald-400', info: 'text-sky-400', warn: 'text-amber-400', alarm: 'text-red-400', off: 'text-slate-400', none: 'text-slate-500', value: 'text-white' };
const FILL = { ok: 'bg-emerald-400', info: 'bg-sky-400', warn: 'bg-amber-400', alarm: 'bg-red-400', off: 'bg-slate-500', none: 'bg-slate-600', value: 'bg-sky-400' };
const BOX = {
    ok: 'bg-emerald-500/10 border-emerald-500/30', info: 'bg-sky-500/10 border-sky-500/30', warn: 'bg-amber-500/10 border-amber-500/40',
    alarm: 'bg-red-500/10 border-red-500/40', off: 'bg-white/[0.03] border-white/10', none: 'bg-white/[0.03] border-white/10',
};
export const statusText = tone => TEXT[tone] || TEXT.none;
export const statusFill = tone => FILL[tone] || FILL.none;
export const statusBox = tone => BOX[tone] || BOX.none;

/** Running state of a machine from its speed. No reading = NO DATA, never STOPPED. */
export function runState(speed, above = 0) {
    const value = numeric(speed);
    if (value == null) return { code: 'NO_DATA', label: NO_DATA, tone: 'none' };
    return value > above ? { code: 'RUNNING', label: 'RUNNING', tone: 'ok' } : { code: 'STOPPED', label: 'STOPPED', tone: 'off' };
}

// Parameters without a low alarm (gas, WOB) or without a high alarm (rig air pressure).
const NO_LOW = ['LELGasSS', 'LELGasBN', 'H2SGasSS', 'H2SGasBN', 'WOB'];
const NO_HIGH = ['rap'];

/** Alarm level of a value against its saved limits: 'HH' | 'H' | 'L' | 'LL' | null. */
export function alarmLevel(reading, limits, paramKey) {
    const value = numeric(reading);
    if (value == null || !limits) return null;
    // A cleared limit is stored as null. It means "no limit", not 0.
    const { highHigh, high, low, lowLow } = Object.fromEntries(['highHigh', 'high', 'low', 'lowLow'].map(k => [k, numeric(limits[k])]));
    if (!NO_HIGH.includes(paramKey)) {
        if (highHigh != null && value >= highHigh) return 'HH';
        if (high != null && value >= high) return 'H';
    }
    // An exact 0 cannot be told apart from an offline sensor here, so it does not raise a low alarm.
    if (value !== 0 && !NO_LOW.includes(paramKey)) {
        if (lowLow != null && value <= lowLow) return 'LL';
        if (low != null && value <= low) return 'L';
    }
    return null;
}

export const isCritical = level => level === 'HH' || level === 'LL';
export const alarmTone = level => (!level ? null : isCritical(level) ? 'alarm' : 'warn');
export const alarmLabel = level => ({ HH: 'HIGH HIGH', H: 'HIGH', L: 'LOW', LL: 'LOW LOW' }[level] || '');

export { formatReading, numeric };
