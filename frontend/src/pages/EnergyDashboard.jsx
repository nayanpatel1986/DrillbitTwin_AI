import React, { useMemo } from 'react';
import { Box, Grid, Paper, Typography, useTheme } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import {
    Area,
    AreaChart,
    Bar,
    BarChart,
    CartesianGrid,
    Cell,
    ComposedChart,
    Line,
    Pie,
    PieChart,
    ResponsiveContainer,
    Scatter,
    ScatterChart,
    Tooltip,
    XAxis,
    YAxis,
    ZAxis,
} from 'recharts';
import {
    Activity,
    BatteryCharging,
    Fuel,
    Gauge,
    ShieldAlert,
    TimerReset,
    Zap
} from 'lucide-react';
import { useRealtimeData } from '../hooks/useRealtimeData';

const generatorPalette = ['#7CFC5A', '#4ADE80', '#22C55E', '#64748B'];
const trendPalette = ['#84CC16', '#22D3EE', '#60A5FA', '#F59E0B'];

const toNumber = (value, fallback = NaN) => {
    if (value == null || value === '') return fallback;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
};

const formatValue = (value, digits = 0) => {
    const parsed = value == null || value === '' ? NaN : Number(value);
    if (!Number.isFinite(parsed)) return '--';
    return parsed.toFixed(digits);
};

const formatCompact = (value, digits = 2) => {
    const parsed = value == null || value === '' ? NaN : Number(value);
    if (!Number.isFinite(parsed)) return '--';
    return parsed.toLocaleString('en-US', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    });
};

const StatCard = ({ icon: Icon, title, value, unit, sub, accent }) => (
    <Paper
        elevation={0}
        sx={{
            p: 1.25,
            minHeight: 86,
            display: 'flex',
            alignItems: 'center',
            gap: 1,
            borderRadius: 2,
            bgcolor: '#0c1729',
            border: '1px solid rgba(96,165,250,0.16)',
            boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.03)',
        }}
    >
        <Box
            sx={{
                width: 42,
                height: 42,
                borderRadius: '50%',
                display: 'grid',
                placeItems: 'center',
                color: accent,
                bgcolor: `${accent}1f`,
                border: `1px solid ${accent}55`,
                flexShrink: 0,
            }}
        >
            <Icon size={20} />
        </Box>
        <Box sx={{ minWidth: 0, display: 'grid', gap: 0.15 }}>
            <Typography sx={{ color: '#9FB3D9', fontSize: '0.62rem', fontWeight: 800, letterSpacing: 0.65, textTransform: 'uppercase', lineHeight: 1.2 }}>
                {title}
            </Typography>
            <Typography sx={{ color: '#F8FAFC', fontSize: '1.28rem', fontWeight: 900, lineHeight: 1.05, whiteSpace: 'nowrap' }}>
                {value}
                {unit ? <Box component="span" sx={{ color: accent, fontSize: '0.66em', ml: 0.45 }}>{unit}</Box> : null}
            </Typography>
            <Typography sx={{ color: accent, fontSize: '0.68rem', fontWeight: 700, lineHeight: 1.15 }}>
                {sub}
            </Typography>
        </Box>
    </Paper>
);

const GaugeArc = ({ percent, color }) => (
    <Box sx={{ position: 'relative', width: 156, height: 86, overflow: 'hidden' }}>
        <Box
            sx={{
                position: 'absolute',
                left: 0,
                right: 0,
                top: 4,
                height: 154,
                borderRadius: '50%',
                border: '16px solid rgba(148,163,184,0.18)',
                clipPath: 'inset(0 0 48% 0)',
            }}
        />
        <Box
            sx={{
                position: 'absolute',
                left: 0,
                right: 0,
                top: 4,
                height: 154,
                borderRadius: '50%',
                border: `16px solid ${color}`,
                clipPath: `polygon(0 0, ${Math.max(0, Math.min(percent, 100))}% 0, ${Math.max(0, Math.min(percent, 100))}% 100%, 0 100%)`,
                filter: `drop-shadow(0 0 8px ${color}66)`,
            }}
        />
    </Box>
);

const MiniWave = ({ color }) => (
    <Box
        component="svg"
        viewBox="0 0 100 18"
        sx={{ width: 94, height: 18, display: 'block', mx: 'auto', mt: 0.25 }}
    >
        <path
            d="M2 9 C10 3 18 15 26 9 S42 3 50 9 S66 15 74 9 S90 3 98 9"
            fill="none"
            stroke={color}
            strokeWidth="2.3"
            strokeLinecap="round"
            opacity="0.95"
        />
    </Box>
);

const MetricLine = ({ label, value, unit }) => (
    <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}>
        <Typography sx={{ color: '#A8B7D4', fontSize: '0.68rem', fontWeight: 700 }}>{label}</Typography>
        <Typography sx={{ color: '#F8FAFC', fontSize: '0.72rem', fontWeight: 800, whiteSpace: 'nowrap' }}>
            {value}{unit ? ` ${unit}` : ''}
        </Typography>
    </Box>
);

