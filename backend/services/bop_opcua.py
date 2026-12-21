"""BOP monitoring only; no writes, methods, browsing or automatic commissioning."""
import asyncio
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from auth.router import get_current_user, require_admin

PRESSURES = ("AnnularPressure", "ManifoldPressure", "AccumulatorPressure", "BopTestPressure")
RAMS = ("annular", "pipe", "blind", "shear")
FIELDS = PRESSURES + tuple(f"{ram}_{state}" for ram in RAMS for state in ("open", "close"))
router = APIRouter(prefix="/bop-opcua", dependencies=[Depends(get_current_user)])
_lock = asyncio.Lock()
_cache = {}


class Config(BaseModel):
    endpoint: str = Field(default="", max_length=300)
    nodes: dict[str, str] = Field(default_factory=dict)
    pressure_units: dict[str, Literal["psi", "bar"]] = Field(default_factory=dict)
    enabled: bool = False


def config_path():
    return Path(__file__).resolve().parents[2] / "data" / "bop-opcua.json"


def load_config():
    try:
        return Config.model_validate_json(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()


def validate(cfg):
    if cfg.endpoint:
        try:
            url = urlsplit(cfg.endpoint)
            if (url.scheme != "opc.tcp" or not url.hostname or not url.port or url.username is not None
                    or url.password is not None or url.query or url.fragment or any(c.isspace() for c in cfg.endpoint)):
                raise ValueError()
        except ValueError:
            raise HTTPException(422, "Use opc.tcp://host:port without credentials")
    nodes = {key: value.strip() for key, value in cfg.nodes.items() if value.strip()}
    if any(key not in FIELDS or len(value) > 250 or not re.fullmatch(r"ns=\d+;[isgb]=[^\r\n]+", value)
           for key, value in nodes.items()):
        raise HTTPException(422, "Supply a supported OPC UA NodeID for each mapped field")
    if len(set(nodes.values())) != len(nodes):
        raise HTTPException(422, "Each mapped signal requires a distinct node")
    if any(key not in PRESSURES for key in cfg.pressure_units):
        raise HTTPException(422, "Source pressure units apply only to pressure fields")
    if cfg.enabled and (not cfg.endpoint or not nodes):
        raise HTTPException(422, "Configure the endpoint and at least one node first")
    return cfg.model_copy(update={"nodes": nodes})


@router.get("/config", dependencies=[Depends(require_admin)])
def get_config():
    return load_config()


@router.put("/config", dependencies=[Depends(require_admin)])
async def set_config(cfg: Config):
    if os.getenv("DRILLBIT_ISOLATED_TEST") == "1":
        raise HTTPException(403, "Configuration writes disabled in isolated mode")
    cfg = validate(cfg)
    path = config_path()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        out.write(cfg.model_dump_json(indent=2))
        temp = Path(out.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return cfg


def normalize(values, pressure_units=None):
    pressure_units = pressure_units or {}
    pressures = {key: value for key in PRESSURES if type(value := values.get(key)) in (int, float)
                 and math.isfinite(value) and value >= 0}
    pressures = {key: value * 14.503773773 if pressure_units.get(key) == "bar" else value
                 for key, value in pressures.items()}
    positions = {}
    for key in RAMS:
        opened, closed = values.get(f"{key}_open"), values.get(f"{key}_close")
        positions[key] = "Open" if opened is True and closed is False else "Closed" if closed is True and opened is False else "Unknown"
    return pressures, positions


async def read_nodes(cfg):
    from asyncua import Client
    client = Client(cfg.endpoint, timeout=3)
    names = ("BOP_OPCUA_CLIENT_CERT", "BOP_OPCUA_CLIENT_KEY", "BOP_OPCUA_SERVER_CERT")
    paths = [os.environ.get(name, "") for name in names]
    if not all(path and Path(path).is_file() and "," not in path for path in paths):
        return {"status": "Certificates required"}
    await client.set_security_string("Basic256Sha256,SignAndEncrypt," + ",".join(paths))
    async with client:
        result = await client.read_attributes([client.get_node(node) for node in cfg.nodes.values()])
    # No stale, timestamp-less, uncertain, or bad readings are shown.
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    values = {}
    times = []
    for name, reading in zip(cfg.nodes, result):
        stamp = reading.SourceTimestamp
        if (reading.StatusCode.is_good() and stamp and stamp.tzinfo and
                -2 <= (now - stamp).total_seconds() <= 10 and reading.Value is not None):
            values[name] = reading.Value.Value
            times.append(stamp)
    pressures, positions = normalize(values, cfg.pressure_units)
    return {"status": "Reporting" if pressures or any(x != "Unknown" for x in positions.values()) else "No fresh data",
            "pressures": pressures, "positions": positions, "last_update": max(times).isoformat() if times else None}


@router.get("/status")
async def status():
    if os.getenv("DRILLBIT_ISOLATED_TEST") == "1":
        return {"status": "Disabled in isolated mode"}
    try:
        cfg = validate(load_config())
    except (HTTPException, ValidationError, OSError):
        return {"status": "Invalid configuration"}
    if not cfg.enabled:
        return {"status": "Disabled"}
    if os.getenv("BOP_OPCUA_ALLOW_READ") != "1":
        return {"status": "Not commissioned"}
    key = cfg.model_dump_json()
    async with _lock:
        if _cache.get("key") == key and time.monotonic() < _cache["expires"]:
            return _cache["data"]
        try:
            data = await asyncio.wait_for(read_nodes(cfg), timeout=5)
        except ImportError:
            data = {"status": "OPC UA client not installed"}
        except Exception:
            data = {"status": "Disconnected"}
        _cache.update(key=key, expires=time.monotonic() + 2, data=data)
        return data
