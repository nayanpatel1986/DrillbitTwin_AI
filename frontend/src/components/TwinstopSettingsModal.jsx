import React, { useEffect, useRef, useState } from 'react';
import { Settings, X } from 'lucide-react';
import { getModbusDevices } from '../api';
import { PlcWriteNotice, plcErrorText, usePlcWriteStatus, writePlcFloat } from '../plcWrite';
import { formatReading } from '../telemetry';
import NumericKeypad from './NumericKeypad';

const SETPOINTS = [
    { id: 'crown', label: 'Crown-o-matic', address: 2308, field: 'Crownomatic', unit: 'm' },
    { id: 'floor', label: 'Floor-o-matic', address: 2306, field: 'Flooromatic', unit: 'm' },
    { id: 'offset', label: 'Alarm offset', address: 2312, field: 'AlarmOffset', unit: 'm' },
    { id: 'air', label: 'Air pressure set point', address: 2318, field: 'AirPressureSetPoint', unit: 'psi' },
];
const EMPTY = { crown: '', floor: '', offset: '', air: '' };

/** Crown/floor setpoints. The keypad only fills the box: a value is sent when, and only when, "Send" is pressed. */
export default function TwinstopSettingsModal({ isOpen, onClose, data }) {
    const [values, setValues] = useState(EMPTY);
    const [deviceId, setDeviceId] = useState(null);
    const [busy, setBusy] = useState(null);
    const [message, setMessage] = useState(null);
    const [keypad, setKeypad] = useState(null);
    const plc = usePlcWriteStatus(isOpen);
    const latest = useRef(data);
    latest.current = data;

    // Filled in once on opening. Live readings keep updating beside the box, never inside it, so a value being
    // entered is not replaced by the next sample.
    useEffect(() => {
        if (!isOpen) return undefined;
        let live = true;
        setValues(Object.fromEntries(SETPOINTS.map(item => [item.id, latest.current?.[item.field] == null ? '' : String(latest.current[item.field])])));
        setMessage(null);
        getModbusDevices()
            .then(devices => { if (live) setDeviceId((devices || []).find(device => device.device_type === 'daq10')?.id ?? null); })
            .catch(() => { if (live) setDeviceId(null); });
        return () => { live = false; };
    }, [isOpen]);

    if (!isOpen) return null;

    const send = async (item) => {
        setBusy(item.id);
        setMessage(null);
        try {
            if (deviceId == null) throw new Error('The DAQ-10 device is not configured. Nothing was sent.');
            await writePlcFloat(deviceId, item.address, values[item.id]);
            setMessage({ ok: true, text: `${item.label} ${values[item.id]} ${item.unit} sent. Check that the current value changes.` });
        } catch (error) {
            setMessage({ ok: false, text: `${item.label}: ${plcErrorText(error)}` });
        } finally {
            setBusy(null);
        }
    };

    return (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 p-4">
            <div role="dialog" aria-modal="true" aria-label="Twinstop setpoints" className="relative w-full max-w-md overflow-hidden rounded-2xl border border-nov-border bg-nov-card shadow-2xl">
                <div className="flex items-center justify-between border-b border-nov-border bg-white/5 p-4">
                    <div className="flex items-center gap-2">
                        <Settings className="h-5 w-5 text-cyan-400" aria-hidden="true" />
                        <span className="text-base font-bold text-white">Twinstop setpoints</span>
                    </div>
                    <button type="button" onClick={onClose} aria-label="Close" className="rounded-lg p-1 transition-colors hover:bg-white/10">
                        <X className="h-5 w-5 text-gray-400" />
                    </button>
                </div>
                <div className="space-y-5 p-5">
                    <PlcWriteNotice status={plc} />
                    {SETPOINTS.map(item => (
                        <div key={item.id} className="space-y-1.5">
                            <div className="flex items-center justify-between">
                                <span className="text-sm font-semibold text-gray-200">{item.label}</span>
                                <span className="text-sm tabular-nums text-cyan-300">Now {formatReading(data?.[item.field], 2)} {item.unit}</span>
                            </div>
                            <div className="flex gap-2">
                                <input type="text" readOnly value={values[item.id]} placeholder="Tap to enter" aria-label={`New ${item.label}`}
                                    onClick={() => setKeypad(item)} disabled={!plc.enabled}
                                    className="flex-1 cursor-pointer select-none rounded-lg border border-white/10 bg-[#0f172a] px-3 py-2 text-base tabular-nums text-white disabled:cursor-not-allowed disabled:opacity-60" />
                                <button type="button" onClick={() => send(item)} disabled={!plc.enabled || busy !== null || values[item.id] === ''}
                                    className="rounded-lg bg-cyan-700 px-4 py-2 text-sm font-bold text-white transition-colors hover:bg-cyan-600 disabled:cursor-not-allowed disabled:opacity-50">
                                    {busy === item.id ? 'Sending…' : 'Send'}
                                </button>
                            </div>
                        </div>
                    ))}
                    {message && <p role={message.ok ? 'status' : 'alert'} className={`rounded-lg border px-3 py-2 text-xs ${message.ok ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200' : 'border-red-500/30 bg-red-500/10 text-red-200'}`}>{message.text}</p>}
                </div>
                <p className="border-t border-white/5 bg-white/5 p-3 text-center text-xs text-amber-200">These setpoints affect the rig's safety shutdown.</p>
            </div>
            <NumericKeypad isOpen={!!keypad} title="Twinstop setpoints" fieldLabel={keypad?.label || ''} initialValue={keypad ? values[keypad.id] : ''}
                unit={keypad?.unit || ''} onCancel={() => setKeypad(null)}
                onAccept={(value) => { setValues(previous => ({ ...previous, [keypad.id]: String(value) })); setKeypad(null); }} />
        </div>
    );
}
