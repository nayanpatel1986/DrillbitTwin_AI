import json
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.router import get_current_user
from database import get_db
from db_models import SystemPreference, User
from services.websocket_server import ws_manager

router = APIRouter(prefix="/preferences", tags=["preferences"])

# The table behind this endpoint also holds the central-sync device token, camera passwords and engineering settings.
# Those have their own endpoints with their own permission checks. Only screen layouts and labels may pass through here;
# any other key is refused, so a new server-side setting is private unless someone lists it.
SCREEN_KEYS = frozenset({
    "rig_name",
    "drillingTwinUnits_v1",
    "edr-global-preferences",
})
SCREEN_KEY_PREFIXES = ("drillingTwinLayout_", "camera_dashboard", "drilling_overview", "edr-", "edr_", "drillbit.edr")


def require_screen_key(key: str) -> str:
    if key in SCREEN_KEYS or key.startswith(SCREEN_KEY_PREFIXES):
        return key
    raise HTTPException(status_code=403, detail="This setting is not a screen preference")


@router.get("/{key}")
def get_preference(key: str = Depends(require_screen_key), db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    pref = db.query(SystemPreference).filter(SystemPreference.key == key).first()
    if pref:
        try:
            return {"key": key, "value": json.loads(pref.value)}
        except json.JSONDecodeError:
            return {"key": key, "value": pref.value}
    return {"key": key, "value": None}


@router.post("/{key}")
async def set_preference(
    key: str = Depends(require_screen_key),
    value: Any = Body(...),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user)
):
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
        await ws_manager.broadcast_event({
            "_type": "preference_updated",
            "key": key,
            "value": value
        })
    except Exception:
        # Prevent preference save failure if WebSocket broadcast fails
        pass

    return {"key": pref.key, "value": value}
