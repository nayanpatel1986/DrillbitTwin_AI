import copy
import time
import threading
from fastapi import FastAPI, Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from db_models import User, ModbusDevice, ModbusRegister
from database import get_db, engine, Base, SessionLocal, ensure_timescale_schema, ensure_well_gto_schema
from sqlalchemy.orm import Session
import uvicorn
from typing import Dict, List
import os
import re
from dotenv import load_dotenv

# Analytics engine and WebSocket imports
from services.analytics import engine as analytics_engine
from services.websocket_server import ws_manager, websocket_endpoint

# Router imports
from auth.router import router as auth_router, get_current_user
from services.wells import router as wells_router
from services.export import router as export_router
from services.modbus_config import router as modbus_config_router, get_daq10_dashboard_mappings
from services.modbus_router import router as modbus_control_router
from services.edge_sync import router as edge_sync_router, initialize_edge_agents
from services.etp_agent import etp_agent
from services.central_message_agent import central_message_agent
from services.messages import router as messages_router, ingest_router as messages_ingest_router
from services.preferences import router as preferences_router
from services.mud_pump import router as mud_pump_router
from services.sync_agent import sync_agent

load_dotenv()
ENV = os.getenv("ENV", "development").lower()
is_prod = ENV == "production"
LIVE_MODE = os.getenv("LIVE_MODE", "false").lower() == "true"

app = FastAPI(
    title="DrillBit Digital Twin API", 
    version="1.0.0",
    docs_url=None if is_prod else "/docs",
    redoc_url=None if is_prod else "/redoc",
    openapi_url=None if is_prod else "/openapi.json"
)

# CORS Configuration
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:8081,http://127.0.0.1:8081,http://localhost:3001,http://127.0.0.1:3001").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Create tables if not exist
Base.metadata.create_all(bind=engine)
ensure_well_gto_schema()
ensure_timescale_schema()

# Include Routers
app.include_router(auth_router)
app.include_router(wells_router)
app.include_router(export_router)
app.include_router(modbus_config_router)
app.include_router(modbus_control_router)
app.include_router(edge_sync_router)
app.include_router(messages_router)
app.include_router(messages_ingest_router)
app.include_router(preferences_router)
app.include_router(mud_pump_router)

# Rig Analytics (read-only historian analytics + isolated demo mode). Never allowed to stop the core app.
try:
    from services.drilling_analytics_api import router as drilling_analytics_router
    app.include_router(drilling_analytics_router)
except Exception as exc:  # pragma: no cover
    print(f"Rig analytics API not loaded: {exc}")

@app.on_event("startup")
async def startup_event():
    # Connect WebSocket manager to analytics engine
    analytics_engine.ws_manager = ws_manager
    db = SessionLocal()
    try:
        initialize_edge_agents(db)
    finally:
        db.close()
    sync_agent.start()
    etp_agent.start()
    central_message_agent.start()
    analytics_engine.start()
    print("Backend started. Waiting for Modbus connections.")

@app.on_event("shutdown")
async def shutdown_event():
    await central_message_agent.stop()
    etp_agent.stop()
    sync_agent.stop()
    if analytics_engine.running:
        analytics_engine.stop()

@app.get("/")
def read_root():
    return {"status": "online", "service": "DrillBit Digital Twin Backend"}

from services.telemetry_contract import convert_units_to_metric, apply_dashboard_mapping, FIELD_REGISTRY

# ── Rig Data Router ──
from fastapi import APIRouter
rig_router = APIRouter(prefix="/rig", tags=["Rig Telemetry"])

SAFE_METRIC_RE = re.compile(r'^[A-Za-z0-9_ ./%()#+:\-]+$')

