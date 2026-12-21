"""Rig cameras: read-only live view for the Cameras page.

Two ways to show a camera:
  * snapshot / mjpeg  - the backend fetches the camera's own JPEG snapshot (or MJPEG) URL and streams it to the browser
                        as MJPEG. Needs no extra software; snapshot mode refreshes a few times per second.
  * rtsp              - full-motion video through the optional go2rtc converter (runtime/go2rtc/go2rtc.exe, loopback only).
                        The browser receives fragmented MP4 over a WebSocket relayed by this backend (MSE playback).

Safety: cameras are only read (HTTP GET / RTSP play). Nothing is ever sent to a camera (no PTZ, no settings).
Camera passwords are stored encrypted in system_preferences and are never returned to the browser. The browser opens
streams with a short-lived signed ticket, because <img> and WebSocket requests cannot carry the login header.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit, urlunsplit

import requests
from fastapi import APIRouter, Body, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from auth.router import get_current_user
from database import get_db
from db_models import SystemPreference, User

router = APIRouter()

PREF_KEY = "rig_cameras"
KINDS = ("snapshot", "mjpeg", "rtsp")
MAX_CAMERAS = 16
TICKET_TTL_S = 120
GO2RTC = os.environ.get("GO2RTC_URL", "http://127.0.0.1:1984")
BOUNDARY = "drillbitframe"


# ---------------------------------------------------------------- secrets
def _secret() -> bytes:
    s = os.environ.get("JWT_SECRET")
    if not s:
        raise RuntimeError("JWT_SECRET is required")
    return hashlib.sha256(("cameras:" + s).encode()).digest()


def _fernet():
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(_secret()))


def _enc(pw: str) -> str:
    return _fernet().encrypt(pw.encode()).decode() if pw else ""


def _dec(tok: str) -> str:
    if not tok:
        return ""
    try:
        return _fernet().decrypt(tok.encode()).decode()
    except Exception:
        return ""  # secret changed: the password has to be entered again


# ---------------------------------------------------------------- storage
def _load(db: Session) -> List[Dict[str, Any]]:
    row = db.query(SystemPreference).filter(SystemPreference.key == PREF_KEY).first()
    if not row or not row.value:
        return []
    try:
        val = json.loads(row.value)
        return val if isinstance(val, list) else []
    except ValueError:
        return []


def _save(db: Session, cams: List[Dict[str, Any]]) -> None:
    row = db.query(SystemPreference).filter(SystemPreference.key == PREF_KEY).first()
    if not row:
        row = SystemPreference(key=PREF_KEY, value="[]")
        db.add(row)
    row.value = json.dumps(cams)
    db.commit()


def _role(user) -> str:
    return str(getattr(user, "role", "") or "").lower()


def _public(c: Dict[str, Any]) -> Dict[str, Any]:
    return {k: c.get(k) for k in ("id", "name", "kind", "url", "username", "enabled", "fps", "location")} | {"has_password": bool(c.get("password_enc"))}


def _get(db: Session, cid: str) -> Dict[str, Any]:
    for c in _load(db):
        if c.get("id") == cid:
            if not c.get("enabled", True):
                raise HTTPException(status_code=409, detail="Camera is switched off in the camera settings")
            return c
    raise HTTPException(status_code=404, detail="Camera not found")


# ---------------------------------------------------------------- tickets (for <img> / WebSocket, which cannot send the auth header)
def make_ticket(cid: str, user: str, now: Optional[float] = None) -> str:
    exp = int((now or time.time()) + TICKET_TTL_S)
    body = base64.urlsafe_b64encode(json.dumps([cid, exp, user]).encode()).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{sig}"


def check_ticket(t: str, cid: str, now: Optional[float] = None) -> bool:
    try:
        body, sig = str(t or "").split(".", 1)
        if not hmac.compare_digest(sig, hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]):
            return False
        c, exp, _u = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return c == cid and float(exp) >= (now or time.time())
    except Exception:
        return False


# ---------------------------------------------------------------- validation
def _clean_url(kind: str, url: str) -> str:
    url = str(url or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Not a valid address: {url}")
    want = ("rtsp", "rtsps") if kind == "rtsp" else ("http", "https")
    if parts.scheme.lower() not in want or not parts.hostname:
        raise HTTPException(status_code=400, detail=f"{'RTSP' if kind == 'rtsp' else 'Snapshot / MJPEG'} address must start with {want[0]}:// and include the camera IP")
    if parts.username or parts.password or "@" in parts.netloc:
        raise HTTPException(status_code=400, detail="Put the username and password in their own boxes, not in the address")
    return url


def validate(cams_in: List[Dict[str, Any]], existing: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(cams_in, list) or len(cams_in) > MAX_CAMERAS:
        raise HTTPException(status_code=400, detail=f"Up to {MAX_CAMERAS} cameras")
    old = {c.get("id"): c for c in existing}
    out, names = [], set()
    for i, c in enumerate(cams_in):
        name = str(c.get("name") or "").strip()[:40]
        kind = str(c.get("kind") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail=f"Camera {i + 1}: enter a name")
        if name.lower() in names:
            raise HTTPException(status_code=400, detail=f"Camera name '{name}' is used twice")
        names.add(name.lower())
        if kind not in KINDS:
            raise HTTPException(status_code=400, detail=f"{name}: type must be one of {', '.join(KINDS)}")
        fps = c.get("fps", 1)
        try:
            fps = float(fps if fps not in (None, "") else 1)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{name}: pictures per second must be a number")
        if not 0.2 <= fps <= 5:
            raise HTTPException(status_code=400, detail=f"{name}: pictures per second must be 0.2 to 5")
        cid = str(c.get("id") or "") if str(c.get("id") or "") in old else uuid.uuid4().hex[:10]
        pw = c.get("password")
        rec = {"id": cid, "name": name, "kind": kind, "url": _clean_url(kind, c.get("url")), "username": str(c.get("username") or "").strip()[:60],
               "enabled": bool(c.get("enabled", True)), "fps": fps, "location": str(c.get("location") or "").strip()[:40],
               "password_enc": _enc(str(pw)) if pw not in (None, "") else (old.get(cid, {}).get("password_enc", "") if not c.get("clear_password") else "")}
        out.append(rec)
    return out


# ---------------------------------------------------------------- camera access (GET only)
def _auth(c):
    user, pw = c.get("username") or "", _dec(c.get("password_enc", ""))
    return (user, pw) if user else None


def _get_url(c, stream=False, timeout=8):
    auth = _auth(c)
    r = requests.get(c["url"], auth=auth, stream=stream, timeout=timeout)
    if r.status_code == 401 and auth:  # many IP cameras require digest authentication
        r.close()
        r = requests.get(c["url"], auth=requests.auth.HTTPDigestAuth(*auth), stream=stream, timeout=timeout)
    return r


def _rtsp_src(c) -> str:
    parts = urlsplit(c["url"])
    auth = _auth(c)
    if auth:
        net = f"{quote(auth[0], safe='')}:{quote(auth[1], safe='')}@{parts.netloc}"
        return urlunsplit((parts.scheme, net, parts.path, parts.query, parts.fragment))
    return c["url"]


_reg_lock = threading.Lock()
_registered: Dict[str, str] = {}


def converter_status() -> Dict[str, Any]:
    try:
        r = requests.get(GO2RTC + "/api", timeout=1.5)
        return {"running": r.status_code == 200}
    except requests.RequestException:
        return {"running": False}


def _register(c) -> str:
    """Add / refresh the stream in the loopback converter (go2rtc keeps it until restart)."""
    name = "cam_" + c["id"]
    src = _rtsp_src(c)
    sig = hashlib.sha256(src.encode()).hexdigest()
    with _reg_lock:
        if _registered.get(name) == sig:
            return name
        r = requests.put(GO2RTC + "/api/streams", params={"name": name, "src": src}, timeout=4)
        if r.status_code >= 400:
            raise RuntimeError(f"converter refused the stream ({r.status_code})")
        _registered[name] = sig
    return name


# ---------------------------------------------------------------- API
@router.get("/cameras")
def list_cameras(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cams = _load(db)
    return {"cameras": [_public(c) for c in cams], "can_edit": _role(user) == "admin", "converter": converter_status(),
            "converter_path": "runtime/go2rtc/go2rtc.exe"}


@router.put("/cameras")
def save_cameras(body: Dict[str, Any] = Body(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if _role(user) != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    cams = validate(body.get("cameras") or [], _load(db))
    _save(db, cams)
    with _reg_lock:
        _registered.clear()
    return {"cameras": [_public(c) for c in cams]}


@router.get("/cameras/{cid}/ticket")
def camera_ticket(cid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = _get(db, cid)
    return {"ticket": make_ticket(cid, getattr(user, "username", "") or ""), "ttl_s": TICKET_TTL_S, "kind": c["kind"]}


def _frame(jpeg: bytes) -> bytes:
    return (f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n").encode() + jpeg + b"\r\n"


def _snapshot_stream(c, max_s: float = 3600):
    """Poll the camera's JPEG snapshot URL and yield MJPEG parts. Stops after max_s (the page reconnects)."""
    period = 1.0 / float(c.get("fps") or 1)
    end = time.time() + max_s
    fails = 0
    while time.time() < end:
        t0 = time.time()
        try:
            r = _get_url(c, timeout=6)
            ok = r.status_code == 200 and r.content[:2] == b"\xff\xd8"
            if ok:
                fails = 0
                yield _frame(r.content)
            else:
                fails += 1
        except requests.RequestException:
            fails += 1
        if fails >= 5:
            return  # camera unreachable: end the stream, the page shows "no signal" and retries
        time.sleep(max(0.05, period - (time.time() - t0)))


