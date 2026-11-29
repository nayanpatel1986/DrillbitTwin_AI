"""Synthetic cases for services/drilling_analytics.py (test fixtures only - never shown in the UI)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.drilling_analytics import (DEFAULT_CONFIG, analyse, chart_series, find_gaps,  # noqa: E402
                                         merged_config, mse_psi, smooth_labels)

T0 = 1_700_000_000.0


def sample(t, depth, bit, wob=0.0, rpm=0.0, spm=0.0, spp=0.0, flow=0.0, hookload=60.0, rop=None, tanks=(40.0, 40.0, 40.0), trip=5.0, slips=None):
    return {"t": t, "depth": depth, "bit_depth": bit, "wob": wob, "rpm": rpm, "spm": spm, "spp": spp, "flow_in": flow,
            "hookload": hookload, "rop": rop, "tank1": tanks[0], "tank2": tanks[1], "tank3": tanks[2], "trip_tank": trip,
            "slips": slips, "block": None, "torque": None}


class Rig:
    """Builds a 5 s sample stream."""

    def __init__(self, depth=1000.0, dt=5.0):
        self.t, self.depth, self.bit, self.dt, self.rows = T0, depth, depth, dt, []

    def drill(self, metres, rop_mph=30.0, rpm=120.0):
        step = rop_mph / 3600 * self.dt
        drilled = 0.0
        while drilled < metres - 1e-9:
            inc = min(step, metres - drilled)
            self.depth += inc
            self.bit = self.depth
            drilled += inc
            self.rows.append(sample(self.t, self.depth, self.bit, wob=12, rpm=rpm, spm=110, spp=2500, flow=600, rop=rop_mph))
            self.t += self.dt

    def connection(self, seconds=300, lift=10.0):
        n = int(seconds / self.dt)
        for k in range(n):
            frac = k / max(1, n - 1)
            off = lift * (1 - abs(2 * frac - 1))  # up then back down
            in_slips = 0.3 < frac < 0.7
            self.rows.append(sample(self.t, self.depth, self.depth - off, hookload=15 if in_slips else 60,
                                    slips=1 if in_slips else 0))
            self.t += self.dt

    def trip(self, direction, metres, speed_mpm=15.0, stand=28.0, slips_s=90):
        moved = 0.0
        sign = -1 if direction == "out" else 1
        while moved < metres:
            leg = min(stand, metres - moved)
            travelled = 0.0
            while travelled < leg - 1e-9:
                inc = min(speed_mpm / 60 * self.dt, leg - travelled)
                self.bit += sign * inc
                travelled += inc
                self.rows.append(sample(self.t, self.depth, self.bit))
                self.t += self.dt
            moved += leg
            for _ in range(int(slips_s / self.dt)):
                self.rows.append(sample(self.t, self.depth, self.bit, hookload=15))
                self.t += self.dt

    def idle(self, seconds):
        for _ in range(int(seconds / self.dt)):
            self.rows.append(sample(self.t, self.depth, self.bit))
            self.t += self.dt

    def gap(self, seconds):
        self.t += seconds


def run(rows, **cfg):
    config = merged_config(cfg)
    return analyse(rows, rows[0]["t"], rows[-1]["t"], config, configured=["depth", "bit_depth"], sample_s=5)


def test_connections_detected_between_stands():
    rig = Rig()
    for _ in range(4):
        rig.drill(28, rop_mph=28)
        rig.connection(300)
    rig.drill(5)
    res = run(rig.rows, connection_target_min=4)
    c = res["connections"]
    assert c["count"] == 4
    assert abs(c["median_s"] - 300) <= 15
    assert c["above_target"] == 4
    assert c["phases_available"] is False  # no slips source configured


def test_connection_phases_only_with_slips_source():
    rig = Rig()
    rig.drill(10)
    rig.connection(300)
    rig.drill(5)
    res = run(rig.rows, slips_in_codes=[1])
    item = res["connections"]["items"][0]
    assert item["phases"] is not None
    assert 100 <= item["phases"]["in_slips_s"] <= 130


def test_on_bottom_rop_excludes_connection_time():
    rig = Rig()
    for _ in range(3):
        rig.drill(28, rop_mph=28)
        rig.connection(600)
    res = run(rig.rows)
    rop = res["rop"]
    assert abs(rop["on_bottom_rop_mph"] - 28) < 1.5
    assert abs(rop["footage_m"] - 84) < 0.5
    # interval ROP over the whole period is much lower than on-bottom ROP
    hours = (rig.rows[-1]["t"] - rig.rows[0]["t"]) / 3600
    assert abs(rop["footage_m"] / hours - 24) < 1.0  # 84 m in 3.5 h


def test_depth_reset_is_excluded_and_reported():
    rig = Rig()
    rig.drill(10)
    rig.rows.append(sample(rig.t, 0.0, 0.0))  # encoder reset / bad reading
    rig.t += 5
    rig.depth = rig.bit = 1010.0
    rig.drill(10)
    res = run(rig.rows)
    assert len(res["rop"]["depth_resets"]) == 1
    assert res["rop"]["footage_m"] < 21  # the jump back up from 0 m is rejected, not counted
    assert any(e["type"] == "Depth reset" for e in res["events"])


def test_trip_out_and_in_detected_with_stands():
    rig = Rig(depth=2000)
    rig.drill(5)
    rig.idle(60)
    rig.trip("out", 28 * 10)
    rig.idle(600)
    rig.trip("in", 28 * 10)
    rig.drill(3)
    res = run(rig.rows)
    trips = res["trips"]["items"]
    dirs = [t["direction"] for t in trips]
    assert dirs == ["TRIP_OUT", "TRIP_IN"]
    out = trips[0]
    assert 9 <= out["stands"] <= 11
    assert abs(out["moving_speed_mpm"] - 15) < 2
    assert out["stationary_s"] > 0 and out["moving_s"] > 0
    assert res["connections"]["count"] == 0  # a trip is not a connection


def test_gap_is_unknown_not_drilling_and_breaks_lines():
    rig = Rig()
    rig.drill(5)
    rig.gap(600)
    rig.drill(5)
    res = run(rig.rows)
    assert any(g["duration_s"] >= 590 for g in res["quality"]["gaps"])
    totals = {t["op"]: t["duration_s"] for t in res["operation_totals"]}
    assert totals.get("NO_DATA", 0) >= 590
    s = chart_series(rig.rows, ["depth"], rig.rows[0]["t"], rig.rows[-1]["t"], 30, buckets=50)
    assert None in s["depth"]  # line is not joined across the gap


def test_valid_zero_is_not_missing():
    rig = Rig()
    rig.idle(300)  # WOB, RPM, SPM all genuinely 0.0
    res = run(rig.rows)
    tags = {t["key"]: t for t in res["quality"]["tags"]}
    assert tags["wob"]["status"] == "OK"
    assert tags["wob"]["zeros"] == tags["wob"]["samples"]
    assert tags["torque"]["status"] in ("MISSING", "NOT CONFIGURED")
    assert res["current"]["op"] == "STATIONARY"


def test_missing_bit_depth_gives_unknown_not_drilling():
    rig = Rig()
    rig.drill(5)
    for r in rig.rows:
        r["bit_depth"] = None
    res = run(rig.rows)
    assert res["current"]["op"] == "UNKNOWN"
    assert res["rop"]["on_bottom_rop_mph"] is None


def test_short_noise_is_smoothed():
    times = [T0 + 5 * i for i in range(40)]
    labels = ["DRILLING_ROTARY"] * 20 + ["CIRCULATING"] * 2 + ["DRILLING_ROTARY"] * 18
    out = smooth_labels(times, labels, 20, 30)
    assert set(out) == {"DRILLING_ROTARY"}


def test_volume_transfer_not_reported_as_gain():
    rig = Rig()
    rig.idle(300)
    # move 3 m3 from tank 1 to tank 2 - but only tank 1 is "active"
    for k in range(60):
        rig.rows.append(sample(rig.t, rig.depth, rig.bit, tanks=(40 - 0.05 * k, 40 + 0.05 * k, 40)))
        rig.t += 5
    res = run(rig.rows, active_tanks=["tank1"], volume_change_m3=1.0)
    ev = res["mud"]["events"]
    assert ev and ev[0]["status"] == "Possible transfer"


def test_mse_requires_configuration():
    entry = {"wob": 10, "rpm": 100, "torque": 10, "rop": 20}
    assert mse_psi(entry, DEFAULT_CONFIG) is None
    cfg = merged_config({"bit_diameter_in": 8.5, "torque_unit": "kNm"})
    assert mse_psi(entry, cfg) > 0


def test_find_gaps_edges():
    gaps = find_gaps([10, 20, 100], 30, 0, 140)
    assert [(g["start"], g["end"]) for g in gaps] == [(20, 100), (100, 140)]


if __name__ == "__main__":
    import inspect
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as exc:  # pragma: no cover
                failed += 1
                import traceback
                print("FAIL", name)
                traceback.print_exc()
    sys.exit(1 if failed else 0)
