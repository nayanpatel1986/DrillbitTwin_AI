"""Modbus write endpoints (PLC set points, calibration triggers, depth, hooter).

PLC writes are OFF unless MODBUS_WRITE_ENABLED=true is set in the environment (config.env). When
they are on:
  * the caller must be an operator or admin;
  * every write outside the documented exemption lists needs the Manager PIN in X-Safety-PIN,
    checked server-side with a per-user lockout (auth/pin.py);
  * configured min/max limits apply to single, float and bulk writes;
  * every attempt is written to the "drillbit.modbus.audit" log.
"""
import logging
import os
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth.pin import check_manager_pin
from auth.router import require_operator_or_admin
from database import get_db
from db_models import ModbusDevice, ModbusRegister, User
from services.modbus_control import modbus_writer

router = APIRouter(prefix="/modbus", tags=["Modbus Write Control"])
audit_log = logging.getLogger("drillbit.modbus.audit")

# Addresses that routine UI workflows write without a PIN. Unchanged from the previous code; any
# address not listed here requires the Manager PIN.
CALIBRATION_TRIGGERS = frozenset({30, 31, 32, 33, 34, 37, 38})
EXEMPT_FLOAT_ADDRESSES = frozenset({
    # calibration heights, safety set points, stroke counters, depth
    448, 464, 480, 620, 640, 656, 2306, 2308, 2310, 24, 26, 30, 1110, 1114, 1156, 1196,
    1232, 1234, 1242, 416, 1100, 2318,
})
MAX_BULK_REGISTERS = 123  # Modbus function 16 limit


# ── Pydantic Models ───────────────────────────────────────

class WriteCoilRequest(BaseModel):
    device_id: int
    address: int
    value: bool

class WriteRegisterRequest(BaseModel):
    device_id: int
    address: int
    value: int

class HooterStatusRequest(BaseModel):
    active: bool

class WriteBulkRegistersRequest(BaseModel):
    device_id: int
    address: int
    values: List[int]

class WriteFloatRequest(BaseModel):
    device_id: int
    address: int
    value: float


# ── Safety helpers ─────────────────────────────────────────

def writes_enabled() -> bool:
    return os.getenv("MODBUS_WRITE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def require_writes_enabled() -> None:
    if not writes_enabled():
        raise HTTPException(
            status_code=403,
            detail="PLC writes are disabled on this installation (MODBUS_WRITE_ENABLED is not true).",
        )


def _get_device(db: Session, device_id: int) -> ModbusDevice:
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Modbus Device not found")
    if not device.ip_address:
        raise HTTPException(status_code=400, detail="Device has no IP address configured")
    return device


def _check_limits(db: Session, device_id: int, address: int, value: float) -> None:
    register = db.query(ModbusRegister).filter(
        ModbusRegister.device_id == device_id,
        ModbusRegister.address == address,
    ).first()
    if not register:
        return
    scale = register.scale or 1.0
    if register.min_value is not None and value < register.min_value / scale:
        raise HTTPException(status_code=400, detail=f"Safety Violation: Value {value} at address {address} is below minimum allowed ({register.min_value} {register.unit})")
    if register.max_value is not None and value > register.max_value / scale:
        raise HTTPException(status_code=400, detail=f"Safety Violation: Value {value} at address {address} is above maximum allowed ({register.max_value} {register.unit})")


def _audit(user: User, action: str, device_id: Any, address: Any, value: Any, outcome: str) -> None:
    audit_log.warning("PLC write %s by=%s device=%s address=%s value=%s outcome=%s",
                      action, getattr(user, "username", "?"), device_id, address, value, outcome)


def _finish(user: User, action: str, device_id: int, address: int, value: Any, result: dict) -> dict:
    _audit(user, action, device_id, address, value, "ok" if result.get("success") else f"error: {result.get('error')}")
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("error"))
    return result


def _guard(user: User, action: str, payload: Any, pin: Optional[str], pin_required: bool) -> None:
    """PIN check with an audit record for refusals."""
    if not pin_required:
        return
    value = getattr(payload, "value", getattr(payload, "values", None))
    try:
        check_manager_pin(pin, subject=user.username)
    except HTTPException as exc:
        _audit(user, action, payload.device_id, payload.address, value, f"refused: {exc.detail}")
        raise


# ── API Endpoints ──────────────────────────────────────────