def _mjpeg_passthrough(r, max_s: float = 3600):
    end = time.time() + max_s
    try:
        for chunk in r.iter_content(chunk_size=32768):
            if chunk:
                yield chunk
            if time.time() > end:
                break
    finally:
        r.close()


@router.get("/cameras/{cid}/mjpeg")
def camera_mjpeg(cid: str, t: str = Query(""), db: Session = Depends(get_db)):
    if not check_ticket(t, cid):
        raise HTTPException(status_code=401, detail="Camera ticket expired - reload the page")
    c = _get(db, cid)
    db.close()
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    if c["kind"] == "snapshot":
        return StreamingResponse(_snapshot_stream(c), media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}", headers=headers)
    if c["kind"] == "mjpeg":
        try:
            r = _get_url(c, stream=True, timeout=8)
        except requests.RequestException:
            raise HTTPException(status_code=502, detail="Camera not reachable")
        if r.status_code != 200:
            r.close()
            raise HTTPException(status_code=502, detail=f"Camera answered {r.status_code}")
        return StreamingResponse(_mjpeg_passthrough(r), media_type=r.headers.get("Content-Type", "multipart/x-mixed-replace"), headers=headers)
    raise HTTPException(status_code=400, detail="RTSP cameras play as live video, not MJPEG")