const GeneratorMetricTile = ({ icon: Icon, label, value, unit, color }) => (
    <Box
        sx={{
            minWidth: 0,
            p: 0.55,
            borderRadius: 1,
            bgcolor: 'rgba(15,23,42,0.72)',
            border: '1px solid rgba(148,163,184,0.16)',
            textAlign: 'center',
        }}
    >
        <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 0.25, color: '#A8B7D4', minHeight: 16 }}>
            {Icon ? <Icon size={13} /> : null}
            <Typography sx={{ fontSize: '0.55rem', fontWeight: 900, lineHeight: 1, textTransform: 'uppercase' }}>
                {label}
            </Typography>
        </Box>
        <Typography sx={{ color: '#F8FAFC', fontSize: '0.84rem', fontWeight: 900, lineHeight: 1.15, mt: 0.35 }}>
            {value}
        </Typography>
        <Typography sx={{ color, fontSize: '0.58rem', fontWeight: 800, lineHeight: 1.05 }}>
            {unit || '\u00a0'}
        </Typography>
    </Box>
);

const GeneratorCard = ({ title, data, color, onClick }) => {
    const activePower = toNumber(data.active_power_in_use);
    const gaugeMaxKw = toNumber(data.rated_power_kw);
    const loadPercent = Math.max(0, Math.min(100, (activePower / gaugeMaxKw) * 100));
    const isRunning = toNumber(data.online) > 0 || activePower > 0;
    const pf = toNumber(data.power_factor);
    const waveColor = isRunning ? '#A3E635' : '#D97706';

    return (
        <Paper
            elevation={0}
            onClick={onClick}
            onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onClick?.();
                }
            }}
            role="button"
            tabIndex={0}
            sx={{
                p: 1,
                height: '100%',
                bgcolor: '#0C1626',
                borderRadius: 2,
                border: `1px solid ${isRunning ? `${color}80` : 'rgba(100,116,139,0.4)'}`,
                boxShadow: isRunning ? `0 0 0 1px ${color}20 inset` : 'none',
                cursor: 'pointer',
                transition: 'border-color 120ms ease, box-shadow 120ms ease, transform 120ms ease',
                '&:hover': {
                    borderColor: color,
                    boxShadow: `0 0 16px ${color}22, inset 0 0 0 1px ${color}28`,
                    transform: 'translateY(-1px)',
                },
            }}
        >
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.55 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8, minWidth: 0 }}>
                    <Typography sx={{ color: '#F8FAFC', fontWeight: 900, fontSize: '1.04rem', lineHeight: 1 }}>{title}</Typography>
                </Box>
                <Box
                    sx={{
                        px: 0.75,
                        py: 0.22,
                        borderRadius: 1,
                        color: isRunning ? '#D9F99D' : '#FCD34D',
                        bgcolor: isRunning ? 'rgba(34,197,94,0.18)' : 'rgba(245,158,11,0.18)',
                        border: `1px solid ${isRunning ? 'rgba(34,197,94,0.45)' : 'rgba(245,158,11,0.45)'}`,
                        fontSize: '0.62rem',
                        fontWeight: 900,
                        letterSpacing: 0.4,
                    }}
                >
                    {data.online == null ? 'SOURCE TAG REQUIRED' : isRunning ? 'RUNNING' : 'STOPPED'}
                </Box>
            </Box>

            <Box sx={{ width: 156, mx: 'auto', pt: 0.2 }}>
                <Box sx={{ position: 'relative', height: 128 }}>
                    <GaugeArc percent={Number.isFinite(loadPercent) ? loadPercent : 0} color={color} />
                    <Box sx={{ position: 'absolute', left: 0, right: 0, top: 43, textAlign: 'center' }}>
                        <Typography sx={{ color: '#FFFFFF', fontSize: '1.9rem', fontWeight: 900, lineHeight: 0.95 }}>
                            {formatValue(activePower)}
                            <Box component="span" sx={{ color: '#F8FAFC', fontSize: '0.48em', ml: 0.35 }}>kW</Box>
                        </Typography>
                        <Typography sx={{ color: waveColor, fontSize: '0.82rem', fontWeight: 900, mt: 0.35 }}>
                            {formatValue(loadPercent)}% LOAD
                        </Typography>
                        <Typography sx={{ fontSize: '0.6rem', color: '#94A3B8' }}>RATING CONFIGURATION REQUIRED</Typography>
                    </Box>
                    <Box sx={{ position: 'absolute', left: 0, right: 0, top: 88, display: 'flex', justifyContent: 'space-between' }}>
                        <Typography sx={{ color: '#CBD5E1', fontSize: '0.66rem', fontWeight: 800 }}>0</Typography>
                        <Typography sx={{ color: '#CBD5E1', fontSize: '0.66rem', fontWeight: 800 }}>{formatValue(gaugeMaxKw)}</Typography>
                    </Box>
                </Box>
            </Box>

            <Box sx={{ mt: 0.4, display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 0.45 }}>
                <GeneratorMetricTile icon={Gauge} label="RPM" value={formatValue(data.speed, 0)} color={color} />
                <GeneratorMetricTile icon={Zap} label="Voltage" value={formatValue(data.voltage_ll, 0)} unit="V" color={color} />
                <GeneratorMetricTile icon={Activity} label="Freq." value={formatValue(data.frequency, 1)} unit="Hz" color={color} />
                <GeneratorMetricTile icon={Gauge} label="PF" value={isRunning ? formatValue(pf, 2) : '--'} color={color} />
            </Box>
        </Paper>
    );
};

const PanelTitle = ({ title, right }) => (
    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1 }}>
        <Typography sx={{ color: '#F8FAFC', fontSize: '0.95rem', fontWeight: 900, letterSpacing: 0.8 }}>
            {title}
        </Typography>
        {right ? <Typography sx={{ color: '#9FB3D9', fontSize: '0.72rem', fontWeight: 700 }}>{right}</Typography> : null}
    </Box>
);

