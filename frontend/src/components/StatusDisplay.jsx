import React from 'react';
import { statusFill, statusText } from '../display';

/** Round status light. Pulses only while an alarm or warning is active. */
export function StatusDot({ tone = 'none', className = '' }) {
    const active = tone === 'alarm' || tone === 'warn';
    return <span aria-hidden="true" className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${statusFill(tone)} ${active ? 'animate-pulse' : ''} ${className}`} />;
}

/** Status word in the standard colour, for example RUNNING, STOPPED or NO DATA. */
export function StatusText({ state, className = '' }) {
    return <span className={`font-black uppercase ${statusText(state.tone)} ${className}`}>{state.label}</span>;
}

/** Alarm tag. critical = red (HH / LL, safety device acting), otherwise amber (H / L, approaching a limit). */
export function AlarmTag({ critical = false, size = 'md', children }) {
    return (
        <div role="alert" className={`st-alarm-tag ${critical ? 'is-alarm' : 'is-warn'} ${size === 'sm' ? 'is-sm' : ''}`}>
            <span aria-hidden="true" />
            {children}
        </div>
    );
}