@router.websocket("/ws/camera/{cid}")
async def camera_ws(websocket: WebSocket, cid: str, t: str = ""):
    """Relay the converter's MSE WebSocket (fragmented MP4) for one RTSP camera. Read-only."""
    if not check_ticket(t, cid):
        await websocket.close(code=4401)
        return
    from database import SessionLocal
    db = SessionLocal()
    try:
        c = _get(db, cid)
    except HTTPException as exc:
        await websocket.close(code=4404 if exc.status_code == 404 else 4409)
        return
    finally:
        db.close()
    if c["kind"] != "rtsp":
        await websocket.close(code=4400)
        return
    await websocket.accept()
    try:
        name = await asyncio.to_thread(_register, c)
    except Exception as exc:
        await websocket.send_text(json.dumps({"type": "error", "value": f"Live-video converter not running ({exc.__class__.__name__}). See camera settings."}))
        await websocket.close()
        return
    import websockets
    url = GO2RTC.replace("http://", "ws://").replace("https://", "wss://") + "/api/ws?src=" + quote(name)
    try:
        async with websockets.connect(url, max_size=None, open_timeout=6) as up:
            async def down_to_browser():
                async for msg in up:
                    if isinstance(msg, bytes):
                        await websocket.send_bytes(msg)
                    else:
                        await websocket.send_text(msg)

            async def browser_to_up():
                while True:
                    m = await websocket.receive()
                    if m.get("type") == "websocket.disconnect":
                        break
                    txt = m.get("text")
                    if txt is not None:
                        # only the playback request is forwarded (no other converter commands)
                        try:
                            msg = json.loads(txt)
                        except ValueError:
                            continue
                        if isinstance(msg, dict) and msg.get("type") == "mse" and re.fullmatch(r"[A-Za-z0-9.,\- ]{0,400}", str(msg.get("value", ""))):
                            await up.send(json.dumps({"type": "mse", "value": msg.get("value", "")}))
            tasks = [asyncio.create_task(down_to_browser()), asyncio.create_task(browser_to_up())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except Exception as exc:
        try:
            await websocket.send_text(json.dumps({"type": "error", "value": f"Camera stream stopped ({exc.__class__.__name__})"}))
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