const DarkPanel = ({ children, height = '100%' }) => (
    <Paper
        elevation={0}
        sx={{
            p: 1.4,
            height,
            bgcolor: '#0C1626',
            borderRadius: 2,
            border: '1px solid rgba(96,165,250,0.16)',
            boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.03)',
        }}
    >
        {children}
    </Paper>
);

const CompactKpiBox = ({ title, value, unit, accent, subtitle }) => (
    <Box
        sx={{
            p: 0.9,
            minHeight: 74,
            borderRadius: 1.35,
            bgcolor: '#0A1220',
            border: `1px solid ${accent}2f`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
        }}
    >
        <Typography sx={{ color: '#9FB3D9', fontSize: '0.58rem', fontWeight: 800, textTransform: 'uppercase', lineHeight: 1.2 }}>
            {title}
        </Typography>
        <Typography sx={{ color: '#F8FAFC', fontSize: '1.22rem', fontWeight: 900, lineHeight: 1.05 }}>
            {value}
            {unit ? <Box component="span" sx={{ color: accent, fontSize: '0.72em', ml: 0.35 }}>{unit}</Box> : null}
        </Typography>
        {subtitle ? (
            <Typography sx={{ color: '#94A3B8', fontSize: '0.6rem', lineHeight: 1.2 }}>
                {subtitle}
            </Typography>
        ) : null}
    </Box>
);

const FooterSummary = ({ label, value, accent }) => (
    <DarkPanel>
        <Typography sx={{ color: '#9FB3D9', fontSize: '0.68rem', fontWeight: 800, textTransform: 'uppercase' }}>{label}</Typography>
        <Typography sx={{ color: '#F8FAFC', fontSize: '1.15rem', fontWeight: 900, mt: 0.4 }}>{value}</Typography>
        <Box sx={{ mt: 0.8, height: 4, borderRadius: 999, bgcolor: 'rgba(148,163,184,0.15)' }}>
            <Box sx={{ width: '0%', height: '100%', borderRadius: 999, bgcolor: accent }} />
        </Box>
    </DarkPanel>
);

const MiniValueCard = ({ label, value, unit, accent = '#F8FAFC' }) => (
    <Box
        sx={{
            p: 0.9,
            minHeight: 68,
            borderRadius: 1.2,
            bgcolor: '#0A1220',
            border: '1px solid rgba(148,163,184,0.14)',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
        }}
    >
        <Typography sx={{ color: '#9FB3D9', fontSize: '0.58rem', fontWeight: 800, textTransform: 'uppercase', lineHeight: 1.15 }}>
            {label}
        </Typography>
        <Typography sx={{ color: accent, fontSize: '1.08rem', fontWeight: 900, lineHeight: 1.05 }}>
            {value}
            {unit ? <Box component="span" sx={{ color: '#CBD5E1', fontSize: '0.68em', ml: 0.3 }}>{unit}</Box> : null}
        </Typography>
    </Box>
);

const DistributionIcon = ({ name, color }) => {
    if (name === 'Drawworks') {
        return (
            <Box component="svg" viewBox="0 0 64 42" sx={{ width: 46, height: 34, color }}>
                <path d="M8 22h42M15 11v22M22 9v26M29 9v26M36 11v22M50 16l7 6-7 6" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
            </Box>
        );
    }
    if (name.includes('ETD')) {
        return (
            <Box component="svg" viewBox="0 0 56 56" sx={{ width: 43, height: 43, color }}>
                <rect x="18" y="8" width="20" height="34" rx="3" fill="none" stroke="currentColor" strokeWidth="3" />
                <path d="M28 6v44M14 20h28M14 31h28M21 48h14" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
            </Box>
        );
    }
    if (name === 'Mud Pump') {
        return (
            <Box component="svg" viewBox="0 0 64 48" sx={{ width: 48, height: 36, color }}>
                <rect x="12" y="20" width="34" height="18" rx="3" fill="none" stroke="currentColor" strokeWidth="3" />
                <circle cx="20" cy="40" r="4" fill="currentColor" />
                <circle cx="40" cy="40" r="4" fill="currentColor" />
                <path d="M28 20v-9h12v9M46 27h10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
            </Box>
        );
    }
    if (name === 'AVPH') {
        return (
            <Box component="svg" viewBox="0 0 64 48" sx={{ width: 48, height: 36, color }}>
                <path d="M13 38h38M18 38l9-25 12 25M27 13h20M47 13l-4 25" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                <circle cx="27" cy="13" r="3" fill="currentColor" />
            </Box>
        );
    }
    return <Zap size={38} />;
};

const PercentArc = ({ percent, color }) => (
    <Box sx={{ position: 'relative', width: 58, height: 34, mx: 'auto' }}>
        <Box
            sx={{
                position: 'absolute',
                inset: 0,
                borderRadius: '60px 60px 0 0',
                border: '8px solid rgba(148,163,184,0.18)',
                borderBottom: 0,
            }}
        />
        <Box
            sx={{
                position: 'absolute',
                inset: 0,
                borderRadius: '60px 60px 0 0',
                border: `8px solid ${color}`,
                borderBottom: 0,
                clipPath: `polygon(0 0, ${Math.max(0, Math.min(Number.isFinite(percent) ? percent : 0, 100))}% 0, ${Math.max(0, Math.min(Number.isFinite(percent) ? percent : 0, 100))}% 100%, 0 100%)`,
                filter: `drop-shadow(0 0 5px ${color}66)`,
            }}
        />
        <Typography sx={{ position: 'absolute', left: 0, right: 0, top: 16, textAlign: 'center', color: '#F8FAFC', fontSize: '0.78rem', fontWeight: 900 }}>
            {formatValue(percent, 0)}%
        </Typography>
    </Box>
);

