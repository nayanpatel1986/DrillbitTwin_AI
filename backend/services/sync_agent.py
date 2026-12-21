import gzip
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests

from database import SessionLocal
from db_models import SystemPreference, Well, WellStatus
from services.central_trust import CA_FILE


SYNC_CONFIG_KEY = "sync_config"

MIN_SYNC_INTERVAL_MS = 1000
SCHEMA_VERSION = "1.0"
REQUEST_TIMEOUT_SEC = max(5, int(os.getenv("SYNC_REQUEST_TIMEOUT_SEC", "15")))

DATA_DIR = (Path(os.environ['DRILLBIT_TEST_DATA_DIR']) if os.getenv('DRILLBIT_ISOLATED_TEST') == '1'
            else Path(__file__).resolve().parents[1] / "data")
PROJECT_DIR = Path(__file__).resolve().parents[2]
BUFFER_DIR = DATA_DIR / "sync_buffer"
STATE_FILE = DATA_DIR / "sync_state.json"


def _ca_bundle_path() -> str:
    """Resolve TLS trust files after the offline project folder is relocated."""
    configured = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE") or os.getenv("SSL_CERT_FILE")
    candidates = [Path(configured)] if configured else []
    candidates.extend((
        CA_FILE,
        PROJECT_DIR / "data" / "central-trust" / "ca-bundle.pem",
    ))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    # Always pass a valid bundle explicitly so an obsolete environment path
    # cannot override Requests' certificate verification settings.
    return requests.certs.where()

DEFAULT_SYNC_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "centralUrl": "https://localhost:6000",
    "deviceId": "E-1400-7",
    "deviceToken": "",
    "batchSeconds": 1,
    "flushIntervalMs": 1000,
    "maxBufferDays": 15,
    "compression": True,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_int(value: Any, fallback: int, minimum: int) -> int:
    try:
        number = int(value)
    except Exception:
        number = fallback
    return max(minimum, number)


def _sanitize_value(value: Any):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            sanitized = _sanitize_value(item)
            if sanitized is not None:
                cleaned[str(key)] = sanitized
        return cleaned
    if isinstance(value, (list, tuple)):
        cleaned = []
        for item in value:
            sanitized = _sanitize_value(item)
            if sanitized is not None:
                cleaned.append(sanitized)
        return cleaned
    return str(value)


def _load_pref_json(key: str, default: Dict[str, Any]) -> Dict[str, Any]:
    db = SessionLocal()
    try:
        pref = db.query(SystemPreference).filter(SystemPreference.key == key).first()
        if not pref or not pref.value:
            return dict(default)
        parsed = json.loads(pref.value)
        if not isinstance(parsed, dict):
            return dict(default)
        merged = dict(default)
        merged.update(parsed)
        return merged
    except Exception:
        return dict(default)
    finally:
        db.close()


def _active_well_payload() -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        well = db.query(Well).filter(Well.status == WellStatus.ACTIVE.value).order_by(Well.start_date.desc()).first()
        if not well:
            return None
        meta = {}
        if well.description:
            try:
                meta = json.loads(well.description)
                if not isinstance(meta, dict):
                    meta = {}
            except Exception:
                meta = {}
        return {
            "id": well.id,
            "name": well.name,
            "uwi": well.api_number or "",
            "operator": well.operator or "",
            "field": meta.get("field", ""),
            "rig": meta.get("rig", ""),
            "location": meta.get("location", ""),
            "country": meta.get("country", ""),
            "serviceType": meta.get("serviceType", ""),
            "jobNo": meta.get("jobNo", ""),
            "objective": meta.get("objective", ""),
            "companyMan": meta.get("companyMan", ""),
            "toolpusher": meta.get("toolpusher", ""),
            "plannedTdM": meta.get("plannedTdM"),
            "spudDate": meta.get("spudDate", ""),
            "status": well.status,
            "startedAt": well.start_date.isoformat() if well.start_date else None,
            "completedAt": well.end_date.isoformat() if well.end_date else None,
        }
    finally:
        db.close()