# EDR persists the field labels selected in its strip configuration, while the
# DAQ-10 collector stores schema-safe fields and Analytics uses dashboard roles.
# Keep these aliases at the API boundary so live and historical EDR data use the
# same channel names after a Modbus configuration save.
EDR_DAQ_ALIASES = {
    # Legacy EDR layouts remain valid after DAQ-10 field names are refreshed.
    "drilling.wob": "WeightOnBit",
    "drilling.rop": "ROP",
    "drilling.rpm": "RPM",
    "drilling.torque": "Torque",
    "drilling.tong_torque": "Pipe Torque",
    "drawworks.hook_load": "HookLoad",
    "drawworks.block_position": "BlockPosition",
    "htd.rpm": "RPM",
    "htd.torque": "Torque",
    "mudpump.pressure": "StandpipePressure",
    "mudpump.spm": "TotalSPM",
    "mudpump.total_spm": "TotalSPM",
    "mudpump.pump_1_spm": "SPM1",
    "mudpump.pump_2_spm": "SPM2",
    "mudpump.flow_in": "FlowRate",
    "mudpump.flow_out_percentage": "FlowOutPercent",
    "drilling.hole_depth": "Depth",
    "drilling.bit_depth": "BitDepth",
    "WOB": "WeightOnBit",
    "WOH": "HookLoad",
    "PUMP1": "SPM1",
    "MP1_SPM": "SPM1",
    "PUMP2": "SPM2",
    "MP2_SPM": "SPM2",
    "STROKES1": "PumpStrokes1",
    "STROKES2": "PumpStrokes2",
    "STP_PRS": "StandpipePressure",
    "TOT_STRK": "TotalStrokes",
    "TOT_SPM": "TotalSPM",
    "RPM": "RPM",
    "TORQUE": "Torque",
    "TONG_TRQ": "Pipe Torque",
    "ROP": "ROP",
    "Depth": "Depth",
    "BitDepth": "BitDepth",
    "BH": "BlockPosition",
    "FLOW_IN": "FlowRate",
    "FLOW_RT": "FlowRate",
    "FLOW_OUT": "FlowOutPercent",
    "TANK_1": "PitVolume1",
    "TANK_2": "PitVolume2",
    "TANK_3": "PitVolume3",
    "TRIP_TNK": "TripTank1",
    "TOTAL_VOL": "TotalVolume",
    "GAIN_LSS": "GainLoss",
    "RAP": "rap",
    "AIR_PRESSURE": "rap",
    "activity": "RigActivity",
    "SLIPS_STAT": "SLIPS_STAT",
}

def parse_metric_filter(metrics: str = "") -> List[str]:
    """Parse a comma-separated metric list from EDR without allowing Flux injection."""
    if not metrics:
        return []
    selected = []
    seen = set()
    for raw in metrics.split(","):
        metric = raw.strip()
        if not metric or metric in seen or not SAFE_METRIC_RE.match(metric):
            continue
        seen.add(metric)
        selected.append(metric)
    return selected

def expand_history_fields(selected: List[str], daq10_mappings: Dict[str, str]) -> List[str]:
    if not selected:
        return []
    expanded = set(selected)
    # EDR's imported catalog uses these aliases; DAQ-10 history usually stores raw names.
    alias_fields = {
        "drilling.hole_depth": ["Depth"],
        "drilling.bit_depth": ["BitDepth"],
        "acs.block_position": ["BH", "BlockPosition"],
        "drawworks.block_position": ["BH", "BlockPosition"],
    }
    for metric in selected:
        expanded.update(alias_fields.get(metric, []))
        dashboard_key = EDR_DAQ_ALIASES.get(metric)
        if dashboard_key:
            expanded.add(dashboard_key)
    for source_field, dashboard_key in daq10_mappings.items():
        if dashboard_key in expanded:
            expanded.add(source_field)
    return list(expanded)

def apply_edr_aliases(row: Dict):
    """Expose configured DAQ values under the EDR strip labels as well."""
    for edr_key, dashboard_key in EDR_DAQ_ALIASES.items():
        if row.get(edr_key) is None and row.get(dashboard_key) is not None:
            row[edr_key] = row[dashboard_key]
    return row

def trim_history_rows(rows, selected: List[str], queried_fields: List[str]):
    if not selected and not queried_fields:
        return rows
    keep = set(selected) | set(queried_fields) | {"time", "timestamp", "_time", "_quality", "_normalized_contract", "_sample_interval_ms"}
    trimmed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        trimmed.append({key: value for key, value in row.items() if key in keep})
    return trimmed

# Read-only endpoints below are plain "def" so FastAPI runs their database queries in worker threads. As "async def"
# they blocked the server's event loop, so every other request (other pages, other tabs) waited behind them.
_LATEST_CACHE = {"at": 0.0, "data": None}
_LATEST_LOCK = threading.Lock()
LATEST_TTL_S = 0.8          # all pages/tabs polling within the same second share one database read


