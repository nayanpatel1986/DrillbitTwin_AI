"""Unit tests for services/drillstring.py (run: python tests/test_drillstring.py)."""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import drillstring as ds  # noqa: E402

EQ = {"bit_size_in": 8.5, "dp_od_in": 5.0, "dp_id_in": 4.276,
      "components": [{"name": "Bit", "kind": "bit", "od_in": 8.5, "length_m": 0.3, "weight_kgpm": 150},
                     {"name": "DC", "kind": "dc", "od_in": 6.5, "id_in": 2.8125, "length_m": 100}]}


def test_steel_weight():
    # 5 in x 4.276 in plain-end pipe: ~26.6 kg/m
    assert abs(ds.steel_kgpm(5.0, 4.276) - 26.6) < 0.3
    assert ds.steel_kgpm(5.0, None) is None


def test_components_depths():
    comps, _ = ds.string_components(EQ, 1000.0)
    assert [c["kind"] for c in comps] == ["bit", "dc", "dp"]
    assert comps[0]["bottom_md"] == 1000.0 and comps[-1]["top_md"] == 0.0
    assert abs(comps[-1]["length_m"] - 899.7) < 0.2


def test_vertical_no_drag_equals_buoyed_weight():
    comps, _ = ds.string_components(EQ, 1000.0)
    st = ds._stations([])
    h = ds.soft_string(comps, st, 1000.0, 1.2, 0.25, 0.25, None, "hoist")
    r = ds.soft_string(comps, st, 1000.0, 1.2, 0.25, 0.25, None, "rotate")
    air = sum(c["length_m"] * c["weight_kgpm"] for c in comps) / 1000
    assert abs(r["tension_t"] - air * (1 - 1200 / 7850)) < 0.6
    assert abs(h["tension_t"] - r["tension_t"]) < 1e-6 and r["torque_knm"] < 1e-6


def test_inclined_hoist_rotate_lower_order():
    comps, _ = ds.string_components(EQ, 2000.0)
    st = ds._stations([{"md": 0, "inc": 0}, {"md": 500, "inc": 0}, {"md": 1000, "inc": 30}])
    h, r, lo = (ds.soft_string(comps, st, 2000.0, 1.2, 0.2, 0.3, 600, m) for m in ("hoist", "rotate", "lower"))
    assert h["tension_t"] > r["tension_t"] > lo["tension_t"]
    assert r["torque_knm"] > 0


def _rows(n=300):
    rows = []
    for i in range(n):
        rows.append({"t": 1000.0 + 5 * i, "depth": 1500.0, "bit_depth": 1500.0 - (i % 50), "hookload": 80.0, "block": 10.0,
                     "torque": 12.0, "rpm": 0.0, "wob": 0.0})
    return rows


def test_model_unavailable_without_friction_factor():
    rows = _rows()
    ops = ["STATIONARY"] * len(rows)
    analysis = {"start": rows[0]["t"], "stop": rows[-1]["t"], "connections": {"items": []}, "trips": {"items": []}, "segments": []}
    recs = [{"kind": "equipment", "event_time": 0, "payload": EQ}, {"kind": "mud_check", "event_time": 0, "payload": {"mud_weight_sg": 1.2}}]
    out = ds.build(rows, ops, recs, None, {"gap_s": 30, "connection_max_offbottom_m": 40, "connection_max_s": 2700, "torque_unit": "kNm"}, analysis)
    td = out["torque_drag"]
    assert td["model"]["available"] is False and any("friction" in m for m in td["model"]["missing"])
    assert td["model_now"] is None and td["by_component"] is None and td["downhole_est"] is None


def test_no_torque_without_unit():
    rows = _rows()
    analysis = {"start": rows[0]["t"], "stop": rows[-1]["t"], "connections": {"items": []}, "trips": {"items": []}, "segments": []}
    out = ds.build(rows, ["STATIONARY"] * len(rows), [], None, {"gap_s": 30, "connection_max_offbottom_m": 40, "connection_max_s": 2700}, analysis)
    assert out["torque_drag"]["surface_torque_knm"] is None
    assert out["bha"]["condition"][3]["value"] == "No limit set"


def test_string_speed_sign():
    rows = [{"t": 1000.0 + 5 * i, "bit_depth": 1000.0 - 0.5 * 5 * i, "depth": 1200.0} for i in range(40)]  # pulling out at 0.5 m/s
    sp, _, _ = ds.kinematics(rows, {"gap_s": 30})
    assert all(abs(v - 0.5) < 1e-9 for v in sp)


if __name__ == "__main__":
    passed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
            passed += 1
    print(f"{passed} tests passed")