const DistributionLoadCard = ({ item }) => (
    <Box
        sx={{
            p: 0.75,
            height: 112,
            borderRadius: 1.25,
            bgcolor: '#0A1220',
            border: `1px solid ${item.color}45`,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'space-between',
            alignItems: 'center',
            textAlign: 'center',
        }}
    >
        <Typography sx={{ color: '#C7D2FE', fontSize: '0.53rem', fontWeight: 800, lineHeight: 1.15, minHeight: 24 }}>
            {item.name}
        </Typography>
        <Box
            sx={{
                width: 34,
                height: 34,
                borderRadius: 1,
                border: `1px solid ${item.color}35`,
                bgcolor: `${item.color}12`,
                display: 'grid',
                placeItems: 'center',
                color: item.color,
            }}
        >
            <Zap size={20} />
        </Box>
        <Typography sx={{ color: '#F8FAFC', fontSize: '0.98rem', fontWeight: 900, lineHeight: 1.05 }}>
            {formatValue(item.power, 0)}
        </Typography>
        <Typography sx={{ color: '#CBD5E1', fontSize: '0.58rem', fontWeight: 700 }}>kW</Typography>
        <Typography sx={{ color: item.color, fontSize: '0.64rem', fontWeight: 800 }}>
            {formatValue(item.pct, 0)}%
        </Typography>
    </Box>
);

