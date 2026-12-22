import React, { useState, useEffect } from 'react';
import api, { getPreference, setPreference } from '../api';
import { Gauge, ArrowDownCircle, MapPin, LogOut, Layers, Truck } from 'lucide-react';
import { useRealtimeData } from '../hooks/useRealtimeData';
import SetDepthModal from './SetDepthModal';
import WellManagementModal from './WellManagementModal';
import CentralMessageModal from './CentralMessageModal';
import { isViewer } from '../auth';
import { operationState } from '../pages/drillingOverviewModel';
import { STATUS_HEX } from '../display';

export default function WellManager({ role }) {
    const [activeWell, setActiveWell] = useState(null);
    const [isSetDepthModalOpen, setIsSetDepthModalOpen] = useState(false);
    const [isWellModalOpen, setIsWellModalOpen] = useState(false);
    const [isCentralMessageOpen, setIsCentralMessageOpen] = useState(false);
    const [currentTime, setCurrentTime] = useState(new Date());
    const [globalAlarmsEnabled, setGlobalAlarmsEnabled] = useState(() => {
        return localStorage.getItem('global_alarms_enabled') !== 'false';
    });
    
    const [rigName, setRigName] = useState('NOT SET');
    const [isEditingRigName, setIsEditingRigName] = useState(false);
    const [tempRigName, setTempRigName] = useState('');

    useEffect(() => {
        getPreference('rig_name').then((pref) => {
            if (pref && pref.value) {
                setRigName(pref.value);
            }
        }).catch(err => console.error("Failed to load rig name", err));
    }, []);

    const { data: wsData } = useRealtimeData();
    const data = wsData || {};
    
    const getVal = (k) => {
        const val = data?.[k];
        return (typeof val === 'number') ? val : null;
    };

    // Activity = Rig Analytics operation classifier (same as the Drilling Overview crown plate), not the DAQ-10
    // activity register. Refreshed every 30 s; "Unknown" when the classifier has no recent data.
    const [opCurrent, setOpCurrent] = useState(null);
    useEffect(() => {
        let gone = false;
        // light /analytics/current; an analytics program that is not restarted yet after an update only has /analytics/drilling
        const load = () => api.get('/analytics/current', { params: { range: '-15m' }, timeout: 30000 })
            .catch(e => (e?.response?.status === 404 ? api.get('/analytics/drilling', { params: { range: '-15m' }, timeout: 30000 }) : Promise.reject(e)))
            .then(r => { if (!gone) setOpCurrent(r.data?.current || null); })
            .catch(() => { if (!gone) setOpCurrent(null); });
        load();
        const t = setInterval(() => { if (!document.hidden) load(); }, 30000);
        return () => { gone = true; clearInterval(t); };
    }, []);
    const operation = operationState(opCurrent);
    const getActivityLabel = () => operation.label.toUpperCase();

    const depth = getVal('Depth');
    const bitDepth = getVal('BitDepth');
    const rigActivity = getActivityLabel();
    // An operation is a state, not an alarm: green while making hole, blue for the rest, grey when unknown.
    const activityHex = rigActivity.startsWith('DRILLING') ? STATUS_HEX.ok
        : !operation.op || rigActivity.startsWith('UNKNOWN') ? STATUS_HEX.off : STATUS_HEX.info;

    const fetchWell = async () => {
        try {
            const response = await api.get('/wells/active');
            setActiveWell(response.data || null);
        } catch (err) { /* ignore */ }
    };

    useEffect(() => {
        fetchWell();
        const timer = setInterval(fetchWell, 15000);
        return () => clearInterval(timer);
    }, []);

    useEffect(() => {
        const handleActiveWellChanged = (event) => {
            if (event?.detail !== undefined) {
                setActiveWell(event.detail || null);
            } else {
                fetchWell();
            }
        };

        window.addEventListener('active_well_changed', handleActiveWellChanged);
        return () => {
            window.removeEventListener('active_well_changed', handleActiveWellChanged);
        };
    }, []);

    useEffect(() => {
        const timer = setInterval(() => {
            setCurrentTime(new Date());
        }, 1000);
        return () => clearInterval(timer);
    }, []);

    useEffect(() => {
        const show = () => setIsCentralMessageOpen(true);
        window.addEventListener('open_central_messages', show);
        return () => window.removeEventListener('open_central_messages', show);
    }, []);

    const handleTrigger = () => {
        setIsSetDepthModalOpen(true);
    };

    const toggleAlarms = () => {
        const newState = !globalAlarmsEnabled;
        setGlobalAlarmsEnabled(newState);
        localStorage.setItem('global_alarms_enabled', newState.toString());
        window.dispatchEvent(new Event('global_alarms_toggled'));
    };

    const [currentBg, setCurrentBg] = useState(() => {
        return localStorage.getItem('drillbit_twin_bg_theme') || '#0b0c10';
    });

    const THEME_PRESETS = {
        '#0b0c10': { bg: '#0b0c10', card: '#151e32', border: 'rgba(255, 255, 255, 0.08)', text: '#ffffff' }, // Navy (Classic)
        '#030712': { bg: '#030712', card: '#0f172a', border: 'rgba(255, 255, 255, 0.06)', text: '#ffffff' }, // Black
        '#1e293b': { bg: '#1e293b', card: '#0f172a', border: 'rgba(255, 255, 255, 0.06)', text: '#ffffff' }, // Slate
        '#020617': { bg: '#020617', card: '#0b1329', border: 'rgba(255, 255, 255, 0.08)', text: '#ffffff' }, // Midnight
        '#18181b': { bg: '#18181b', card: '#27272a', border: 'rgba(255, 255, 255, 0.1)',  text: '#ffffff' }, // Charcoal
        '#062016': { bg: '#062016', card: '#0a3625', border: 'rgba(255, 255, 255, 0.08)', text: '#ffffff' }, // Forest
        '#27050f': { bg: '#27050f', card: '#470b1d', border: 'rgba(255, 255, 255, 0.1)',  text: '#ffffff' }, // Burgundy
        '#e2e8f0': { bg: '#e2e8f0', card: '#ffffff', border: 'rgba(0, 0, 0, 0.08)',          text: '#0f172a' }, // Silver (Light)
        '#f8fafc': { bg: '#f8fafc', card: '#ffffff', border: 'rgba(0, 0, 0, 0.06)',          text: '#0f172a' }, // Ice (Light)
        '#f5f2eb': { bg: '#f5f2eb', card: '#ffffff', border: 'rgba(0, 0, 0, 0.06)',          text: '#0f172a' }  // Sand (Light)
    };

    const applyTheme = (color) => {
        const theme = THEME_PRESETS[color] || THEME_PRESETS['#0b0c10'];
        const root = document.documentElement;
        root.style.setProperty('--bg-theme', theme.bg);
        root.style.setProperty('--card-bg', theme.card);
        root.style.setProperty('--card-border', theme.border);
        root.style.setProperty('--text-color', theme.text);
        
        if (['#e2e8f0', '#f8fafc', '#f5f2eb'].includes(color)) {
            root.setAttribute('data-theme', 'light');
        } else {
            root.setAttribute('data-theme', 'dark');
        }
    };

    useEffect(() => {
        applyTheme(currentBg);
    }, [currentBg]);

    const selectTheme = (color) => {
        setCurrentBg(color);
        localStorage.setItem('drillbit_twin_bg_theme', color);
        window.dispatchEvent(new Event('bg_theme_changed'));
    };

    const isOperatorRole = role === 'operator';
    const isViewerRole = isViewer(role);

    return (
        <>
            <div className="hdr-d relative z-40 flex items-center gap-2.5 px-3" style={{ height: 76, background: 'linear-gradient(90deg, #0a1020, #0f1a33 50%, #0a1020)', borderBottom: '1px solid rgba(99,102,241,0.3)' }}>
                <style>{`
                    @media (max-width: 1599px) {
                        .hdr-d { gap: 6px !important; padding-left: 6px !important; padding-right: 6px !important; }
                        .hdr-d .hdr-pill { gap: 8px !important; padding-right: 10px !important; padding-left: 5px !important; }
                        .hdr-d .hdr-ic { width: 30px !important; height: 30px !important; }
                        .hdr-d .hdr-ic svg { width: 15px; height: 15px; }
                        .hdr-d .hdr-val { font-size: 16px !important; }
                        .hdr-d .hdr-sub { display: none; }
                        .hdr-d .hdr-pill > span:last-child > span:first-child { font-size: 9px !important; letter-spacing: 0.1em !important; }
                        .hdr-d .hdr-page { padding-left: 12px !important; padding-right: 8px !important; font-size: 12px !important; letter-spacing: 0.06em !important; }
                        .hdr-d .hdr-page svg { display: none; }
                    }
                `}</style>
                {/* Rig name - click to edit when no well is active; the active well's rig ID is shown otherwise */}
                <HdrPill icon={Truck} label="Rig name" color="#a78bfa"
                         onClick={!activeWell && !isEditingRigName ? () => { setTempRigName(rigName); setIsEditingRigName(true); } : undefined}
                         title={activeWell ? 'Rig ID from active well; edit it in Well Management' : 'Click to edit rig name'}
                         value={isEditingRigName && !activeWell ? (
                             <input
                                 type="text"
                                 autoFocus
                                 value={tempRigName}
                                 onChange={(e) => setTempRigName(e.target.value)}
                                 onBlur={() => {
                                     if (tempRigName.trim() && tempRigName.trim() !== rigName) {
                                         setRigName(tempRigName.trim());
                                         setPreference('rig_name', { value: tempRigName.trim() });
                                     }
                                     setIsEditingRigName(false);
                                 }}
                                 onKeyDown={(e) => {
                                     if (e.key === 'Enter') {
                                         if (tempRigName.trim() && tempRigName.trim() !== rigName) {
                                             setRigName(tempRigName.trim());
                                             setPreference('rig_name', { value: tempRigName.trim() });
                                         }
                                         setIsEditingRigName(false);
                                     } else if (e.key === 'Escape') {
                                         setIsEditingRigName(false);
                                     }
                                 }}
                                 className="w-[170px] rounded border border-violet-300/50 bg-slate-950/60 px-1 py-0.5 text-[17px] font-black text-white outline-none"
                             />
                         ) : (activeWell ? (activeWell.rig?.trim() || 'NOT SET') : rigName)} />

                {/* Operator: global alarm toggle */}
                {isOperatorRole && (
                    <button
                        type="button"
                        onClick={toggleAlarms}
                        className="shrink-0 rounded-full px-5 uppercase transition-transform active:scale-95"
                        style={{ height: 50, fontSize: 12, fontWeight: 900, letterSpacing: '0.1em',
                                 color: globalAlarmsEnabled ? '#0b1220' : '#fff',
                                 background: globalAlarmsEnabled ? '#e2e8f0' : '#991b1b',
                                 border: globalAlarmsEnabled ? '1px solid #fff' : '1px solid #f87171',
                                 boxShadow: globalAlarmsEnabled ? '0 0 14px rgba(226,232,240,0.35)' : '0 0 14px rgba(248,113,113,0.5)' }}
                    >
                        Alarm {globalAlarmsEnabled ? 'enabled' : 'disabled'}
                    </button>
                )}

                <HdrPill icon={Gauge} label="Activity" value={rigActivity} color={activityHex} grow={1.15} />
                <HdrPill icon={ArrowDownCircle} label="Hole depth" value={depth == null ? '--' : depth.toFixed(2)} unit="m" color="#22d3ee"
                         onClick={!isViewerRole ? handleTrigger : undefined} title={!isViewerRole ? 'Click to set depth' : 'Hole Depth (read-only)'} />
                <HdrPill icon={MapPin} label="Bit position" value={bitDepth == null ? '--' : bitDepth.toFixed(2)} unit="m" color="#60a5fa"
                         onClick={!isViewerRole ? handleTrigger : undefined} title={!isViewerRole ? 'Click to set depth' : 'Bit Position (read-only)'} />
                <HdrPill icon={Layers} label="Active well" color="#34d399" valueId="activewellid"
                         value={activeWell ? activeWell.name : 'NO WELL LOADED'}
                         onClick={isViewerRole ? undefined : () => setIsWellModalOpen(true)}
                         title={isViewerRole ? 'Well management is disabled in viewer mode' : 'Open Well Management'} />

                {!isOperatorRole && (
                    <button
                        type="button"
                        onClick={() => { localStorage.removeItem('token'); window.location.href = '/login'; }}
                        className="flex shrink-0 items-center justify-center rounded-full transition-colors hover:brightness-125 focus:outline-none focus:ring-2 focus:ring-sky-300/60"
                        style={{ width: 48, height: 48, background: 'rgba(15,23,42,0.6)', border: '1px solid rgba(148,163,184,0.45)', color: '#e2e8f0' }}
                        title="Logout"
                        aria-label="Logout"
                    >
                        <LogOut size={19} strokeWidth={2} />
                    </button>
                )}

            <SetDepthModal 
                isOpen={isSetDepthModalOpen}
                onClose={() => setIsSetDepthModalOpen(false)}
                currentDepth={depth}
                currentBitDepth={bitDepth}
            />
            <WellManagementModal 
                isOpen={isWellModalOpen}
                onClose={() => setIsWellModalOpen(false)}
                onWellChanged={fetchWell}
            />
            <CentralMessageModal
                isOpen={isCentralMessageOpen}
                onClose={() => setIsCentralMessageOpen(false)}
                role={role}
            />
        </div>

        </>
    );
}