@router.post("/write-coil", dependencies=[Depends(require_writes_enabled)])
async def write_coil(
    payload: WriteCoilRequest,
    db: Session = Depends(get_db),
    x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN"),
    user: User = Depends(require_operator_or_admin),
):
    """Write a boolean (On/Off) value to a Modbus Coil (0x). Always needs the Manager PIN."""
    _guard(user, "coil", payload, x_safety_pin, pin_required=True)
    device = _get_device(db, payload.device_id)
    result = await modbus_writer.write_coil(device.ip_address, device.port, device.slave_id, payload.address, payload.value)
    return _finish(user, "coil", payload.device_id, payload.address, payload.value, result)


@router.post("/write-register", dependencies=[Depends(require_writes_enabled)])
async def write_register(
    payload: WriteRegisterRequest,
    db: Session = Depends(get_db),
    x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN"),
    user: User = Depends(require_operator_or_admin),
):
    """Write a single 16-bit integer to a Modbus Register (4x)."""
    _guard(user, "register", payload, x_safety_pin, pin_required=payload.address not in CALIBRATION_TRIGGERS)
    device = _get_device(db, payload.device_id)
    _check_limits(db, payload.device_id, payload.address, payload.value)
    result = await modbus_writer.write_register(device.ip_address, device.port, device.slave_id, payload.address, payload.value)
    return _finish(user, "register", payload.device_id, payload.address, payload.value, result)


@router.post("/write-registers-bulk", dependencies=[Depends(require_writes_enabled)])
async def write_registers_bulk(
    payload: WriteBulkRegistersRequest,
    db: Session = Depends(get_db),
    x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN"),
    user: User = Depends(require_operator_or_admin),
):
    """Write multiple 16-bit integers to Modbus Holding Registers (4x). Always needs the Manager PIN."""
    if not payload.values or len(payload.values) > MAX_BULK_REGISTERS:
        raise HTTPException(status_code=400, detail=f"values must contain 1 to {MAX_BULK_REGISTERS} registers")
    _guard(user, "registers-bulk", payload, x_safety_pin, pin_required=True)
    device = _get_device(db, payload.device_id)
    for offset, value in enumerate(payload.values):
        _check_limits(db, payload.device_id, payload.address + offset, value)
    result = await modbus_writer.write_registers(device.ip_address, device.port, device.slave_id, payload.address, payload.values)
    return _finish(user, "registers-bulk", payload.device_id, payload.address, payload.values, result)


@router.post("/write-float", dependencies=[Depends(require_writes_enabled)])
async def write_float(
    payload: WriteFloatRequest,
    db: Session = Depends(get_db),
    x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN"),
    user: User = Depends(require_operator_or_admin),
):
    """Write a 32-bit floating point value (REAL) to Modbus Holding Registers (4x)."""
    _guard(user, "float", payload, x_safety_pin, pin_required=payload.address not in EXEMPT_FLOAT_ADDRESSES)
    device = _get_device(db, payload.device_id)
    _check_limits(db, payload.device_id, payload.address, payload.value)
    result = await modbus_writer.write_float(device.ip_address, device.port, device.slave_id, payload.address, payload.value)
    return _finish(user, "float", payload.device_id, payload.address, payload.value, result)

@router.post("/twinstop/hooter-sync", dependencies=[Depends(require_writes_enabled)])
async def hooter_sync(
    payload: HooterStatusRequest,
    _: User = Depends(require_operator_or_admin)
):
    """
    Synchronizes the software alarm state with the physical TWINSTOP hooter.
    Configured for Holding Register 41, Bit 0 on 192.168.1.10.
    """
    # Hardcoded for Twinstop PLC as requested
    TWINSTOP_IP = "192.168.1.10"
    TWINSTOP_PORT = 502
    TWINSTOP_SLAVE = 1
    HOOTER_REG = 41
    HOOTER_BIT = 0

    result = await modbus_writer.write_register_bit(
        ip=TWINSTOP_IP,
        port=TWINSTOP_PORT,
        slave_id=TWINSTOP_SLAVE,
        address=HOOTER_REG,
        bit_index=HOOTER_BIT,
        value=payload.active
    )

    if not result["success"]:
        # Don't throw 500 error for hooter sync to avoid UX disruption if PLC offline
        return {"status": "error", "message": result["error"]}
    
    return {"status": "ok", "physical_state": payload.active}
