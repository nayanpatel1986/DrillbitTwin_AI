"""blank_page.blankify: no value, free text or simulated content survives. Run: python tests/test_blank_page.py"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services.blank_page import blankify  # noqa: E402


def _walk(o, k=""):
    if isinstance(o, dict):
        for kk, v in o.items():
            yield from _walk(v, kk)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v, k)
    else:
        yield k, o


def test_blankify_removes_values_text_and_events():
    src = {"available": True, "simulated": True, "kpi": {"rop": 12.3, "label": "ROP", "unit": "m/hr", "evidence": "ROP fell 20 % (SIMULATED)"},
           "events": [{"t": 1.0, "title": "Kick indicator", "level": "alert"}], "series": {"t": [1, 2], "rop": [3, 4]},
           "rows": [{"key": "wob", "label": "WOB", "value": 10.0, "tone": "ok", "status": "Live"}],
           "actions": ["Check hole cleaning"], "tag": {"label": "SAMPLE WELL", "kind": "approved"}, "inputs": {"flow_cal": [[0, 0], [100, 900]]},
           "sub": {"available": True, "reason": "x", "approved": True}}
    b = blankify(src)
    for k, v in _walk(b):
        assert not isinstance(v, (int, float)) or isinstance(v, bool), (k, v)
        assert not (isinstance(v, str) and any(w in v.upper() for w in ("SIMUL", "SAMPLE", "KICK", "HOLE CLEANING", "FELL"))), (k, v)
    assert b["events"] == [] and b["series"] == {"t": [], "rop": []} and b["actions"] == []
    assert b["rows"][0] == {"key": "wob", "label": "WOB", "value": None, "tone": "muted", "status": "No data"}
    assert b["kpi"]["label"] == "ROP" and b["kpi"]["unit"] == "m/hr" and b["kpi"]["evidence"] == ""
    assert b["simulated"] is False and b["sub"]["available"] is False and b["sub"]["approved"] is False
    assert b["inputs"]["flow_cal"] is None and b["tag"]["label"] is None or b["tag"]["label"] == ""
    json.dumps(b)


if __name__ == "__main__":
    import inspect
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    print(f"{'FAILED' if failed else 'ALL'} {failed} failed")
    sys.exit(1 if failed else 0)