/* Top-row pill (design D): icon, label and value. Display only; clicks are passed in. */
function hexA(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}
function HdrPill({ icon: Icon, label, value, unit, sub, color, grow = 1, onClick, title, valueId }) {
    return (
        <div
            onClick={onClick}
            title={title}
            className={`hdr-pill flex min-w-0 items-center gap-3 rounded-full pl-2 transition-[filter,transform] ${onClick ? 'cursor-pointer hover:brightness-125' : ''}`}
            style={{ flex: `${grow} 1 0`, paddingRight: 18, height: 52,
                     background: `linear-gradient(90deg, ${hexA(color, 0.24)}, rgba(15,23,42,0.6))`,
                     border: `1px solid ${hexA(color, 0.45)}`, boxShadow: `0 0 18px -6px ${hexA(color, 0.7)}` }}
        >
            <span className="hdr-ic flex shrink-0 items-center justify-center rounded-full" style={{ width: 38, height: 38, background: color, color: '#0b1220', boxShadow: `0 0 12px ${color}` }}>
                <Icon size={19} strokeWidth={2.5} />
            </span>
            <span className="flex min-w-0 flex-col" style={{ gap: 4 }}>
                <span className="truncate uppercase" style={{ fontSize: 10.5, fontWeight: 800, letterSpacing: '0.16em', color: '#cbd5e1', lineHeight: 1 }}>{label}</span>
                <span className="flex min-w-0 items-baseline gap-1.5" style={{ lineHeight: 1 }}>
                    <span id={valueId} className="hdr-val truncate tabular-nums" style={{ fontSize: 21, fontWeight: 900, color: '#fff' }}>{value}</span>
                    {unit && <span style={{ fontSize: 12, fontWeight: 800, color }}>{unit}</span>}
                    {sub && <span className="hdr-sub truncate" style={{ fontSize: 11, fontWeight: 800, color: '#a5b4fc', marginLeft: 6 }}>{sub}</span>}
                </span>
            </span>
        </div>
    );
}