export default function EnergyDashboard() {
    const theme = useTheme();
    const navigate = useNavigate();
    const { data: liveData } = useRealtimeData({ pollingInterval: 2000 });
    // Only live DAQ/PLC telemetry is displayed. Uncommissioned metrics remain unavailable.
    const rigData = liveData || {};

    const generatorRows = useMemo(() => (
        [1, 2, 3, 4].map((unit, index) => {
            const gs = rigData[`gs${unit}`] || {};
            const activePower = toNumber(gs.active_power_in_use);
            const fuelLevel = toNumber(gs.fuel_level);
            const fuelRate = toNumber(gs.fuel_rate ?? gs.fuel_consumption);
            const runHours = toNumber(gs.run_hours);
            return {
                id: `GS-${unit}`,
                index,
                color: generatorPalette[index],
                activePower,
                fuelLevel,
                fuelRate,
                runHours,
                online: toNumber(gs.online) > 0 || activePower > 0,
                pf: activePower / Math.max(toNumber(gs.total_apparant_power, activePower), 1),
                data: gs,
            };
        })
    ), [rigData]);

    const powerPack = rigData.power_pack || {};
    const measuredPower = toNumber(powerPack.total_active_power_in_use);
    const totalRigPowerKw = Number.isFinite(measuredPower) ? measuredPower : generatorRows.reduce((sum, item) => sum + item.activePower, 0);
    const apparentPower = toNumber(powerPack.total_apparant_power_in_use);
    const reactivePower = toNumber(powerPack.total_reactive_power_in_use);
    const activeGenerators = toNumber(powerPack.number_of_engine_online);
    const totalFuelUsed = NaN;
    const avgPf = apparentPower > 0 ? totalRigPowerKw / apparentPower : NaN;
    const energyTodayMwh = NaN;
    const kwhPerLiter = NaN;
    const avgUtilization = NaN;
    const lowLoadHours = NaN;
    const co2Today = NaN;

    const distribution = [
        { name: 'Generators', power: totalRigPowerKw, pct: 100, color: '#4ADE80' },
        { name: 'Drawworks', power: toNumber(rigData.drawworks?.motor_a_power) + toNumber(rigData.drawworks?.motor_b_motor_power), pct: 0, color: '#38BDF8' },
        { name: 'ETD (Top Drive)', power: toNumber(rigData.top_drive?.power), pct: 0, color: '#A78BFA' },
        { name: 'Mud Pump', power: toNumber(rigData.mp1?.motor_actual_power) + toNumber(rigData.mp2?.motor_actual_power) + toNumber(rigData.mp3?.motor_actual_power), pct: 0, color: '#F59E0B' },
        { name: 'Other Loads', power: toNumber(rigData.dsu?.dsu1_power) + toNumber(rigData.dsu?.dsu2_power) + toNumber(rigData.power_pack?.other_loads), pct: 0, color: '#94A3B8' },
    ].map((item) => ({
        ...item,
        pct: totalRigPowerKw > 0 ? (item.power / totalRigPowerKw) * 100 : NaN,
    }));

    const trendData = [];
    const energyOverview = [];
    const correlationPlot = [];
    const activityCorrelation = [];
    const efficiencyTrend = [];

    const generatorContributionData = generatorRows.map((item) => ({
        name: item.id,
        value: item.activePower,
        color: item.color,
        actualPower: item.activePower,
    })).filter(item => Number.isFinite(item.value) && item.value > 0);

    return (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, flexWrap: 'wrap' }}>
                <Typography role="status" sx={{ color: '#FBBF24' }}>SOURCE TAG / CONFIGURATION REQUIRED: Historical energy, efficiency, ratings and maintenance metrics are not commissioned.</Typography>
            </Box>
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))', lg: 'repeat(5, minmax(0, 1fr))' }, gap: 1.25 }}>
                <Box sx={{ minWidth: 0 }}>
                    <StatCard icon={Zap} title="Total Rig Power" value={formatValue(totalRigPowerKw / 1000, 2)} unit="MW" sub="Live" accent="#4ADE80" />
                </Box>
                <Box sx={{ minWidth: 0 }}>
                    <StatCard icon={BatteryCharging} title="Active Generators" value={`${formatValue(activeGenerators)} / 4`} unit="" sub="Running" accent="#38BDF8" />
                </Box>
                <Box sx={{ minWidth: 0 }}>
                    <StatCard icon={Activity} title="Energy Today" value={formatValue(energyTodayMwh, 2)} unit="MWh" sub="07:00 to 07:00" accent="#A78BFA" />
                </Box>
                <Box sx={{ minWidth: 0 }}>
                    <StatCard icon={Gauge} title="Average Power Factor" value={formatValue(avgPf, 2)} unit="" sub="Lagging" accent="#22D3EE" />
                </Box>
                <Box sx={{ minWidth: 0 }}>
                    <StatCard icon={Fuel} title="Fuel Used Today" value={formatValue(totalFuelUsed, 0)} unit="L" sub="Total" accent="#F59E0B" />
                </Box>
            </Box>

            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))', lg: 'repeat(4, minmax(0, 1fr))' }, gap: 1.25 }}>
                {generatorRows.map((item) => (
                    <Box key={item.id} sx={{ minWidth: 0 }}>
                        <GeneratorCard
                            title={item.id}
                            data={item.data}
                            color={item.color}
                            onClick={() => navigate(`/genset?tab=${item.id.toLowerCase()}`)}
                        />
                    </Box>
                ))}
            </Box>

            <Grid container spacing={1.25} sx={{ display: { lg: 'grid' }, gridTemplateColumns: { lg: 'repeat(3, minmax(0, 1fr))' } }}>
                <Grid item xs={12} lg={3} xl={3} sx={{ width: { lg: 'auto' }, maxWidth: { lg: 'none' }, flexBasis: { lg: 'auto' } }}>
                    <DarkPanel height={300}>
                        <PanelTitle title="POWER DISTRIBUTION TO RIG LOADS" />
                        <Grid container spacing={0.8} sx={{ display: 'grid', gridTemplateColumns: 'repeat(5, minmax(0, 1fr))' }}>
                            {distribution.map((item) => (
                                <Grid item xs key={item.name} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}>
                                    <DistributionLoadCard item={item} />
                                </Grid>
                            ))}
                        </Grid>
                        <Box sx={{ mt: 0.55, mb: 0.55, height: 18, position: 'relative' }}>
                            <Box sx={{ position: 'absolute', left: '16%', right: '10%', top: 8, height: 2, bgcolor: '#84CC16' }} />
                            {[21, 39, 57, 75].map((left, idx) => (
                                <Box key={left} sx={{ position: 'absolute', left: `${left}%`, top: 4.5, width: 9, height: 9, borderRadius: '50%', bgcolor: idx === 3 ? '#84CC16' : '#0F172A', border: '2px solid #84CC16' }} />
                            ))}
                        </Box>
                        <Grid container spacing={0.8} sx={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
                            <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}><MiniValueCard label="Total Rig Demand" value={formatValue(totalRigPowerKw / 1000, 2)} unit="MW" accent="#F8FAFC" /></Grid>
                            <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}><MiniValueCard label="Total Apparent Power" value={formatValue(apparentPower / 1000, 2)} unit="MVA" accent="#F8FAFC" /></Grid>
                            <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}><MiniValueCard label="Total Reactive Power" value={formatValue(reactivePower / 1000, 2)} unit="MVar" accent="#F8FAFC" /></Grid>
                            <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}><MiniValueCard label="Load Balance" value={formatValue(avgUtilization, 0)} unit="%" accent="#F8FAFC" /></Grid>
                        </Grid>
                    </DarkPanel>
                </Grid>

                <Grid item xs={12} lg={4.5} xl={4.5} sx={{ width: { lg: 'auto' }, maxWidth: { lg: 'none' }, flexBasis: { lg: 'auto' } }}>
                    <DarkPanel height={300}>
                        <PanelTitle title="TOTAL RIG POWER TREND" right="24 HOURS" />
                        <ResponsiveContainer width="100%" height={120}>
                            <AreaChart data={trendData} margin={{ top: 6, right: 8, left: -26, bottom: 0 }}>
                                <defs>
                                    <linearGradient id="energyPowerFill" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="0%" stopColor="#84CC16" stopOpacity={0.55} />
                                        <stop offset="100%" stopColor="#84CC16" stopOpacity={0.05} />
                                    </linearGradient>
                                </defs>
                                <CartesianGrid stroke="rgba(148,163,184,0.12)" />
                                <XAxis dataKey="hour" tick={{ fill: '#9FB3D9', fontSize: 10 }} axisLine={false} tickLine={false} />
                                <YAxis width={34} tick={{ fill: '#9FB3D9', fontSize: 10 }} axisLine={false} tickLine={false} />
                                <Tooltip />
                                <Area type="monotone" dataKey="powerKw" stroke="#84CC16" strokeWidth={2} fill="url(#energyPowerFill)" />
                            </AreaChart>
                        </ResponsiveContainer>
                        <Box sx={{ mt: 0.35, pt: 0.45, borderTop: '1px solid rgba(148,163,184,0.12)' }}>
                            <Typography sx={{ color: '#F8FAFC', fontSize: '0.72rem', fontWeight: 900, mb: 0.2 }}>GENERATOR CONTRIBUTION</Typography>
                            <Box sx={{ display: 'grid', gridTemplateColumns: '116px 1fr', gap: 0.75, alignItems: 'center' }}>
                                <Box sx={{ position: 'relative', width: 116, height: 96 }}>
                                    <ResponsiveContainer width="100%" height="100%">
                                    <PieChart>
                                        <Pie
                                            data={generatorContributionData}
                                            dataKey="value"
                                            outerRadius={45}
                                            innerRadius={26}
                                            startAngle={90}
                                            endAngle={-270}
                                            stroke="#0C1626"
                                            strokeWidth={2}
                                            paddingAngle={2}
                                        >
                                            {generatorContributionData.map((item) => <Cell key={item.name} fill={item.color} />)}
                                        </Pie>
                                        <Tooltip />
                                    </PieChart>
                                    </ResponsiveContainer>
                                    <Box sx={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', pointerEvents: 'none' }}>
                                        <Box sx={{ textAlign: 'center', mt: -0.2 }}>
                                            <Typography sx={{ color: '#F8FAFC', fontSize: '1rem', fontWeight: 900, lineHeight: 1 }}>{formatValue(totalRigPowerKw / 1000, 2)}</Typography>
                                            <Typography sx={{ color: '#CBD5E1', fontSize: '0.6rem', fontWeight: 700, lineHeight: 1.1 }}>MW</Typography>
                                        </Box>
                                    </Box>
                                </Box>
                                <Box sx={{ display: 'grid', gap: 0.42, justifySelf: 'end', minWidth: 150 }}>
                                    {generatorRows.map((item) => (
                                        <Box key={item.id} sx={{ display: 'grid', gridTemplateColumns: '10px 36px 38px 58px', gap: 0.35, alignItems: 'center' }}>
                                            <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: item.color }} />
                                            <Typography sx={{ color: '#CBD5E1', fontSize: '0.61rem', fontWeight: 700 }}>{item.id}</Typography>
                                            <Typography sx={{ color: '#F8FAFC', fontSize: '0.6rem', fontWeight: 800 }}>
                                                {formatValue(totalRigPowerKw > 0 ? (item.activePower / totalRigPowerKw) * 100 : NaN, 1)}%
                                            </Typography>
                                            <Typography sx={{ color: '#94A3B8', fontSize: '0.58rem', fontWeight: 700, textAlign: 'right' }}>
                                                ({formatValue(item.activePower, 0)} kW)
                                            </Typography>
                                        </Box>
                                    ))}
                                </Box>
                            </Box>
                        </Box>
                    </DarkPanel>
                </Grid>

                <Grid item xs={12} lg={4.5} xl={4.5} sx={{ width: { lg: 'auto' }, maxWidth: { lg: 'none' }, flexBasis: { lg: 'auto' } }}>
                    <DarkPanel height={300}>
                        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.55 }}>
                            <Typography sx={{ color: '#F8FAFC', fontSize: '0.95rem', fontWeight: 900, letterSpacing: 0.8 }}>
                                ENERGY OVERVIEW
                            </Typography>
                            <Box
                                sx={{
                                    px: 1.1,
                                    py: 0.45,
                                    borderRadius: 1.1,
                                    border: '1px solid rgba(96,165,250,0.2)',
                                    color: '#E2E8F0',
                                    fontSize: '0.66rem',
                                    fontWeight: 800,
                                    lineHeight: 1,
                                }}
                            >
                                7 DAYS
                            </Box>
                        </Box>
                        <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1.15fr', gap: 1.1, alignItems: 'start', mb: 0.2 }}>
                            <Box>
                                <Typography sx={{ color: '#9FB3D9', fontSize: '0.68rem', fontWeight: 800, textTransform: 'uppercase' }}>Total Energy</Typography>
                                <Typography sx={{ color: '#FFFFFF', fontSize: '1.85rem', fontWeight: 900, mb: 0.1, mt: 0.38, lineHeight: 1 }}>
                                    {formatValue(energyTodayMwh, 2)} <Box component="span" sx={{ color: '#CBD5E1', fontSize: '0.52em' }}>MWh</Box>
                                </Typography>
                            </Box>
                            <Box sx={{ display: 'grid', gap: 0.22, minWidth: 118, pt: 0.05 }}>
                                {[
                                    ['Yesterday', '--'],
                                    ['This Week', '--'],
                                    ['This Month', '--'],
                                ].map(([label, value]) => (
                                    <Box
                                        key={label}
                                        sx={{
                                            display: 'grid',
                                            gridTemplateColumns: '1fr auto',
                                            gap: 0.7,
                                            alignItems: 'center',
                                            py: 0.18,
                                            borderBottom: '1px solid rgba(148,163,184,0.12)',
                                        }}
                                    >
                                        <Typography sx={{ color: '#CBD5E1', fontSize: '0.67rem', fontWeight: 700 }}>{label}</Typography>
                                        <Typography sx={{ color: '#F8FAFC', fontSize: '0.68rem', fontWeight: 800 }}>{value} MWh</Typography>
                                    </Box>
                                ))}
                            </Box>
                        </Box>
                        <Box sx={{ position: 'relative' }}>
                            <Typography sx={{ position: 'absolute', left: 2, top: 21, color: '#CBD5E1', fontSize: '0.62rem', fontWeight: 800, zIndex: 1 }}>
                                MWh
                            </Typography>
                            <ResponsiveContainer width="100%" height={112}>
                                <BarChart data={energyOverview} margin={{ top: 2, right: 4, left: 0, bottom: 0 }}>
                                    <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
                                    <XAxis dataKey="day" tick={{ fill: '#CBD5E1', fontSize: 10 }} axisLine={false} tickLine={false} />
                                    <YAxis
                                        width={42}
                                        tick={{ fill: '#CBD5E1', fontSize: 10 }}
                                        axisLine={false}
                                        tickLine={false}
                                        domain={[0, 30]}
                                        ticks={[0, 10, 20, 30]}
                                    />
                                    <Tooltip />
                                    <Bar dataKey="mwh" radius={[2, 2, 0, 0]} barSize={22}>
                                        {energyOverview.map((entry, index) => (
                                            <Cell key={entry.day} fill={index === energyOverview.length - 1 ? '#D9D43B' : '#65A30D'} />
                                        ))}
                                    </Bar>
                                </BarChart>
                            </ResponsiveContainer>
                        </Box>
                        <Box sx={{ mt: 0.7, pt: 0.65, borderTop: '1px solid rgba(148,163,184,0.16)' }}>
                            <Grid container spacing={0.5} sx={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
                                <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}>
                                    <Box sx={{ p: 0.55, minHeight: 56, borderRadius: 1.05, bgcolor: '#0A1220', border: '1px solid rgba(132,204,22,0.22)', display: 'grid', alignContent: 'space-between' }}>
                                        <Typography sx={{ color: '#9FB3D9', fontSize: '0.48rem', fontWeight: 900, lineHeight: 1.1 }}>kWh/LITER</Typography>
                                        <Typography sx={{ color: '#84CC16', fontSize: '0.92rem', fontWeight: 900, lineHeight: 1 }}>{formatValue(kwhPerLiter, 2)}</Typography>
                                        <Typography sx={{ color: '#94A3B8', fontSize: '0.48rem', lineHeight: 1 }}>Target not configured</Typography>
                                    </Box>
                                </Grid>
                                <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}>
                                    <Box sx={{ p: 0.55, minHeight: 56, borderRadius: 1.05, bgcolor: '#0A1220', border: '1px solid rgba(56,189,248,0.22)', display: 'grid', alignContent: 'space-between' }}>
                                        <Typography sx={{ color: '#9FB3D9', fontSize: '0.48rem', fontWeight: 900, lineHeight: 1.1 }}>GEN UTIL.</Typography>
                                        <Typography sx={{ color: '#38BDF8', fontSize: '0.92rem', fontWeight: 900, lineHeight: 1 }}>{formatValue(avgUtilization, 0)}%</Typography>
                                        <Typography sx={{ color: '#94A3B8', fontSize: '0.48rem', lineHeight: 1 }}>Target not configured</Typography>
                                    </Box>
                                </Grid>
                                <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}>
                                    <Box sx={{ p: 0.55, minHeight: 56, borderRadius: 1.05, bgcolor: '#0A1220', border: '1px solid rgba(245,158,11,0.22)', display: 'grid', alignContent: 'space-between' }}>
                                        <Typography sx={{ color: '#9FB3D9', fontSize: '0.48rem', fontWeight: 900, lineHeight: 1.1 }}>LOW LOAD</Typography>
                                        <Typography sx={{ color: '#F59E0B', fontSize: '0.92rem', fontWeight: 900, lineHeight: 1 }}>{formatValue(lowLoadHours, 2)} h</Typography>
                                        <Typography sx={{ color: '#94A3B8', fontSize: '0.48rem', lineHeight: 1 }}>Target not configured</Typography>
                                    </Box>
                                </Grid>
                                <Grid item xs={3} sx={{ width: 'auto', maxWidth: 'none', flexBasis: 'auto' }}>
                                    <Box sx={{ p: 0.55, minHeight: 56, borderRadius: 1.05, bgcolor: '#0A1220', border: '1px solid rgba(239,68,68,0.22)', display: 'grid', alignContent: 'space-between' }}>
                                        <Typography sx={{ color: '#9FB3D9', fontSize: '0.48rem', fontWeight: 900, lineHeight: 1.1 }}>CO2 EST.</Typography>
                                        <Typography sx={{ color: '#F87171', fontSize: '0.92rem', fontWeight: 900, lineHeight: 1 }}>{formatValue(co2Today, 1)}</Typography>
                                        <Typography sx={{ color: '#94A3B8', fontSize: '0.48rem', lineHeight: 1 }}>tonnes</Typography>
                                    </Box>
                                </Grid>
                            </Grid>
                        </Box>
                    </DarkPanel>
                </Grid>
            </Grid>

            <Grid container spacing={1.25} sx={{ display: { lg: 'grid' }, gridTemplateColumns: { lg: 'repeat(2, minmax(0, 1fr))' } }}>
                <Grid item xs={12} lg={6} xl={6} sx={{ width: { lg: 'auto' }, maxWidth: { lg: 'none' }, flexBasis: { lg: 'auto' } }}>
                    <DarkPanel height={340}>
                        <PanelTitle title="RIG POWER VS ACTIVITY CORRELATION" right="7 DAYS" />
                        <ResponsiveContainer width="100%" height={225}>
                            <ScatterChart margin={{ top: 4, right: 8, left: 0, bottom: 2 }}>
                                <CartesianGrid stroke="rgba(148,163,184,0.12)" />
                                <XAxis
                                    type="number"
                                    dataKey="x"
                                    tick={false}
                                    domain={[0.5, 5.5]}
                                    axisLine={{ stroke: 'rgba(148,163,184,0.2)' }}
                                    tickLine={false}
                                />
                                <YAxis
                                    type="number"
                                    dataKey="y"
                                    domain={[0, 'dataMax + 0.35']}
                                    tick={{ fill: '#9FB3D9', fontSize: 10 }}
                                    axisLine={false}
                                    tickLine={false}
                                    label={{ value: 'Power (MW)', angle: -90, position: 'insideLeft', fill: '#9FB3D9', fontSize: 10, dx: -4 }}
                                />
                                <ZAxis type="number" dataKey="z" range={[280, 520]} />
                                <Tooltip formatter={(value, name) => name === 'y' ? [`${formatValue(value, 2)} MW`, 'Power'] : [value, name]} />
                                <Scatter data={correlationPlot}>
                                    {correlationPlot.map((entry) => (
                                        <Cell key={entry.name} fill={entry.color} />
                                    ))}
                                </Scatter>
                                <Tooltip cursor={{ strokeDasharray: '3 3' }} />
                            </ScatterChart>
                        </ResponsiveContainer>
                        <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(5, minmax(0, 1fr))', gap: 0.45, mt: 0.15, px: 0.4 }}>
                            {activityCorrelation.map((entry) => (
                                <Box key={entry.name} sx={{ minWidth: 0, textAlign: 'center' }}>
                                    <Typography sx={{ color: entry.color, fontSize: '0.56rem', fontWeight: 900, lineHeight: 1.05, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                        {entry.name}
                                    </Typography>
                                    <Typography sx={{ color: entry.color, fontSize: '0.6rem', fontWeight: 900, lineHeight: 1.25, mt: 0.2 }}>
                                        {entry.mwLabel}
                                    </Typography>
                                </Box>
                            ))}
                        </Box>
                    </DarkPanel>
                </Grid>

                <Grid item xs={12} lg={6} xl={6} sx={{ width: { lg: 'auto' }, maxWidth: { lg: 'none' }, flexBasis: { lg: 'auto' } }}>
                    <DarkPanel height={340}>
                        <PanelTitle title="FUEL & ENERGY EFFICIENCY" right="7 DAYS" />
                        <ResponsiveContainer width="100%" height={255}>
                            <ComposedChart data={efficiencyTrend} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
                                <CartesianGrid stroke="rgba(148,163,184,0.12)" />
                                <XAxis dataKey="day" tick={{ fill: '#9FB3D9', fontSize: 10 }} axisLine={false} tickLine={false} />
                                <YAxis
                                    yAxisId="left"
                                    domain={[3.6, 5]}
                                    ticks={[3.6, 4.3, 5]}
                                    tick={{ fill: '#9FB3D9', fontSize: 10 }}
                                    axisLine={false}
                                    tickLine={false}
                                    label={{ value: 'kWh/Liter', angle: -90, position: 'insideLeft', fill: '#9FB3D9', fontSize: 10, dx: -4 }}
                                />
                                <YAxis
                                    yAxisId="right"
                                    orientation="right"
                                    domain={[0, 8000]}
                                    ticks={[0, 2000, 4000, 6000, 8000]}
                                    tickFormatter={(value) => value === 0 ? '0' : `${Math.round(value / 1000)}K`}
                                    tick={{ fill: '#9FB3D9', fontSize: 10 }}
                                    axisLine={false}
                                    tickLine={false}
                                    label={{ value: 'Fuel (L)', angle: 90, position: 'insideRight', fill: '#9FB3D9', fontSize: 10, dx: 4 }}
                                />
                                <Tooltip />
                                <Bar yAxisId="right" dataKey="fuel" fill="#3B82F6" radius={[2, 2, 0, 0]} barSize={22} name="Fuel Used (L)" />
                                <Line yAxisId="left" type="monotone" dataKey="efficiency" stroke="#84CC16" strokeWidth={2.5} dot={{ r: 3.5, fill: '#84CC16', stroke: '#84CC16' }} activeDot={{ r: 4.5 }} name="kWh/Liter" />
                            </ComposedChart>
                        </ResponsiveContainer>
                    </DarkPanel>
                </Grid>

            </Grid>

            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))', lg: 'repeat(5, minmax(0, 1fr))' }, gap: 1.25 }}>
                <FooterSummary label="Fuel In Tank" value={`${formatValue(generatorRows.reduce((sum, item) => sum + item.fuelLevel, 0), 0)} L`} accent={trendPalette[0]} />
                <FooterSummary label="Total Run Hours (Fleet)" value={`${formatValue(generatorRows.reduce((sum, item) => sum + item.runHours, 0), 0)} h`} accent={trendPalette[1]} />
                <FooterSummary label="Peak Demand (Today)" value={`${formatValue(Math.max(...trendData.map((item) => item.powerKw)) / 1000, 2)} MW`} accent={trendPalette[2]} />
                <FooterSummary label="Next Maintenance" value="CONFIGURATION REQUIRED" accent={trendPalette[3]} />
                <FooterSummary label="kWh Per Liter" value={formatValue(kwhPerLiter, 2)} accent={trendPalette[4]} />
            </Box>
        </Box>
    );
}