class SyncAgent:
    def __init__(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BUFFER_DIR.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.running = False
        self.thread = None
        self.config = dict(DEFAULT_SYNC_CONFIG)
        self.state = {
            "nextSeq": 1,
            "droppedBatches": 0,
            "sentBatches": 0,
            "ackedBatches": 0,
            "ackedPoints": 0,
        }
        self.current_batch = {"channels": [], "events": []}
        self.connected = False
        self.last_sync_at = None
        self.last_error = None
        now = time.time()
        self.last_seal_at = now
        self.last_flush_at = 0.0
        self._load_state()

    def _load_state(self):
        if not STATE_FILE.exists():
            return
        try:
            parsed = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                self.state.update(parsed)
        except Exception:
            pass

    def _persist_state(self):
        try:
            STATE_FILE.write_text(json.dumps(self.state), encoding="utf-8")
        except Exception:
            pass

    def _normalize_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(DEFAULT_SYNC_CONFIG)
        merged.update(config or {})
        merged["enabled"] = bool(merged.get("enabled", True))
        merged["centralUrl"] = str(merged.get("centralUrl") or "").strip()
        merged["deviceId"] = str(merged.get("deviceId") or DEFAULT_SYNC_CONFIG["deviceId"]).strip()
        merged["deviceToken"] = str(merged.get("deviceToken") or "")
        merged["batchSeconds"] = _safe_int(merged.get("batchSeconds"), 1, 1)
        merged["flushIntervalMs"] = _safe_int(merged.get("flushIntervalMs"), 1000, MIN_SYNC_INTERVAL_MS)
        merged["maxBufferDays"] = _safe_int(merged.get("maxBufferDays"), 15, 1)
        merged["compression"] = bool(merged.get("compression", True))
        return merged

    def start(self):
        with self.lock:
            self.config = self._normalize_config(_load_pref_json(SYNC_CONFIG_KEY, DEFAULT_SYNC_CONFIG))
            if self.running:
                return
            self.running = True
            self.thread = threading.Thread(target=self._run_loop, daemon=True, name="sync-agent")
            self.thread.start()

    def stop(self):
        with self.lock:
            self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)

    def update_config(self, config: Dict[str, Any]):
        with self.lock:
            current_token = self.config.get("deviceToken", "")
            next_config = dict(config)
            if "deviceToken" not in next_config and current_token:
                next_config["deviceToken"] = current_token
            self.config = self._normalize_config(next_config)
            self.last_error = None if self.config["centralUrl"] else "Central URL not configured"
        if self.config["enabled"] and self.config["centralUrl"]:
            # Upload in the background: a slow or unreachable central server (or a large offline buffer)
            # must never block backend startup or a settings save.
            threading.Thread(target=self._flush_quietly, name="edge-sync-initial-flush", daemon=True).start()

    def _flush_quietly(self):
        try:
            self.flush(heartbeat_when_empty=True)
        except Exception as exc:  # pragma: no cover
            with self.lock:
                self.connected = False
                self.last_error = f"Initial flush failed: {exc}"

    def enqueue_telemetry(self, data: Dict[str, Any], now_ms: Optional[int] = None):
        with self.lock:
            if not self.config["enabled"]:
                return
            now_ms = now_ms or int(time.time() * 1000)
            payload = {
                "ts": datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).isoformat(),
                "values": _sanitize_value(data or {}),
            }
            active_well = _active_well_payload()
            if active_well:
                payload["well"] = active_well
            self.current_batch["channels"].append(payload)

    def _buffer_files(self) -> List[Path]:
        return sorted(BUFFER_DIR.glob("batch-*.json.gz"))

    def _points_of(self, path: Path) -> int:
        parts = path.name.split("-")
        if len(parts) < 3:
            return 0
        try:
            return int(parts[2].split(".")[0])
        except Exception:
            return 0

    def _seal_if_due(self):
        now = time.time()
        with self.lock:
            if not self.config["enabled"]:
                return
            due = (now - self.last_seal_at) >= self.config["batchSeconds"]
            if due:
                self._seal_locked(now)

    def _seal_locked(self, now: float):
        self.last_seal_at = now
        if not self.current_batch["channels"] and not self.current_batch["events"]:
            return
        seq = int(self.state.get("nextSeq", 1))
        self.state["nextSeq"] = seq + 1
        points = len(self.current_batch["channels"])
        batch = {
            "seq": seq,
            "deviceId": self.config["deviceId"],
            "schemaVersion": SCHEMA_VERSION,
            "createdAt": _utc_now_iso(),
            "channels": self.current_batch["channels"],
            "events": self.current_batch["events"],
        }
        filename = f"batch-{seq:09d}-{points:06d}.json.gz"
        body = json.dumps(batch).encode("utf-8")
        compressed = gzip.compress(body) if self.config["compression"] else body
        (BUFFER_DIR / filename).write_bytes(compressed)
        self.current_batch = {"channels": [], "events": []}
        self._persist_state()
        self._prune_locked(now)

    def _prune_locked(self, now: float):
        cutoff = now - (self.config["maxBufferDays"] * 86400)
        dropped = 0
        for file_path in self._buffer_files():
            try:
                if file_path.stat().st_mtime < cutoff:
                    file_path.unlink(missing_ok=True)
                    dropped += 1
            except Exception:
                pass
        if dropped:
            self.state["droppedBatches"] = int(self.state.get("droppedBatches", 0)) + dropped
            self._persist_state()

    def _ingest_url(self) -> str:
        base = self.config["centralUrl"].strip()
        if not base:
            return ""
        lowered = base.lower()
        if not lowered.startswith("https://") and not lowered.startswith(("http://localhost", "http://127.0.0.1")):
            raise ValueError("Central URL refused: HTTPS is required outside localhost")
        if base.endswith("/ingest"):
            return base
        return urljoin(base.rstrip("/") + "/", "/ingest")

    def _post_payload(self, payload_bytes: bytes, compressed: bool) -> Dict[str, Any]:
        try:
            url = self._ingest_url()
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not url:
            return {"ok": False, "error": "Central URL not configured"}
        headers = {
            "Content-Type": "application/json",
            "X-Device-Id": self.config["deviceId"],
            "X-Schema-Version": SCHEMA_VERSION,
        }
        if compressed:
            headers["Content-Encoding"] = "gzip"
        token = self.config.get("deviceToken") or ""
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = requests.post(
                url, data=payload_bytes, headers=headers, timeout=REQUEST_TIMEOUT_SEC,
                verify=_ca_bundle_path(),
            )
            return {
                "ok": 200 <= response.status_code < 300,
                "status": response.status_code,
                "body": response.text[:300],
            }
        except requests.RequestException as exc:
            return {"ok": False, "error": str(exc)}

    def flush(self, heartbeat_when_empty: bool = False):
        with self.lock:
            if not self.config["enabled"]:
                return
            self._seal_locked(time.time())
            files = self._buffer_files()
            compressed = bool(self.config["compression"])

        if not files and heartbeat_when_empty:
            heartbeat = {
                "seq": int(self.state.get("nextSeq", 1)),
                "deviceId": self.config["deviceId"],
                "schemaVersion": SCHEMA_VERSION,
                "createdAt": _utc_now_iso(),
                "channels": [],
                "events": [{"ts": _utc_now_iso(), "type": "heartbeat", "payload": {"source": "edge-sync"}}],
            }
            body = json.dumps(heartbeat).encode("utf-8")
            payload = gzip.compress(body) if compressed else body
            result = self._post_payload(payload, compressed)
            with self.lock:
                self.connected = bool(result.get("ok"))
                self.last_error = None if result.get("ok") else result.get("error") or f"HTTP {result.get('status')}"
                if result.get("ok"):
                    self.state["sentBatches"] = int(self.state.get("sentBatches", 0)) + 1
                    self.state["ackedBatches"] = int(self.state.get("ackedBatches", 0)) + 1
                    self.last_sync_at = _utc_now_iso()
                    self._persist_state()
            return

        for file_path in files:
            try:
                payload = file_path.read_bytes()
            except Exception as exc:
                with self.lock:
                    self.connected = False
                    self.last_error = f"Buffer read error: {exc}"
                break

            result = self._post_payload(payload, compressed)
            with self.lock:
                if result.get("ok"):
                    try:
                        file_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    self.connected = True
                    self.last_error = None
                    self.last_sync_at = _utc_now_iso()
                    self.state["sentBatches"] = int(self.state.get("sentBatches", 0)) + 1
                    self.state["ackedBatches"] = int(self.state.get("ackedBatches", 0)) + 1
                    self.state["ackedPoints"] = int(self.state.get("ackedPoints", 0)) + self._points_of(file_path)
                    self._persist_state()
                else:
                    self.connected = False
                    self.last_error = result.get("error") or f"HTTP {result.get('status')}"
                    break

    def get_config(self) -> Dict[str, Any]:
        with self.lock:
            return {
                **self.config,
                "deviceTokenSet": bool(self.config.get("deviceToken")),
            }

    def get_status(self) -> Dict[str, Any]:
        with self.lock:
            files = self._buffer_files()
            buffered_points = sum(self._points_of(file_path) for file_path in files)
            oldest_age_sec = None
            if files:
                try:
                    oldest_age_sec = max(0, round(time.time() - files[0].stat().st_mtime))
                except Exception:
                    oldest_age_sec = None
            last_error = self.last_error
            if self.config["enabled"] and not self.config["centralUrl"]:
                last_error = "Central URL not configured"
            return {
                "enabled": self.config["enabled"],
                "connected": self.connected,
                "deviceId": self.config["deviceId"],
                "centralUrl": self.config["centralUrl"],
                "bufferedBatches": len(files),
                "bufferedPoints": buffered_points,
                "syncLagSec": oldest_age_sec,
                "lastSyncAt": self.last_sync_at,
                "ackedBatches": int(self.state.get("ackedBatches", 0)),
                "ackedPoints": int(self.state.get("ackedPoints", 0)),
                "droppedBatches": int(self.state.get("droppedBatches", 0)),
                "lastError": last_error,
                "batchSeconds": self.config["batchSeconds"],
                "flushIntervalMs": self.config["flushIntervalMs"],
                "maxBufferDays": self.config["maxBufferDays"],
                "compression": self.config["compression"],
            }

    def _run_loop(self):
        while self.running:
            try:
                self._seal_if_due()
                with self.lock:
                    due_flush = (time.time() - self.last_flush_at) * 1000 >= self.config["flushIntervalMs"]
                if due_flush:
                    self.flush(heartbeat_when_empty=True)
                    with self.lock:
                        self.last_flush_at = time.time()
            except Exception as exc:
                with self.lock:
                    self.connected = False
                    self.last_error = str(exc)
            time.sleep(1.0)


sync_agent = SyncAgent()
