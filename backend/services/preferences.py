"""Generic key/value UI preferences (layouts, rig name, EDR strips).

Keys that hold secrets or safety-relevant settings have their own role-checked endpoints and are
reserved here: the generic routes can neither read nor overwrite them.
"""
import json
import re
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.router import get_current_user
from database import get_db
from db_models import SystemPreference, User
from services.websocket_server import ws_manager

router = APIRouter(prefix="/preferences", tags=["preferences"])

# sync_config / etp_config: central-server URLs and device tokens (admin, /sync/config, /etp/config)
# analytics_data_mode: real vs demo data for Rig Analytics (admin, PUT /analytics/source)
# mud_pump_config_*: pump set-up (operator/admin, PUT /mud-pumps/{id}/configuration)
RESERVED_KEYS = frozenset({"sync_config", "etp_config", "analytics_data_mode"})
RESERVED_PREFIXES = ("mud_pump_config_",)
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


def _check_key(key: str) -> None:
    if not KEY_PATTERN.match(key):
        raise HTTPException(status_code=400, detail="Invalid preference key")
    if key in RESERVED_KEYS or key.startswith(RESERVED_PREFIXES):
        raise HTTPException(status_code=403, detail="This setting is managed through its own endpoint")


@router.get("/{key}")
def get_preference(key: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    _check_key(key)
    pref = db.query(SystemPreference).filter(SystemPreference.key == key).first()
    if pref:
        try:
            return {"key": key, "value": json.loads(pref.value)}
        except json.JSONDecodeError:
            return {"key": key, "value": pref.value}
    return {"key": key, "value": None}


@router.post("/{key}")
async def set_preference(
    key: str,
    value: Any = Body(...),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    _check_key(key)
    pref = db.query(SystemPreference).filter(SystemPreference.key == key).first()
    val_str = json.dumps(value)

    if pref:
        pref.value = val_str
    else:
        pref = SystemPreference(key=key, value=val_str)
        db.add(pref)

    db.commit()
    db.refresh(pref)

    # Broadcast preference update via WebSocket for real-time synchronization across all devices
    try:
        await ws_manager.broadcast({
            "_type": "preference_updated",
            "key": key,
            "value": value
        })
    except Exception:
        # Prevent preference save failure if WebSocket broadcast fails
        pass

    return {"key": pref.key, "value": value}
