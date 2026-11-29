"""Empty page layouts for periods without samples (e.g. PLC not connected).

The structure of a page response is taken from the same calculation run on the simulated timeline, then EVERY value is
removed: numbers -> None, free text -> None, time-stamped items (events, connections, series) -> empty lists. Only
structural labels (key, label, unit, name, title ...) survive, so the page draws its normal panels with no values in them.
No simulated number, text or event can reach the real view."""
from typing import Any

KEEP_STR = {"key", "label", "unit", "units", "metric", "group", "short", "column", "field", "axis", "id", "op"}
TIME_KEYS = {"t", "start", "end", "time", "t0", "t1", "stop", "md", "depth", "from", "to", "since"}
BLOCK = ("SIMULAT", "DEMO", "SAMPLE")


def _bad(s: str) -> bool:
    u = s.upper()
    return any(b in u for b in BLOCK)


# measured / calibrated attachments: absent, not an empty structure (an empty one would still read as "calibrated" / "measured")
DROP = {"flow_cal", "psd", "calibration", "ppfg", "fit", "lot"}


def blankify(o: Any, key: str = "") -> Any:
    if key in DROP and isinstance(o, (dict, list)):
        return None
    if isinstance(o, bool):
        # sub-results switch to their own "no data" state; flags that describe simulated content are cleared
        return False if key in ("simulated", "demo", "available", "ongoing", "in_progress", "approved") else o
    if isinstance(o, (int, float)):
        return None
    if isinstance(o, str):
        if key == "tone":
            return "muted"
        if key == "status":
            return "No data"
        if key == "reason":
            return "No data in the selected period."
        if key in KEEP_STR and not _bad(o):
            return o
        return ""
    if isinstance(o, dict):
        if key == "series" or ("t" in o and isinstance(o.get("t"), list)):
            return {k: [] for k in o}
        return {k: blankify(v, k) for k, v in o.items()}
    if isinstance(o, list):
        if not o:
            return []
        if all(isinstance(x, dict) for x in o) and not any(TIME_KEYS & set(x) for x in o) and all(("key" in x or "label" in x) for x in o):
            return [blankify(x, "") for x in o]
        return []
    return None
