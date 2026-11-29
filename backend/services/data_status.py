"""Data-status classification: tells apart a valid zero, an unmapped tag, stale data, bad quality, a disconnected PLC,
an unavailable database and insufficient history, instead of one generic "no data" message."""
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

STALE_S = 60.0            # live value older than this is stale
MIN_SAMPLES = 30          # fewer samples in the window = insufficient history for trends / baselines
LOG_CANDIDATES = [os.path.join(os.path.dirname(__file__), "..", "..", "logs", "telegraf.log")]
_ERR = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) E! \[inputs\.modbus\] Error in plugin: dial tcp ([\d.:]+): (.*)$")
_OK = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) [IW]! \[inputs\.modbus\]")

LABELS = {
    "DEMO": ("Demo — simulated data", "demo"),
    "LIVE": ("Live", "ok"),
    "HISTORICAL": ("Historical period", "info"),
    "STALE": ("Stale — no new samples", "warn"),
    "PLC_DISCONNECTED": ("PLC disconnected", "bad"),
    "DB_UNAVAILABLE": ("Historian database unavailable", "bad"),
    "NO_MAPPING": ("No tags mapped", "bad"),
    "NO_DATA_IN_PERIOD": ("No data in this period", "warn"),
    "INSUFFICIENT_HISTORY": ("Insufficient history in period", "warn"),
}


def collector_state(now: Optional[float] = None, paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """Last Modbus connection error of the collector (Telegraf log), read-only. None values = log not available."""
    now = now or time.time()
    for p in paths or LOG_CANDIDATES:
        try:
            with open(p, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 65536))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        last_err = None
        for ln in reversed(lines):
            m = _ERR.match(ln.strip())
            if m:
                t = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
                last_err = {"t": t, "endpoint": m.group(2), "error": m.group(3)[:160]}
                break
        failing = bool(last_err and now - last_err["t"] < 120)
        return {"log": True, "failing": failing, "last_error": last_err}
    return {"log": False, "failing": None, "last_error": None}


def classify(rows: List[Dict[str, Any]], keys: List[str], configured, tag_sources: Dict[str, List[str]], *, db_ok: bool, db_error: str,
             live: bool, now: float, demo: bool, collector: Dict[str, Any], last_sample_t: Optional[float], labels: Dict[str, str]) -> Dict[str, Any]:
    if demo:
        code = "DEMO"
    elif not db_ok:
        code = "DB_UNAVAILABLE"
    elif not configured:
        code = "NO_MAPPING"
    else:
        code = None
    signals = []
    latest = None
    for k in keys:
        vals = [(r["t"], r.get(k)) for r in rows if r.get(k) is not None]
        mapped = k in (configured or []) or demo
        if not mapped:
            st, note = "UNMAPPED", "no Modbus register mapped"
        elif not vals:
            st, note = "MISSING", "mapped, no samples in the period"
        else:
            t_last, v_last = vals[-1]
            latest = t_last if latest is None or t_last > latest else latest
            if live and now - t_last > STALE_S:
                st, note = "STALE", f"last sample {int(now - t_last)} s ago"
            elif v_last == 0:
                st, note = "VALID_ZERO", "valid zero reading (sensor reporting 0)"
            else:
                st, note = "VALID", ""
        signals.append({"key": k, "label": labels.get(k, k), "tags": tag_sources.get(k, []), "status": st, "note": note, "samples": len(vals)})
    n = max((s["samples"] for s in signals), default=0)
    if code is None:
        if n == 0:
            code = "PLC_DISCONNECTED" if (live and collector.get("failing")) else "NO_DATA_IN_PERIOD"
        elif live and latest is not None and now - latest > STALE_S:
            code = "PLC_DISCONNECTED" if collector.get("failing") else "STALE"
        elif n < MIN_SAMPLES:
            code = "INSUFFICIENT_HISTORY"
        else:
            code = "LIVE" if live else "HISTORICAL"
    label, tone = LABELS[code]
    detail = {
        "DEMO": "Simulated signals through the real calculations; not field data.",
        "DB_UNAVAILABLE": f"The historian database did not answer: {db_error}",
        "NO_MAPPING": "No telemetry tag is mapped (Settings › Modbus Configuration).",
        "PLC_DISCONNECTED": "The collector cannot reach the PLC" + (f" ({collector['last_error']['endpoint']}: {collector['last_error']['error']})" if collector.get("last_error") else "") + ".",
        "STALE": f"Tags are mapped but the newest sample is older than {int(STALE_S)} s; the collector log shows no connection error.",
        "NO_DATA_IN_PERIOD": "The historian has no samples in the selected period.",
        "INSUFFICIENT_HISTORY": f"Only {n} sample(s) in the period - too few for trends, baselines and statistics.",
        "LIVE": "Receiving data.", "HISTORICAL": "A past period from the historian.",
    }[code]
    return {"code": code, "label": label, "tone": tone, "detail": detail, "latest_t": latest, "last_sample_t": last_sample_t or latest,
            "collector": collector, "signals": signals, "samples": n, "stale_after_s": STALE_S, "min_samples": MIN_SAMPLES}