@rig_router.get("/latest")
def get_latest_data(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    with _LATEST_LOCK:
        if _LATEST_CACHE["data"] is not None and time.time() - _LATEST_CACHE["at"] < LATEST_TTL_S:
            return copy.deepcopy(_LATEST_CACHE["data"])
        data = _latest_uncached(db)
        _LATEST_CACHE.update(at=time.time(), data=data)
        return copy.deepcopy(data)


def _latest_uncached(db):
    from services.timescale import TimescaleWrapper
    influx = TimescaleWrapper()

    sensor_data = influx.query_sensors_latest("modbus") or {}
    merged_data = {**sensor_data}

    daq10_mappings, daq10_units = get_daq10_dashboard_mappings(db)
    for src_field, dashboard_key in daq10_mappings.items():
        if merged_data.get(src_field) is not None:
            merged_data[dashboard_key] = merged_data[src_field]
            
    merged_data.update(daq10_units)
    apply_dashboard_mapping(merged_data, daq10_mappings)
    return convert_units_to_metric(merged_data)

@rig_router.get("/field-registry")
def get_field_registry(_: User = Depends(get_current_user)):
    return {"version": "daq10-v1", "fields": FIELD_REGISTRY}

@rig_router.get("/history")
def get_history(
    range: str = "-5m",
    metrics: str = Query("", max_length=4000),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user)
):
    from services.timescale import TimescaleWrapper
    influx = TimescaleWrapper()
    selected_metrics = parse_metric_filter(metrics)
    daq10_mappings, _ = get_daq10_dashboard_mappings(db)
    query_fields = expand_history_fields(selected_metrics, daq10_mappings)
    modbus_rows = influx.query_range(range, "modbus", fields=query_fields or None)
    all_rows = modbus_rows
    
    if modbus_rows:
        merged = {}
        for row in all_rows:
            t = row.get("time", "")
            if t not in merged:
                merged[t] = row
            else:
                merged[t].update(row)
        all_rows = sorted(merged.values(), key=lambda r: r.get("time", ""))
        
        # Apply DAQ-10 mappings to each history row
        for row in all_rows:
            for src_field, dashboard_key in daq10_mappings.items():
                if row.get(src_field) is not None:
                    row[dashboard_key] = row[src_field]
            apply_edr_aliases(row)
    
    return trim_history_rows(convert_units_to_metric(all_rows), selected_metrics, query_fields)

@rig_router.get("/history-range")
def get_history_range(
    start: str = "",
    stop: str = "",
    metrics: str = Query("", max_length=4000),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user)
):
    from services.timescale import TimescaleWrapper
    influx = TimescaleWrapper()
    if not start or not stop:
        return []
    
    selected_metrics = parse_metric_filter(metrics)
    daq10_mappings, _ = get_daq10_dashboard_mappings(db)
    query_fields = expand_history_fields(selected_metrics, daq10_mappings)
    modbus_rows = influx.query_custom_range(start, stop, "modbus", fields=query_fields or None)
    all_rows = modbus_rows
    
    if modbus_rows:
        merged = {}
        for row in all_rows:
            t = row.get("time", "")
            if t not in merged:
                merged[t] = row
            else:
                merged[t].update(row)
        all_rows = sorted(merged.values(), key=lambda r: r.get("time", ""))
        
        # Apply DAQ-10 mappings to each history row
        for row in all_rows:
            for src_field, dashboard_key in daq10_mappings.items():
                if row.get(src_field) is not None:
                    row[dashboard_key] = row[src_field]
            apply_edr_aliases(row)
    
    return trim_history_rows(convert_units_to_metric(all_rows), selected_metrics, query_fields)

@rig_router.get("/sensors")
def get_sensors(_: User = Depends(get_current_user)):
    from services.timescale import TimescaleWrapper
    influx = TimescaleWrapper()
    return influx.query_sensors_latest("modbus")

app.include_router(rig_router)

@app.get("/health")
def health_check():
    return {
        "status": "ok", 
        "live_mode": LIVE_MODE
    }

@app.websocket("/ws/realtime")
async def realtime_websocket(websocket: WebSocket):
    await websocket_endpoint(websocket)

@app.get("/ws/stats")
async def websocket_stats():
    return ws_manager.get_stats()

if __name__ == "__main__":
    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", 8000))
    reload = os.getenv("API_RELOAD", "true").lower() == "true" and not is_prod
    uvicorn.run("main:app", host=host, port=port, reload=reload)
