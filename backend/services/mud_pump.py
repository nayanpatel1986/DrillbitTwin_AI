"""Pump-isolated analytics facade over TimescaleDB and preference services."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth.router import get_current_user, role_of
from database import get_db
from db_models import SystemPreference, User
from services.timescale import TimescaleWrapper
import json

router = APIRouter(prefix="/mud-pumps", tags=["mud-pumps"])

PUMP_CONFIG = {
    "MP1": {"device_name": "Mud Pump 1", "display_name": "Mud Pump-1"},
    "MP2": {"device_name": "Mud Pump 2", "display_name": "Mud Pump-2"},
}

# Canonical dashboard fields are mapped once here. Both pumps use the same
# field schema, but each query is constrained to its own Influx device_name.
PUMP_FIELD_ALIASES = {
    "run_status": ["RunStatus", "Status", "PumpStatus"],
    "standpipe_pressure": ["StandpipePressure", "DischargePressure"],
    "suction_pressure": ["SuctionPressure"],
    "discharge_pressure": ["DischargePressure"],
    "spm": ["SPM"],
    "flow_rate": ["FlowRate", "Flow"],
    "stroke_count": ["StrokeCount", "Strokes", "TotalStrokes"],
    "motor_current": ["MotorCurrent"],
    "motor_voltage": ["MotorVoltage"],
    "motor_power": ["MotorPower", "Power"],
    "motor_rpm": ["MotorRPM"],
    "power_factor": ["PowerFactor"],
    "winding_temp_r": ["WindingTempR"], "winding_temp_y": ["WindingTempY"], "winding_temp_b": ["WindingTempB"],
    "bearing_temp_de": ["BearingTempDE"], "bearing_temp_nde": ["BearingTempNDE"],
    "motor_vibration_de": ["MotorVibrationDE", "Vibration"], "motor_vibration_nde": ["MotorVibrationNDE"],
    "lube_oil_pressure": ["LubeOilPressure"], "lube_oil_temp": ["LubeOilTemperature"], "lube_pump_status": ["LubePumpStatus"],
    "filter_dp": ["FilterDP"], "gearbox_temp": ["GearboxTemperature"], "gearbox_vibration": ["GearboxVibration", "Vibration"],
    "fluid_end_temp": ["FluidEndTemperature"], "liner_size": ["LinerSize"], "valve_status": ["ValveStatus"], "run_hours": ["RunHours"],
}

def normalize_fields(source: Dict[str, Any]) -> Dict[str, Any]:
    normalized = {}
    for canonical, aliases in PUMP_FIELD_ALIASES.items():
        normalized[canonical] = next((source[name] for name in aliases if source.get(name) is not None), None)
    return normalized

class PumpConfiguration(BaseModel):
    maintenance: Dict[str, Any] = {}
    life: Dict[str, Any] = {}
    limits: Dict[str, Any] = {}
    inventory: Dict[str, Any] = {}
    displacement: Dict[str, Any] = {}

def pump_definition(pump_id: str):
    definition = PUMP_CONFIG.get(pump_id.upper())
    if not definition:
        raise HTTPException(status_code=404, detail="Unknown mud pump")
    return pump_id.upper(), definition

def get_saved_config(db: Session, pump_id: str):
    item = db.query(SystemPreference).filter(SystemPreference.key == f"mud_pump_config_{pump_id}").first()
    if not item:
        return PumpConfiguration().dict()
    try:
        return json.loads(item.value)
    except (TypeError, json.JSONDecodeError):
        return PumpConfiguration().dict()

class MudPumpAnalyticsService:
    """Reads tagged Influx data only; it never starts or duplicates PLC acquisition."""
    def __init__(self, db: Session):
        self.db = db
        self.influx = TimescaleWrapper()

    def getLivePumpData(self, pump_id: str):
        pump_id, definition = pump_definition(pump_id)
        source = self.influx.query_device_latest(definition["device_name"], "modbus")
        return {
            "pump_id": pump_id,
            "display_name": definition["display_name"],
            "data": {**source, "fields": normalize_fields(source)},
            "configuration": get_saved_config(self.db, pump_id),
        }

    def getPumpHistory(self, pump_id: str, time_range: str):
        pump_id, definition = pump_definition(pump_id)
        return [{**row, **normalize_fields(row)} for row in self.influx.query_device_range(definition["device_name"], time_range, "modbus")]

    def getStrokeAnalytics(self, pump_id: str):
        return {"pump_id": pump_id.upper(), "status": "configuration_required"}

    def getWearAnalytics(self, pump_id: str):
        return {"pump_id": pump_id.upper(), "status": "configuration_required"}

    def getMaintenanceStatus(self, pump_id: str):
        return get_saved_config(self.db, pump_definition(pump_id)[0]).get("maintenance", {})

    def getPerformanceSummary(self, pump_id: str):
        return {"pump_id": pump_id.upper(), "status": "configuration_required"}

    def getPumpAlarms(self, pump_id: str):
        return []

@router.get("/{pump_id}/live")
def get_live_pump_data(pump_id: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return MudPumpAnalyticsService(db).getLivePumpData(pump_id)

@router.get("/{pump_id}/history")
def get_pump_history(pump_id: str, range: str = Query("-1h"), db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return MudPumpAnalyticsService(db).getPumpHistory(pump_id, range)

@router.get("/{pump_id}/configuration")
def get_pump_configuration(pump_id: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    pump_id, _ = pump_definition(pump_id)
    return get_saved_config(db, pump_id)

@router.put("/{pump_id}/configuration")
def save_pump_configuration(pump_id: str, payload: PumpConfiguration, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if role_of(current_user) not in ("admin", "operator"):
        raise HTTPException(status_code=403, detail="Operator or admin access required")
    pump_id, _ = pump_definition(pump_id)
    key, value = f"mud_pump_config_{pump_id}", json.dumps(payload.dict())
    item = db.query(SystemPreference).filter(SystemPreference.key == key).first()
    if item:
        item.value = value
    else:
        db.add(SystemPreference(key=key, value=value))
    db.commit()
    return payload.dict()
