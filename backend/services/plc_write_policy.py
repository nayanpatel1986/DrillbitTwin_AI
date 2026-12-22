"""One gate for every command DrillBit Twin can send to rig equipment.

The product is a monitor: it reads the PLC and does not command it. Sending a value is therefore switched OFF unless the
rig deliberately turns it on (PLC_WRITES_ENABLED=1 in config.env), and when it is on every single write must pass all of:

  * a signed-in operator or administrator,
  * the manager PIN (MANAGER_PIN), compared in constant time, with a lock-out after repeated wrong attempts,
  * a device that is not monitored-only plant (generator controllers, gas skid),
  * a register that is in the saved register map AND has approved minimum and maximum values,
  * an audit row written BEFORE anything is sent. If the audit cannot be stored, nothing is sent.

There are no exempt addresses. Anything not known to be allowed is refused.
"""
import hmac
import math
import os
import threading
import time

from fastapi import HTTPException

from db_models import ModbusRegister, PlcWriteAudit
from services.telegraf_sync import is_generator_device, is_read_only_device

MAX_PIN_FAILURES = 5
PIN_LOCKOUT_S = 300
MIN_PIN_LENGTH = 4

_failures = {}
_failures_lock = threading.Lock()


def _manager_pin():
    return os.getenv("MANAGER_PIN", "").strip()


def write_status():
    """What the browser may show. Never includes the PIN itself."""
    if os.getenv("PLC_WRITES_ENABLED", "0").strip() != "1":
        return {"enabled": False, "reason": "Sending values to the PLC is switched off on this computer. DrillBit Twin is monitoring only."}
    if len(_manager_pin()) < MIN_PIN_LENGTH:
        return {"enabled": False, "reason": "Sending values to the PLC is blocked because no manager PIN is configured."}
    return {"enabled": True, "reason": None}


def require_writes_enabled():
    status = write_status()
    if not status["enabled"]:
        raise HTTPException(status_code=403, detail=status["reason"])


def check_pin(username, pin):
    """Raises unless the PIN is right. Refusals are 403, not 401: a wrong PIN must not sign the user out."""
    expected = _manager_pin()
    if len(expected) < MIN_PIN_LENGTH:
        raise HTTPException(status_code=403, detail="No manager PIN is configured on this computer.")
    with _failures_lock:
        count, since = _failures.get(username, (0, 0.0))
        if count >= MAX_PIN_FAILURES:
            wait = PIN_LOCKOUT_S - (time.monotonic() - since)
            if wait > 0:
                raise HTTPException(status_code=429, detail=f"Too many wrong PIN attempts. Try again in {math.ceil(wait / 60)} min.")
            count = 0
        if not hmac.compare_digest(str(pin or "").encode(), expected.encode()):
            _failures[username] = (count + 1, time.monotonic())
            raise HTTPException(status_code=403, detail="Manager PIN is missing or wrong. Nothing was sent.")
        _failures.pop(username, None)


def deny_write_to_read_only_device(device):
    """Monitored plant is read, never commanded, even by an administrator holding the PIN."""
    if is_read_only_device(device):
        kind = ("a generator controller" if is_generator_device(device)
                else "a gas blending skid controller")
        raise HTTPException(
            status_code=403,
            detail=f"'{device.name}' is {kind} and is read-only. "
                   "DrillBit Twin never writes to monitored plant.",
        )


def check_register_value(db, device_id, address, raw_value, coil=False):
    """The register must be in the saved map and the value inside its approved limits. Unknown means refused."""
    kinds = ("coil",) if coil else ("holding",)
    register = db.query(ModbusRegister).filter(
        ModbusRegister.device_id == device_id,
        ModbusRegister.address == address,
        ModbusRegister.register_type.in_(kinds),
    ).first()
    if register is None:
        raise HTTPException(status_code=400, detail=f"Register {address} is not in this device's register map. Nothing was sent.")
    if coil:
        return register
    if not math.isfinite(raw_value):
        raise HTTPException(status_code=400, detail="The value is not a number. Nothing was sent.")
    if register.min_value is None or register.max_value is None:
        raise HTTPException(status_code=400, detail=f"{register.field_name} has no approved minimum and maximum. An administrator must set both in the register map first. Nothing was sent.")
    engineering = raw_value * (1.0 if register.scale is None else register.scale) + (register.offset or 0.0)
    if not register.min_value <= engineering <= register.max_value:
        raise HTTPException(status_code=400, detail=f"{register.field_name} = {engineering:g} {register.unit or ''} is outside the approved range {register.min_value:g} to {register.max_value:g}. Nothing was sent.")
    return register


def open_audit(db, user, device, action, address, value, field=None):
    """Store the intent before the command goes out, so a crash mid-write still leaves a trace."""
    row = PlcWriteAudit(username=user.username, device_id=getattr(device, "id", None), device_name=getattr(device, "name", None),
                        action=action, address=address, field_name=field, value=str(value), outcome="requested")
    try:
        db.add(row)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="The write could not be recorded in the audit log, so nothing was sent.")
    return row


def close_audit(db, row, result):
    row.outcome = "sent" if result.get("success") else "failed"
    row.detail = None if result.get("success") else str(result.get("error"))[:500]
    db.commit()
