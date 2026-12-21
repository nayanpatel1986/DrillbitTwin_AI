"""Phase 2 (audit 7 Dec 2026): activity classification and event detection. Synthetic data - proves the code paths,
not operational accuracy; acceptance needs replay of recorded rig data (Phase 4)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import drilling_analytics as da  # noqa: E402
from services import rig_performance as rp  # noqa: E402

DT = 0.5


def cfg(**kw):
    return da.merged_config({"slips_in_codes": [0], **kw})


def r(t, depth, bit, wob=0.0, rpm=0.0, spm=0.0, flow=0.0, spp=0.0, slips=1.0, block=10.0, hookload=80.0):
    return {"t": t, "depth": depth, "bit_depth": bit, "wob": wob, "rpm": rpm, "spm": spm, "flow_in": flow, "spp": spp,
            "slips": slips, "block": block, "hookload": hookload}


class Rig:
    """Builds a sample stream: drilling, connections, trips, circulation, idle, gaps."""

    def __init__(self, depth=1000.0):
        self.t, self.d, self.bit, self.rows = 0.0, depth, depth, []

    def add(self, seconds, **kw):
        for _ in range(int(seconds / DT)):
            self.rows.append(r(self.t, self.d, self.bit, **kw))
            self.t += DT
        return self

    def drill(self, seconds, rpm=80.0, rate=0.0005):
        for _ in range(int(seconds / DT)):
            self.d += rate * DT
            self.bit = self.d
            self.rows.append(r(self.t, self.d, self.bit, wob=8, rpm=rpm, spm=100, flow=500, spp=2000))
            self.t += DT
        return self

    def connection(self, seconds, lift=3.0, wob_in_slips=0.0):
        self.bit = self.d - lift
        self.add(20, block=12.0)
        self.add(seconds - 40, slips=0.0, wob=wob_in_slips, hookload=13.0, block=1.0)
        self.add(20, block=12.0)
        self.bit = self.d
        return self

    def trip(self, metres, speed_mps, direction):
        step = speed_mps * DT * (1 if direction == "in" else -1)
        for _ in range(int(metres / abs(step))):
            self.bit += step
            self.rows.append(r(self.t, self.d, self.bit, block=self.bit % 28))
            self.t += DT
        return self

    def gap(self, seconds):
        self.t += seconds
        return self


def run(rig, c=None, start=0.0, stop=None):
    c = c or cfg()
    stop = rig.t if stop is None else stop
    return da.analyse(rig.rows, start, stop, c, sample_s=DT)


# --------------------------------------------------------------- drilling

def test_rotary_and_slide():
    a = run(Rig().drill(300, rpm=80).drill(300, rpm=0))
    ops = {s["op"] for s in a["segments"]}
    assert {"DRILLING_ROTARY", "DRILLING_SLIDE"} <= ops


def test_missing_rpm_is_mode_unknown_not_rotary():
    rig = Rig().drill(300)
    for x in rig.rows:
        x["rpm"] = None
    a = run(rig)
    assert a["current"]["op"] == "DRILLING_UNKNOWN"
    assert a["rop"]["drilling_s"] > 250          # still counted as drilling time


# --------------------------------------------------------------- connections

def test_normal_connection_counted_once():
    a = run(Rig().drill(600).connection(240).drill(600))
    assert a["connections"]["count"] == 1
    assert 230 <= a["connections"]["items"][0]["duration_s"] <= 260


def test_connection_in_progress_is_provisional():
    a = run(Rig().drill(600).connection(240).add(60, slips=0.0))   # ... still off bottom at the end of the data
    assert a["current"]["op"] == "CONNECTION" and a["current"].get("provisional") is True
    assert "in progress" in a["current"]["label"]
    assert a["connections"]["count"] == 0                     # not counted until drilling resumes


def test_false_wob_in_slips_near_bottom_is_not_drilling():
    rig = Rig().drill(600)
    rig.bit = rig.d - 0.3                                     # within the on-bottom distance
    rig.add(180, slips=0.0, wob=60.0, spm=100, flow=500, spp=1500, hookload=13.0)
    rig.bit = rig.d
    a = run(rig.drill(300))
    assert a["connections"]["count"] == 1
    assert a["rop"]["drilling_s"] < 600 + 300 + 30            # the 3 min in slips is not drilling time


def test_leading_bottoms_up_split_from_connection():
    rig = Rig().drill(600)
    rig.bit = rig.d - 2
    rig.add(400, spm=100, flow=500, spp=1500)                 # circulating off bottom > split time
    a = run(rig.connection(200).drill(300))
    assert a["connections"]["count"] == 1
    assert a["connections"]["items"][0]["duration_s"] < 300


def test_gap_inside_connection_not_counted():
    rig = Rig().drill(600)
    rig.bit = rig.d - 3
    rig.add(60).gap(300).add(60)
    rig.bit = rig.d
    a = run(rig.drill(300))
    assert a["connections"]["count"] == 0
    assert any(g["duration_s"] >= 290 for g in a["quality"]["gaps"])


# --------------------------------------------------------------- trips

def test_trip_out_and_in():
    rig = Rig().drill(300)
    rig.trip(300, 0.5, "out").add(300).trip(300, 0.5, "in")
    a = run(rig)
    dirs = [t["direction"] for t in a["trips"]["items"]]
    assert dirs == ["TRIP_OUT", "TRIP_IN"]


def test_slow_trip_near_threshold_does_not_flicker():
    rig = Rig().drill(120)
    rig.bit -= 70
    speeds = [0.042, 0.038, 0.044, 0.036] * 60                 # 2.2 - 2.6 m/min, around the old single 3 m/min line
    for i, v in enumerate(speeds):
        for _ in range(4):
            rig.bit -= v * 1.5 * DT
            rig.rows.append(r(rig.t, rig.d, rig.bit, block=rig.bit % 28))
            rig.t += DT
    prim = da.primitive_states(rig.rows, cfg())
    flips = sum(1 for a_, b_ in zip(prim, prim[1:]) if a_["moving"] != b_["moving"] and a_["moving"] is not None and b_["moving"] is not None)
    assert flips <= 4


# --------------------------------------------------------------- circulation, idle

def test_circulating_off_bottom():
    rig = Rig().drill(120)
    rig.bit = rig.d - 10
    a = run(rig.add(600, spm=100, flow=500, spp=1500))
    assert a["current"]["op"] == "CIRCULATING"


def test_idle_is_stationary_never_npt():
    rig = Rig().drill(120)
    rig.bit = rig.d - 200
    a = run(rig.add(3600))
    assert a["current"]["op"] == "STATIONARY"
    perf = rp.build(a["_rows"], a["_ops"], a, [], a["config"], (0, rig.t, "w"), (0, rig.t, "w"), rig.t)
    assert perf["kpi"]["npt_s"] == 0


# --------------------------------------------------------------- disconnection, restart, consistency

def test_single_missing_reading_keeps_state():
    rig = Rig().drill(300)
    for x in rig.rows[100:600:7]:
        x["spm"] = x["flow_in"] = x["spp"] = None
    prim = da.primitive_states(rig.rows, cfg())
    assert all(p["state"] == "DRILLING_ROTARY" for p in prim[60:])


def test_restart_gap_first_episode_after_gap():
    rig = Rig().gap(1800).drill(600)                           # app started, historian empty for 30 min
    a = run(rig, start=0.0)
    assert a["segments"][0]["start"] >= 1800
    assert any(o["op"] == "NO_DATA" for o in a["operation_totals"])


def test_same_hour_same_result_with_lookback():
    rig = Rig()
    for _ in range(6):
        rig.drill(500).connection(240)
    rig.drill(500)
    full = da.analyse(rig.rows, 0, rig.t, cfg(), sample_s=DT)            # whole record, e.g. a 24 h page
    t_full = [x["t"] for x in full["_rows"]]
    k = next(i for i, x in enumerate(full["_ops"]) if x == "CONNECTION")
    start = t_full[k + 100]                                              # a window that opens in the middle of a connection
    win = da.analyse(rig.rows, start, rig.t, cfg(classify_lookback_s=2700), sample_s=DT)
    i0 = t_full.index(win["_rows"][0]["t"])
    assert win["_ops"] == full["_ops"][i0:]                              # same labels as the long page
    assert win["_ops"][0] == "CONNECTION"
    # a connection is counted in the window where it starts
    assert win["connections"]["count"] == sum(1 for c_ in full["connections"]["items"] if c_["start"] >= start)


def test_frozen_bit_depth_ignored():
    rig = Rig().drill(120)
    for i in range(1200):                                      # 10 min: block travels, bit depth reading stuck, out of slips
        rig.rows.append(r(rig.t, rig.d, rig.d - 20, block=(i * 0.05) % 28))
        rig.t += DT
    a = run(rig)
    assert any(c_["key"] == "bit_depth_frozen" for c_ in a["quality"]["checks"])


def test_rig_efficiency_needs_classified_time():
    rig = Rig().drill(600)
    for x in rig.rows:
        x["depth"] = None                                      # nothing can be classified
    a = run(rig)
    perf = rp.build(a["_rows"], a["_ops"], a, [], a["config"], (0, rig.t, "w"), (0, rig.t, "w"), rig.t)
    assert perf["kpi"]["rig_efficiency_pct"] is None and "Insufficient data" in perf["kpi"]["efficiency_note"]
