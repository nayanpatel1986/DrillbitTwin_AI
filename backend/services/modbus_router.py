"""Commands to the PLC. Switched off by default; see services/plc_write_policy.py for the rules every write must pass."""
import os
import struct
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.router import get_current_user, require_operator_or_admin
from database import get_db
from db_models import ModbusDevice, User
from services import plc_write_policy as policy
from services.modbus_control import modbus_writer
from services.plc_write_policy import deny_write_to_read_only_device  # noqa: F401  (imported by check_cat_powerpacks.py)

router = APIRouter(prefix="/modbus", tags=["Modbus Write Control"])


class WriteCoilRequest(BaseModel):
    device_id: int
    address: int = Field(ge=0, le=65535)
    value: bool


class WriteRegisterRequest(BaseModel):
    device_id: int
    address: int = Field(ge=0, le=65535)
    value: int = Field(ge=0, le=65535)


class WriteBulkRegistersRequest(BaseModel):
    device_id: int
    address: int = Field(ge=0, le=65535)
    values: List[int] = Field(min_length=1, max_length=123)      # Modbus function 16 carries at most 123 registers


class WriteFloatRequest(BaseModel):
    device_id: int
    address: int = Field(ge=0, le=65535)
    value: float


class HooterStatusRequest(BaseModel):
    active: bool


def _authorised_device(db, user, device_id, pin):
    policy.require_writes_enabled()
    policy.check_pin(user.username, pin)
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Modbus Device not found")
    policy.deny_write_to_read_only_device(device)
    if not device.ip_address:
        raise HTTPException(status_code=400, detail="Device has no IP address configured")
    return device


def _finish(db, audit, result):
    policy.close_audit(db, audit, result)
    if not result["success"]:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/write-status")
def get_write_status(_: User = Depends(get_current_user)):
    """Lets the screens say that sending values is switched off, instead of offering a button that fails."""
    return {**policy.write_status(), "hooter": _hooter_target() is not None}


@router.post("/write-coil")
async def write_coil(payload: WriteCoilRequest, db: Session = Depends(get_db),
                     user: User = Depends(require_operator_or_admin),
                     x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN")):
    """Write a boolean (On/Off) value to a Modbus Coil (0x)."""
    device = _authorised_device(db, user, payload.device_id, x_safety_pin)
    register = policy.check_register_value(db, device.id, payload.address, 0, coil=True)
    audit = policy.open_audit(db, user, device, "write-coil", payload.address, payload.value, register.field_name)
    return _finish(db, audit, await modbus_writer.write_coil(
        device.ip_address, device.port, device.slave_id, payload.address, payload.value))


@router.post("/write-register")
async def write_register(payload: WriteRegisterRequest, db: Session = Depends(get_db),
                         user: User = Depends(require_operator_or_admin),
                         x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN")):
    """Write a single 16-bit integer to a Modbus Register (4x)."""
    device = _authorised_device(db, user, payload.device_id, x_safety_pin)
    register = policy.check_register_value(db, device.id, payload.address, payload.value)
    audit = policy.open_audit(db, user, device, "write-register", payload.address, payload.value, register.field_name)
    return _finish(db, audit, await modbus_writer.write_register(
        device.ip_address, device.port, device.slave_id, payload.address, payload.value))


@router.post("/write-registers-bulk")
async def write_registers_bulk(payload: WriteBulkRegistersRequest, db: Session = Depends(get_db),
                               user: User = Depends(require_operator_or_admin),
                               x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN")):
    """Write multiple 16-bit integers to Modbus Holding Registers (4x). Every register is checked on its own."""
    device = _authorised_device(db, user, payload.device_id, x_safety_pin)
    for index, value in enumerate(payload.values):
        policy.check_register_value(db, device.id, payload.address + index, value)
    audit = policy.open_audit(db, user, device, "write-registers-bulk", payload.address, payload.values)
    return _finish(db, audit, await modbus_writer.write_registers(
        device.ip_address, device.port, device.slave_id, payload.address, payload.values))


@router.post("/write-float")
async def write_float(payload: WriteFloatRequest, db: Session = Depends(get_db),
                      user: User = Depends(require_operator_or_admin),
                      x_safety_pin: Optional[str] = Header(None, alias="X-Safety-PIN")):
    """Write a 32-bit floating point value (REAL) to Modbus Holding Registers (4x)."""
    device = _authorised_device(db, user, payload.device_id, x_safety_pin)
    register = policy.check_register_value(db, device.id, payload.address, payload.value)
    try:
        struct.pack(">f", payload.value)
    except OverflowError:
        raise HTTPException(status_code=400, detail="The value does not fit a 32-bit register. Nothing was sent.")
    audit = policy.open_audit(db, user, device, "write-float", payload.address, payload.value, register.field_name)
    return _finish(db, audit, await modbus_writer.write_float(
        device.ip_address, device.port, device.slave_id, payload.address, payload.value))


def _hooter_target():
    """Where the rig hooter is. Nothing is assumed: without an address in config.env the hooter is not connected."""
    host = os.getenv("TWINSTOP_HOOTER_HOST", "").strip()
    if not host or not policy.write_status()["enabled"]:
        return None
    try:
        return {"ip": host, "port": int(os.getenv("TWINSTOP_HOOTER_PORT", "502")),
                "slave_id": int(os.getenv("TWINSTOP_HOOTER_SLAVE", "1")),
                "address": int(os.getenv("TWINSTOP_HOOTER_REGISTER", "41")),
                "bit_index": int(os.getenv("TWINSTOP_HOOTER_BIT", "0"))}
    except ValueError:
        return None


@router.post("/twinstop/hooter-sync")
async def hooter_sync(payload: HooterStatusRequest, db: Session = Depends(get_db),
                      user: User = Depends(require_operator_or_admin)):
    """Follow the on-screen alarm with the rig hooter.

    An alarm cannot wait for someone to type a PIN, so this one command needs none. It can only change the single bit
    named in config.env, and only when writes are switched on AND an address has been entered there.
    """
    policy.require_writes_enabled()
    target = _hooter_target()
    if target is None:
        raise HTTPException(status_code=409, detail="The rig hooter is not configured on this computer.")
    audit = policy.open_audit(db, user, None, "hooter", target["address"], payload.active, "TWINSTOP hooter")
    result = await modbus_writer.write_register_bit(**target, value=payload.active)
    policy.close_audit(db, audit, result)
    if not result["success"]:
        # The alarm on screen still works when the PLC is offline, so this is reported, not raised.
        return {"status": "error", "message": result["error"]}
    return {"status": "ok", "physical_state": payload.active}
