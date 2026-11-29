"""DEMO MODE data source - SIMULATED DATA ONLY.

Generates internally consistent rig signals for a separate simulated well. Samples are
computed on request from a deterministic schedule (fixed seed + demo epoch); nothing is
written to the telemetry database, alarms or operational records. The samples go through
exactly the same analytics code as real historian data.
"""
from __future__ import annotations

import bisect
import math
import random
import threading
from typing import Any, Dict, List, Optional, Tuple

DEMO_WELL_REF = "demo:SAMPLE-WELL-01"
DEMO_WELL_NAME = "SAMPLE-WELL-01 (demo, simulated)"
SAMPLE_S = 5.0
STAND_M = 28.5
CASING_MD = 1800.0   # intermediate casing point of the DEMO SAMPLE programme
TD_MD = 3000.0
BLOCK_WEIGHT_T = 12.0
ACTIVE_TANKS = ("tank1", "tank2")
PADDLE_FULL_GPM = 1600.0   # SAMPLE paddle calibration span (demo only)


def _noise(t: float, k: int) -> float:
    """Deterministic pseudo-noise in [-1, 1]."""
    x = math.sin(t * 12.9898 + k * 78.233) * 43758.5453
    return 2.0 * (x - math.floor(x)) - 1.0


def string_weight(bit: float) -> float:
    return 30.0 + 0.035 * max(0.0, bit)


class Seg:
    __slots__ = ("kind", "t0", "t1", "d0", "d1", "b0", "b1", "p", "tanks0", "dtanks")

    def __init__(self, kind, t0, t1, d0, d1, b0, b1, p=None, tanks0=None, dtanks=None):
        self.kind, self.t0, self.t1, self.d0, self.d1, self.b0, self.b1 = kind, t0, t1, d0, d1, b0, b1
        self.p = p or {}
        self.tanks0 = tanks0 or {}
        self.dtanks = dtanks or {}


DEMO_NPT_CAUSES = [("Equipment repair - rig", "Mud pump 2 repair"), ("Equipment repair - rig", "Top drive service"),
                   ("Waiting on materials", "Waiting on mud materials"), ("Waiting on weather", "High wind, pipe handling suspended")]


class DemoSchedule:
    """Deterministic activity schedule starting at the demo epoch."""

    def __init__(self, epoch: float, start_depth: float = 500.0):
        self.epoch = epoch
        self.rng = random.Random(20231123)
        self.segs: List[Seg] = []
        self.starts: List[float] = []
        self.gaps: List[Tuple[float, float]] = []
        self.resets: List[float] = []
        self.annotations: List[Dict[str, Any]] = []
        self.t = epoch
        self.depth = start_depth
        self.tanks = {"tank1": 42.0, "tank2": 40.0, "tank3": 55.0, "trip_tank": 4.0}
        self.stand = 0
        self.bit_run = 1
        self.cased = False
        self.cased_time: Optional[float] = None
        self.next_gap = epoch + 6 * 3600
        self.next_reset = epoch + 14 * 3600
        self.next_gain = epoch + 20 * 3600
        self.next_anom = epoch + 9 * 3600
        self.lock = threading.Lock()
        self.annotations.append({"kind": "equipment", "t": epoch, "md": start_depth, "bit_run": 1, "bit_size_in": 12.25,
                                 "bit_type": "PDC", "serial": "SIM-1001", "manufacturer": "SIM-BITCO (simulated)", "iadc_code": "M323", "pumps": "2 x A1400PT, 6 1/2\" liners (simulated)"})

    # ---------------------------------------------------------------- building
    def _add(self, kind, dur, d1=None, b0=None, b1=None, p=None, dtanks=None):
        d0 = self.depth
        d1 = d0 if d1 is None else d1
        seg = Seg(kind, self.t, self.t + dur, d0, d1, d0 if b0 is None else b0, d1 if b1 is None else b1, p, dict(self.tanks), dtanks or {})
        self.segs.append(seg)
        self.starts.append(seg.t0)
        for k, v in seg.dtanks.items():
            self.tanks[k] = self.tanks[k] + v
        self.t = seg.t1
        self.depth = d1
        return seg

    def _drill_stand(self):
        r = self.rng
        slide = r.random() < 0.12
        big = self.depth < CASING_MD
        base = 20 if big else 15
        rop = max(5.0, (base + 6 * math.sin(self.depth / 140.0) + r.uniform(-4, 4)) * (0.7 if slide else 1.0))
        # per-stand driller set points (separate RNG so the schedule sequence is unchanged); ROP responds to WOB and RPM
        pr = random.Random(int(self.depth * 10) + 7)
        wob_set, rpm_set = (7.5 if slide else pr.uniform(9.0, 13.5)), pr.uniform(80.0, 115.0)
        spm_set = pr.uniform(66.0, 76.0) if big else pr.uniform(50.0, 60.0)
        if not slide:
            rop = max(5.0, rop * (wob_set / 11.0) ** 0.6 * (rpm_set / 95.0) ** 0.4)
        left = min(STAND_M, (CASING_MD if big else TD_MD) - self.depth)
        vol = 0.076 if big else 0.0366
        gain_here = self.t >= self.next_gain
        while left > 1e-6:
            piece = left if not gain_here else min(left, STAND_M / 3)
            dur = piece / rop * 3600
            hole = vol * piece  # m3 of new hole taken from the active system
            dt = {"tank1": -hole / 2, "tank2": -hole / 2}
            p = {"rop": rop, "slide": slide, "wob": wob_set, "rpm": rpm_set, "spm": spm_set}
            if self.t >= self.next_anom and not gain_here and not slide:
                # simulated pack-off-like episode: torque and SPP rise for ~15 min, then recover
                p["anom"] = "packoff"
                piece = min(piece, rop * 900 / 3600)
                dur = piece / rop * 3600
                hole = vol * piece
                dt = {"tank1": -hole / 2, "tank2": -hole / 2}
                self.next_anom = self.t + self.rng.uniform(7, 11) * 3600
            if gain_here and piece < STAND_M:
                # simulated surface-volume increase (indicator only): +1.6 m3 over ~10 min
                dur = 600.0
                piece = rop * dur / 3600
                dt = {"tank1": 0.8 - vol / 2 * piece, "tank2": 0.8 - vol / 2 * piece}
                p["gain"] = True
                self.annotations.append({"kind": "event", "t": self.t, "md": self.depth, "duration_s": dur,
                                         "category": "Observation", "text": "Simulated pit-volume increase while drilling (flow check performed, static)."})
                gain_here = False
                self.next_gain = self.t + self.rng.uniform(26, 34) * 3600
            self._add("DRILL", dur, d1=self.depth + piece, p=p, dtanks=dt)
            left -= piece
        self.stand += 1

    def _connection(self):
        dur = self.rng.uniform(240, 560)
        dt = {}
        if self.tanks["tank1"] + self.tanks["tank2"] < 70 and self.tanks["tank3"] >= 10:
            dt = {"tank1": 3.0, "tank2": 3.0, "tank3": -6.0}  # transfer from reserve into the active system during the connection
            self.annotations.append({"kind": "event", "t": self.t, "md": self.depth, "duration_s": dur,
                                     "category": "Tank transfer", "text": "Transfer 6 m3 from Tank 3 (reserve) to Tanks 1 and 2 (active)."})
        if self.tanks["tank3"] < 25:
            self.tanks["tank3"] += 30.0
            self.annotations.append({"kind": "event", "t": self.t, "md": self.depth, "duration_s": 0,
                                     "category": "Tank transfer", "text": "Simulated: 30 m3 new mud built in Tank 3 (reserve)."})
        self._add("CONN", dur, p={"lift": self.rng.uniform(6, 12)}, dtanks=dt)
        if self.stand % 3 == 0:
            self.annotations.append({"kind": "survey", "t": self.t - dur / 2, "md": self.depth - 12,
                                     "inc": round(max(0.0, plan_inc(self.depth - 12) + self.rng.uniform(-0.4, 0.4)), 2), "azi": round(200 + self.rng.uniform(-1.5, 1.5), 1),
                                     "north_ref": "Grid", "source": "MWD (SIMULATED)", "revision": "1", "tool": "SIM-MWD"})

    def _circulate(self, minutes):
        dur = minutes * 60
        dt = {}
        if self.tanks["tank3"] < 25:
            # new mud built in the reserve tank (not part of the active system)
            self.tanks["tank3"] += 30.0
            self.annotations.append({"kind": "event", "t": self.t, "md": self.depth, "duration_s": 0,
                                     "category": "Tank transfer", "text": "Simulated: 30 m3 new mud built in Tank 3 (reserve)."})
        if self.tanks["tank1"] + self.tanks["tank2"] < 72:
            dt = {"tank1": 2.0, "tank2": 2.0, "tank3": -4.0}  # transfer from reserve into the active system
            self.annotations.append({"kind": "event", "t": self.t, "md": self.depth, "duration_s": dur,
                                     "category": "Tank transfer", "text": "Transfer 4 m3 from Tank 3 (reserve) to Tanks 1 and 2 (active)."})
        self._add("CIRC", dur, b0=self.depth - 3, b1=self.depth - 3, dtanks=dt)

    def _trip(self, direction, stands):
        """Trip out ``stands`` stands, or trip in to one stand above bottom (the last stand is reamed down)."""
        r = self.rng
        for i in range(stands if direction == "out" else stands - 1):
            v = (r.uniform(27, 31) if r.random() < 0.06 else r.uniform(12, 18)) / 60.0
            move = STAND_M / v
            bit0 = self.depth - (i * STAND_M if direction == "out" else (stands - i) * STAND_M)
            bit1 = bit0 - STAND_M if direction == "out" else bit0 + STAND_M
            fill = math.pi / 4 * (5.0 ** 2 - 4.276 ** 2) * 0.0254 ** 2 * STAND_M  # open-end steel displacement of the simulated 5" DP
            if direction == "out" and self.tanks["trip_tank"] < 1.5:
                # refill the trip tank from the reserve (outside the active system)
                self.tanks["trip_tank"] += 3.0
                self.tanks["tank3"] -= 3.0
            self._add("TRIP_MOVE", move, b0=bit0, b1=bit1, p={"dir": direction},
                      dtanks={"trip_tank": -fill if direction == "out" else fill})
            self._add("TRIP_SLIPS", r.uniform(70, 150), b0=bit1, b1=bit1, p={"dir": direction})

    def _pull_out_record(self):
        """SIMULATED IADC dull grade recorded at pull-out of the current bit (same bit run / serial)."""
        r = random.Random(int(self.t))
        inner, outer = r.randint(1, 3), r.randint(1, 4)
        reason = "CP" if self.depth >= CASING_MD - 1 and not self.cased_time else "PR"
        self.annotations.append({"kind": "equipment", "t": self.t, "md": self.depth, "bit_run": self.bit_run, "serial": f"SIM-{1000 + self.bit_run}",
                                 "dull_grade": f"{inner}-{outer}-{r.choice(['WT', 'CT', 'BT'])}-{r.choice(['S', 'G', 'A'])}-X-I-{r.choice(['NO', 'WT', 'CT'])}-{reason}"})

    def _casing_point(self):
        """Simulated end of the 12 1/4\" section: circulate, pull out, run and cement casing, run in with 8 1/2\" bit."""
        self.cased = True
        self._circulate(60)
        stands = int(self.depth // STAND_M)
        self._trip("out", stands)
        self._pull_out_record()
        self._add("IDLE_BHA", 30 * 3600, b0=self.depth - stands * STAND_M, b1=self.depth - stands * STAND_M)
        self.annotations.append({"kind": "event", "t": self.segs[-1].t0, "md": self.depth, "duration_s": 30 * 3600,
                                 "category": "Operation", "text": "Intermediate casing run and cemented at 1800 m (simulated)."})
        self.bit_run += 1
        self.cased_time = self.t
        self.annotations.append({"kind": "equipment", "t": self.t, "md": self.depth, "bit_run": self.bit_run, "bit_size_in": 8.5,
                                 "bit_type": "PDC", "serial": f"SIM-{1000 + self.bit_run}", "manufacturer": "SIM-BITCO (simulated)", "iadc_code": "M423", "pumps": "2 x A1400PT, 6\" liners (simulated)"})
        self._trip("in", stands)
        self._add("REAM", STAND_M / (3.0 / 60), b0=self.depth - STAND_M, b1=self.depth)

    def _idle(self, minutes, cause):
        """Simulated NPT with a crew-style record: (reason category, description)."""
        reason, text = cause
        off = 5.0
        self._add("IDLE", minutes * 60, b0=self.depth - off, b1=self.depth - off)
        self.annotations.append({"kind": "event", "t": self.segs[-1].t0, "md": self.depth, "duration_s": minutes * 60,
                                 "category": "NPT", "reason": reason, "text": f"{text} (simulated)."})

    def extend_to(self, t_end: float):
        with self.lock:
            while self.t < t_end + 3600:
                if self.depth >= TD_MD - 1:
                    self._add("IDLE_TD", 6 * 3600, b0=self.depth - 30, b1=self.depth - 30)
                    continue
                self._drill_stand()
                if abs(self.depth - CASING_MD) < 1e-6 and not self.cased:
                    self._casing_point()
                    continue
                if self.stand % 24 == 0:
                    self._circulate(self.rng.uniform(25, 40))
                    n = self.rng.randint(10, 16)
                    self._trip("out", n)   # wiper trip (same bit - a bit change needs a full trip and a bit record)
                    self._add("IDLE_BHA", self.rng.uniform(30, 70) * 60, b0=self.depth - n * STAND_M, b1=self.depth - n * STAND_M)
                    self._trip("in", n)
                    self._add("REAM", STAND_M / (3.0 / 60), b0=self.depth - STAND_M, b1=self.depth)
                elif self.stand % 7 == 0:
                    self._circulate(self.rng.uniform(15, 30))
                    self._connection()
                elif self.stand % 17 == 0:
                    self._idle(self.rng.uniform(40, 80), self.rng.choice(DEMO_NPT_CAUSES))
                    self._connection()
                else:
                    self._connection()
                if self.t > self.next_gap:
                    g0 = self.t - self.rng.uniform(0, 1800)
                    self.gaps.append((g0, g0 + self.rng.uniform(600, 2400)))
                    self.next_gap = self.t + self.rng.uniform(8, 12) * 3600
                if self.t > self.next_reset:
                    self.resets.append(round(self.t / SAMPLE_S) * SAMPLE_S - 2 * SAMPLE_S)
                    self.next_reset = self.t + self.rng.uniform(18, 26) * 3600
            self.starts = [s.t0 for s in self.segs]

    def cased_at(self, t: float) -> bool:
        """True once the simulated 8 1/2" bit run has started (intermediate casing set)."""
        return self.cased_time is not None and t >= self.cased_time

    # ---------------------------------------------------------------- sampling
    def sample(self, t: float) -> Optional[Dict[str, Any]]:
        i = bisect.bisect_right(self.starts, t) - 1
        if i < 0:
            return None
        s = self.segs[i]
        f = 0.0 if s.t1 <= s.t0 else min(1.0, max(0.0, (t - s.t0) / (s.t1 - s.t0)))
        n = lambda k, a: a * _noise(t, k)  # noqa: E731
        depth = s.d0 + (s.d1 - s.d0) * f
        bit = s.b0 + (s.b1 - s.b0) * f
        row = {"t": t, "depth": depth, "bit_depth": bit, "wob": 0.0, "rpm": 0.0, "torque": 1.2 + n(1, 0.3), "spm1": 0.0, "spm2": 0.0,
               "spp": 0.0, "flow_in": 0.0, "flow_out_pct": 0.0, "rop": 0.0, "slips": 0.0, "activity": None, "gain_loss": None}
        pumping = rotating = False
        k = s.kind
        if k == "DRILL":
            slide = s.p.get("slide")
            row.update(wob=s.p.get("wob", 7.5 if slide else 11.0) + n(2, 0.8), rop=max(0.0, s.p["rop"] * (1 + n(3, 0.12))))
            rotating = not slide
            pumping = True
            row["torque"] = 2.5 + n(4, 0.4)  # sliding (rotating torque from the model below)
            row["block"] = 29.5 - (depth - s.d0)
        elif k == "CONN":
            lift = s.p["lift"]
            if f < 0.02:
                bit = depth - 2.0 * f / 0.02
                pumping = rotating = True
                block = 1.0 + 2.0 * f / 0.02
            elif f < 0.08:  # rotating off bottom (free rotating weight / off-bottom torque)
                bit = depth - 2.0
                pumping = rotating = True
                block = 3.0
            elif f < 0.25:
                g = (f - 0.08) / 0.17
                bit = depth - 2.0 - (lift - 2.0) * g
                pumping = f < 0.18
                block = 3.0 + (lift - 2.0) * g
            elif f < 0.75:
                bit = depth - lift
                row["slips"] = 1.0
                block = 1.0 + lift + (29.5 - 1.0 - lift) * (f - 0.25) / 0.5
            else:
                bit = depth - lift * (1 - (f - 0.75) / 0.25)
                pumping = f > 0.85
                block = 29.5 - lift * (f - 0.75) / 0.25
            row["bit_depth"] = bit
            row["block"] = block
        elif k == "CIRC":
            pumping = rotating = True
            row["block"] = 4.5
        elif k == "REAM":
            pumping = rotating = True
            row["block"] = 29.5 - STAND_M * f
        elif k == "TRIP_MOVE":
            row["block"] = 1.0 + 28.5 * f if s.p["dir"] == "out" else 29.5 - 28.5 * f
        elif k == "TRIP_SLIPS":
            row["slips"] = 1.0
            row["block"] = 29.5 - 28.5 * f if s.p["dir"] == "out" else 1.0 + 28.5 * f
        else:  # IDLE, IDLE_BHA, IDLE_TD
            row["block"] = 10.0
        if pumping:
            big = s.d0 < CASING_MD
            base_spm = s.p.get("spm", 72 if big else 55) if k == "DRILL" else (72 if big else 55)
            row.update(spm1=base_spm + n(5, 1.5), spm2=base_spm + n(6, 1.5))
            row["flow_in"] = (row["spm1"] + row["spm2"]) * 5.2
            row["spp"] = _sim_spp(row["flow_in"], max(bit, 1.0), depth, big) + n(7, 35)
            # paddle reading consistent with the SAMPLE calibration (0 % = 0, 100 % = 1600 gpm) plus noise; +6 points during gain episodes
            row["flow_out_pct"] = 100.0 * row["flow_in"] / PADDLE_FULL_GPM + n(8, 1.5) + (6 if s.p.get("gain") else 0)
        if rotating:
            row["rpm"] = (s.p.get("rpm", 95) if k == "DRILL" else 60) + n(9, 3)
        row["spm"] = row["spm1"] + row["spm2"]
        in_slips = row["slips"] == 1.0
        big = s.d0 < CASING_MD or (k not in ("DRILL", "CONN", "CIRC", "REAM") and row["bit_depth"] < CASING_MD and not self.cased_at(t))
        # string motion -> model mode
        if k == "DRILL":
            mode = "lower" if s.p.get("slide") else "rotate"
        elif k == "CONN":
            mode = "rotate" if f < 0.08 else "hoist" if f < 0.25 else "lower"
        elif k == "TRIP_MOVE":
            mode = "hoist" if s.p["dir"] == "out" else "lower"
        else:
            mode = "rotate"
        tension, string_tq = _sim_td(big, row["bit_depth"], mode, row["wob"])
        row["hookload"] = (BLOCK_WEIGHT_T if in_slips else BLOCK_WEIGHT_T + tension) + n(10, 0.6)
        if rotating:
            bit_tq = (0.8 + (0.32 if big else 0.22) * row["wob"]) if k == "DRILL" else (1.0 if k == "REAM" else 0.0)
            row["torque"] = string_tq + bit_tq + n(4, 0.9)
        if k == "DRILL" and s.p.get("anom") == "packoff":
            ramp = min(1.0, f * 3) if f < 0.8 else max(0.0, (1 - f) * 5)
            row["torque"] = row["torque"] * (1 + 0.35 * ramp)
            row["spp"] = row["spp"] + 280.0 * ramp
        for tank in ("tank1", "tank2", "tank3", "trip_tank"):
            row[tank] = s.tanks0.get(tank, 0.0) + s.dtanks.get(tank, 0.0) * f + n(11 + len(tank), 0.04)
        if k == "CONN":
            # SIMULATED pump-off flowback: returns drain back to the active pit after the pumps stop and are taken back on restart
            dur = s.t1 - s.t0
            big_v = int(s.d0 / STAND_M) % 23 == 0      # occasional larger flowback so the comparison has something to show
            v = (0.18 + 0.00012 * s.d0) * (2.2 if big_v else 1.0) * (1 + 0.1 * _noise(s.t0, 21))
            q0 = 100.0 * (2 * (72 if s.d0 < CASING_MD else 55) * 5.2) / PADDLE_FULL_GPM
            if 0.18 <= f < 0.85:
                tau = (f - 0.18) * dur
                row["tank1"] += v * (1 - math.exp(-tau / 70.0))
                row["flow_out_pct"] = max(0.0, q0 * math.exp(-tau / 20.0) * (1.6 if big_v else 1.0) + n(8, 0.8))
            elif f >= 0.85:
                fb_end = v * (1 - math.exp(-0.67 * dur / 70.0))
                row["tank1"] += fb_end * math.exp(-((f - 0.85) * dur) / 15.0)
        row["total_vol"] = row["tank1"] + row["tank2"] + row["tank3"]
        return row


# same trajectory as the sample programme deviation plan (KOP 800 m, 12 deg at 1000 m)
def plan_inc(md: float) -> float:
    """Inclination (deg) of the sample trajectory: vertical to 800 m, build to 12 deg at 1000 m."""
    return 0.0 if md <= 800 else 12.0 * min(1.0, (md - 800) / 200.0)


SIM_STATIONS = [{"md": 0.0, "inc": 0.0, "azi": 200.0}, {"md": 800.0, "inc": 0.0, "azi": 200.0}, {"md": 1000.0, "inc": 12.0, "azi": 200.0}]
SIM_MW = {True: 1.18, False: 1.35}
SIM_FF = (0.20, 0.25)   # cased, open hole (SAMPLE values)
_td_cache: Dict[Tuple, Tuple[float, float]] = {}


def _sim_td(big: bool, bit_md: float, mode: str, wob: float) -> Tuple[float, float]:
    """Simulated string tension (t, excl. block) and string torque (kNm) from the same soft-string model."""
    from services import drillstring as ds
    key = (big, round(max(bit_md, 0.0) / 10.0), mode, round(wob or 0.0))
    hit = _td_cache.get(key)
    if hit is None:
        size = 12.25 if big else 8.5
        md = key[1] * 10.0
        comps = ds.string_components({**SAMPLE_STRING[size], "bit_size_in": size}, md)[0]
        res = ds.soft_string(comps, ds._stations(SIM_STATIONS), md, SIM_MW[big], SIM_FF[0], SIM_FF[1], 300.0 if big else CASING_MD, mode, wob_t=key[3])
        hit = (res["tension_t"], ds.soft_string(comps, ds._stations(SIM_STATIONS), md, SIM_MW[big], SIM_FF[0], SIM_FF[1],
                                                300.0 if big else CASING_MD, "rotate", wob_t=key[3])["torque_knm"])
        if len(_td_cache) > 20000:
            _td_cache.clear()
        _td_cache[key] = hit
    return hit


def _sim_spp(q, bit_md, hole_md, big):
    """Simulated SPP consistent with the sample hydraulics inputs (+ ~100 psi surface losses)."""
    from services import hydraulics as hy
    st = {"md": bit_md, "q_gpm": q, "hole_in": 12.25 if big else 8.5, "tvd_m": bit_md,
          "casing_id_in": 12.415 if big else 8.681, "casing_shoe_md": 300.0 if big else CASING_MD,
          "mud": {"mud_weight_sg": 1.18 if big else 1.34, "pv_cp": 15, "yp_lb100ft2": 20 if big else 34},
          "string": SAMPLE_STRING[12.25 if big else 8.5]}
    res = hy.compute(st)
    return (res.get("model_spp_psi") or 0.0) + 100.0


_schedules: Dict[float, DemoSchedule] = {}
_lock = threading.Lock()


def schedule(epoch: float) -> DemoSchedule:
    with _lock:
        sch = _schedules.get(epoch)
        if sch is None:
            _schedules.clear()
            sch = _schedules[epoch] = DemoSchedule(epoch)
        return sch


def demo_rows(epoch: float, start: float, stop: float, bucket_s: float = SAMPLE_S):
    """Rows for [start, stop] at `bucket_s` resolution (gaps omitted). Returns (rows, sample_s)."""
    sch = schedule(epoch)
    sch.extend_to(stop)
    step = max(SAMPLE_S, bucket_s)
    t = math.ceil(max(start, epoch) / step) * step
    rows = []
    gaps = sch.gaps
    resets = set(sch.resets)
    gi = 0
    while t <= stop:
        while gi < len(gaps) and gaps[gi][1] < t:
            gi += 1
        if gi < len(gaps) and gaps[gi][0] <= t <= gaps[gi][1]:
            t += step
            continue
        row = sch.sample(t)
        if row is not None:
            if step == SAMPLE_S and t in resets:
                row["depth"] = 0.0
                row["bit_depth"] = 0.0
            rows.append(row)
        t += step
    return rows, step


def demo_annotations(epoch: float, start: float, stop: float) -> List[Dict[str, Any]]:
    sch = schedule(epoch)
    sch.extend_to(stop)
    out = []
    for a in sch.annotations:
        if start <= a["t"] <= stop:
            if a["kind"] == "equipment":
                a = {**a, **SAMPLE_STRING.get(a.get("bit_size_in"), {}), **SAMPLE_PUMPS}
            out.append(a)
    return out


def demo_mud_checks(epoch: float, start: float, stop: float) -> List[Dict[str, Any]]:
    """Simulated manual mud checks every 6 h (12 1/4" section style properties)."""
    out = []
    sch = schedule(epoch)
    sch.extend_to(stop)
    t = math.ceil(max(start, epoch) / 21600) * 21600
    while t <= stop:
        r = random.Random(int(t))
        md = sch.sample(t)["depth"]
        if md < CASING_MD:
            check = {"mud_weight_sg": round(r.uniform(1.12, 1.24), 2), "funnel_viscosity_s": round(r.uniform(44, 52)),
                     "fluid_loss_ml": round(r.uniform(6.0, 8.5), 1), "yp_lb100ft2": round(r.uniform(14, 26)), "gel_0_3": round(r.uniform(4, 11)),
                     "gel_10_30": round(r.uniform(13, 26)), "ph": round(r.uniform(8.9, 9.6), 1)}
        else:
            check = {"mud_weight_sg": round(r.uniform(1.28, 1.41), 2), "funnel_viscosity_s": round(r.uniform(50, 61)),
                     "fluid_loss_ml": round(r.uniform(3.8, 6.2), 1), "yp_lb100ft2": round(r.uniform(27, 41)), "gel_0_3": round(r.uniform(7, 13)),
                     "gel_10_30": round(r.uniform(14, 21)), "ph": round(r.uniform(7.9, 8.6), 1)}
        pv = round(r.uniform(12, 20))
        t600, t300 = 2 * pv + check["yp_lb100ft2"], pv + check["yp_lb100ft2"]
        t3 = round(0.8 * check["gel_0_3"], 1)
        fann = {"fann_600": t600, "fann_300": t300, "fann_200": round(t3 + (t300 - t3) * (200 / 300) ** 0.62, 1),
                "fann_100": round(t3 + (t300 - t3) * (100 / 300) ** 0.62, 1), "fann_6": round(t3 + 1.5, 1), "fann_3": t3}
        out.append({"t": t, "md": round(md, 1), "pv_cp": pv, **check, **fann, "temperature_c": round(r.uniform(45, 58), 1),
                    "sample_location": "flowline (SIMULATED)", "fluid_system": "WBM KCl-polymer (SIMULATED)" if md < CASING_MD else "WBM HPWBM (SIMULATED)",
                    "quality": "accepted"})
        t += 21600
    return out


DEMO_CONFIG = {
    "slips_in_codes": [1],
    "torque_unit": "kNm",
    # bit diameter for MSE comes from the simulated bit records (12 1/4" then 8 1/2")
    "connection_target_min": 6.0,
    "active_tanks": list(ACTIVE_TANKS),
    "targets": {"target_rop": 25.0},
    # SAMPLE hole-cleaning inputs and limits for demonstration only
    "cuttings_ds_in": 0.25, "cuttings_sg": 2.6,
    "frac_margin_min_sg": 0.05, "overbalance_min_sg": 0.03, "spp_change_max_pct": 10.0,
    "torque_change_max_pct": 15.0, "drag_max_t": 15.0, "cuttings_max_pct": 4.0, "av_min_mps": 0.6,
    # SAMPLE drillstring limits and torque & drag inputs (demo only)
    "torque_limit_knm": 30.0, "trip_speed_limit_mps": 0.55, "trip_speed_target_mps": 0.30, "trip_rate_target_mph": 480.0,
    # SAMPLE predictive inputs (demo only): limits and cost assumptions for scenario arithmetic
    "health_expected_interval_s": 1.0,
    "hookload_limit_t": 250.0, "spp_limit_psi": 3500.0, "cost_per_day": 45000.0, "cost_currency": "USD (sample)", "fuel_l_per_day": 18000.0,
    "ff_cased": SIM_FF[0], "ff_open": SIM_FF[1], "block_weight_t": BLOCK_WEIGHT_T,
    # SAMPLE wellbore-intelligence inputs (demo only): paddle calibration, section targets, risk matrix method
    "trip_pipe_fill": "open", "trip_dev_watch_m3": 0.3, "trip_dev_alert_m3": 0.8, "trip_tank_step_m3": 0.5,
    "flow_out_cal": [[0.0, 0.0], [100.0, PADDLE_FULL_GPM]], "flow_out_cal_ref": "SAMPLE paddle calibration (simulated)",
    "flow_balance_tol_pct": 8.0,
    "section_targets": {"12.25": {"av_min_mps": 0.45, "cuttings_max_pct": 4.0, "overbalance_min_sg": 0.03, "frac_margin_min_sg": 0.05},
                        "8.5": {"av_min_mps": 0.75, "cuttings_max_pct": 3.0, "overbalance_min_sg": 0.04, "frac_margin_min_sg": 0.06}},
    # SAMPLE dysfunction thresholds and DOC limits (demo only - not approved values)
    "ssi_watch": 0.3, "ssi_alert": 0.6, "tqosc_watch": 10.0, "tqosc_alert": 20.0, "vib_watch": 0.3, "vib_alert": 0.5,
    "surge_watch": 0.05, "surge_alert": 0.10, "flowinst_watch": 3.0, "flowinst_alert": 6.0, "doc_min_mmrev": 1.0, "doc_max_mmrev": 8.0,
    "optimization_goal": "Maximize ROP within approved envelope",
    "risk_matrix": {"likelihood_bands": [25.0, 50.0, 75.0], "consequence": {"loss": "High", "influx": "Critical", "packoff": "Moderate", "stuck": "High"},
                    "reference": "SAMPLE risk matrix (simulated) - not an approved method"},
}

SAMPLE_STRING = {
    12.25: {"dp_od_in": 5.0, "dp_id_in": 4.276, "dc_od_in": 8.0, "dc_id_in": 2.8125, "bha_length_m": 132.0, "tfa_in2": 0.75,
            "bha": "12 1/4 PDC + 8 in motor + stabilizer + MWD + 8 in DC + 5 in HWDP (sample)",
            "components": [
                {"name": "Bit 12 1/4\" PDC", "kind": "bit", "od_in": 12.25, "length_m": 0.4, "weight_kgpm": 300.0},
                {"name": "Mud motor 8\"", "kind": "bha", "od_in": 8.0, "length_m": 9.0, "weight_kgpm": 230.0},
                {"name": "Stabilizer 12 1/8\"", "kind": "bha", "od_in": 8.0, "id_in": 2.8125, "blade_od_in": 12.125, "length_m": 1.8},
                {"name": "MWD 8\"", "kind": "bha", "od_in": 8.0, "id_in": 2.8125, "length_m": 9.5},
                {"name": "Drill collars 8\"", "kind": "dc", "od_in": 8.0, "id_in": 2.8125, "length_m": 111.3},
                {"name": "HWDP 5\"", "kind": "hwdp", "od_in": 5.0, "id_in": 3.0, "length_m": 140.0, "weight_kgpm": 73.5}]},
    8.5: {"dp_od_in": 5.0, "dp_id_in": 4.276, "dc_od_in": 6.5, "dc_id_in": 2.8125, "bha_length_m": 131.0, "tfa_in2": 0.6,
          "bha": "8 1/2 PDC + 6 3/4 in motor + stabilizer + MWD + 6 1/2 in DC + 5 in HWDP (sample)",
          "components": [
              {"name": "Bit 8 1/2\" PDC", "kind": "bit", "od_in": 8.5, "length_m": 0.3, "weight_kgpm": 150.0},
              {"name": "Mud motor 6 3/4\"", "kind": "bha", "od_in": 6.75, "length_m": 8.0, "weight_kgpm": 160.0},
              {"name": "Stabilizer 8 3/8\"", "kind": "bha", "od_in": 6.5, "id_in": 2.8125, "blade_od_in": 8.375, "length_m": 1.5},
              {"name": "MWD 6 3/4\"", "kind": "bha", "od_in": 6.75, "id_in": 2.8125, "length_m": 9.0},
              {"name": "Drill collars 6 1/2\"", "kind": "dc", "od_in": 6.5, "id_in": 2.8125, "length_m": 112.2},
              {"name": "HWDP 5\"", "kind": "hwdp", "od_in": 5.0, "id_in": 3.0, "length_m": 140.0, "weight_kgpm": 73.5}]},
}
SAMPLE_PUMPS = {"liner_in": 6.75, "stroke_in": 12.0, "pump_eff_pct": 95.0}


# ------------------------------------------------------------------ SIMULATED offset wells (demo only)
DEMO_OFFSETS = [("SIM-OFFSET-A", 1.22, 12.8, 108, 1.0, "PDC"), ("SIM-OFFSET-B", 1.08, 11.8, 100, 1.0, "PDC"), ("SIM-OFFSET-C", 0.92, 10.5, 92, 1.0, "Roller cone")]


def demo_offsets() -> List[Dict[str, Any]]:
    """Deterministic synthetic offset datasets, consistent with the sample programme sections and formations."""
    out = []
    for k, (name, f, wob, rpm, _, bit) in enumerate(DEMO_OFFSETS):
        r = random.Random(1000 + k)
        rows = []
        md = 25.0
        while md <= TD_MD:
            big = md < CASING_MD
            base = 20 if big else 15
            rop = max(4.0, (base + 6 * math.sin(md / 140.0)) * f * (1 + r.uniform(-0.08, 0.08)))
            rows.append({"md": md, "rop": round(rop, 2), "wob": round(wob * (1 if big else 0.85) + r.uniform(-0.6, 0.6), 2),
                         "rpm": round(rpm + r.uniform(-4, 4), 1), "flow": round((749 if big else 572) * (1 + r.uniform(-0.03, 0.03)), 0),
                         "spp": round((2300 if big else 2600) + r.uniform(-80, 80), 0), "torque": round((11 if big else 13) * f ** 0.3 + r.uniform(-0.8, 0.8), 2),
                         "hole_in": 17.5 if md < 300 else 12.25 if big else (8.5 if k < 2 else 8.75), "formation": "Formation A (sample)" if md < 1200 else "Formation B (sample)" if md < 2400 else "Reservoir C (sample)",
                         "mw_sg": round(1.06 if md < 300 else 1.18 if big else 1.35 + (0.1 if k == 2 else 0.0), 2), "inc_deg": round(plan_inc(md) + (6 if k == 2 else 0), 1), "bit_type": bit})
            md += 25.0
        out.append({"name": f"{name} (simulated)", "simulated": True, "rows": rows, "id": None})
    return out


# ------------------------------------------------------------------ SIMULATED sensor inventory + per-tag data (demo only)
# (tag, name, category, unit, canonical key / kind, lo, hi, derived, scenario)
DEMO_SENSORS = [
    ("HookLoad", "Hook load", "Hoisting", "t", "hookload", 0, 500, False, None),
    ("BlockPosition", "Block position", "Hoisting", "m", "block", -1, 50, False, None),
    ("WeightOnBit", "WOB", "Drilling", "t", "wob", -5, 60, False, None),
    ("RPM", "RPM (rotary)", "Drilling", "rpm", "rpm", 0, 250, False, None),
    ("Torque", "Rotary torque", "Drilling", "kNm", "torque", -5, 60, False, None),
    ("StandpipePressure", "Standpipe pressure", "Mud system", "psi", "spp", 0, 7500, False, None),
    ("SPM1", "Pump 1 SPM", "Mud system", "spm", "spm1", 0, 200, False, None),
    ("SPM2", "Pump 2 SPM", "Mud system", "spm", "spm2", 0, 200, False, "stuck"),
    ("TotalSPM", "Total SPM (DAQ-computed)", "Mud system", "spm", "spm", 0, 400, True, None),
    ("FlowRate", "Flow in", "Mud system", "gpm", "flow_in", 0, 1500, False, None),
    ("FlowOutPercent", "Return flow paddle", "Mud system", "%", "flow_out_pct", 0, 100, False, "dropouts"),
    ("PitVolume1", "Tank 1 volume", "Pit volume", "m3", "tank1", 0, 100, False, None),
    ("PitVolume2", "Tank 2 volume", "Pit volume", "m3", "tank2", 0, 100, False, None),
    ("PitVolume3", "Tank 3 volume", "Pit volume", "m3", "tank3", 0, 100, False, "stale"),
    ("TripTank1", "Trip tank", "Pit volume", "m3", "trip_tank", 0, 10, False, "zeros"),
    ("Depth", "Hole depth", "Depth", "m", "depth", 0, 6000, False, None),
    ("BitDepth", "Bit depth", "Depth", "m", "bit_depth", -2, 6000, False, None),
    ("ROP", "ROP (DAQ-computed)", "Depth", "m/hr", "rop", 0, 250, True, None),
    ("SLIPS_STAT", "Slips status", "Hoisting", "code", "slips", 0, 3, False, None),
    ("LELGasSS", "LEL gas (shale shaker)", "Gas detection", "%LEL", "gas_lel", 0, 100, False, "invalid"),
    ("LELGasBN", "LEL gas (bell nipple)", "Gas detection", "%LEL", "gas_lel", 0, 100, False, "constant"),
    ("H2SGasSS", "H2S (shale shaker)", "Gas detection", "ppm", "gas_h2s", 0, 100, False, None),
    ("H2SGasBN", "H2S (bell nipple)", "Gas detection", "ppm", "gas_h2s", 0, 100, False, "disconnected"),
    ("rap", "Rig air pressure", "Utilities", "psi", "air", 0, 200, False, "wiring"),
]


def demo_inventory() -> List[Dict[str, Any]]:
    return [{"id": i + 1, "tag": t, "name": n, "category": c, "unit": u, "kind": k, "min": lo, "max": hi, "derived": d, "simulated_scenario": sc,
             "device": "DAQ-10 (simulated)", "protocol": "Modbus TCP (simulated)", "address": 40001 + 2 * i, "role": t, "discrete": k == "slips"}
            for i, (t, n, c, u, k, lo, hi, d, sc) in enumerate(DEMO_SENSORS)]


def demo_field_series(epoch: float, start: float, stop: float, bucket_s: float, interval_s: float = 1.0):
    """Per-tag bucket aggregates (t, avg, n, min, max) from the simulated rows, with labelled fault scenarios:
    stuck SPM2 (20 min every 6 h while pumping), return-flow dropouts, stale tank 3 (last 30 min of every 4 h),
    out-of-range LEL spikes, a disconnected H2S head, wiring fault on rig air (negative readings) and valid zeros."""
    rows, step = demo_rows(epoch, start, stop, bucket_s)
    full = step / interval_s
    out = {}
    frozen = {}
    for s in DEMO_SENSORS:
        out[s[0]] = {"t": [], "avg": [], "n": [], "min": [], "max": []}
    for r in rows:
        t = r["t"]
        ph = (t - epoch)
        for tag, _n, _c, _u, key, lo, hi, derived, sc in DEMO_SENSORS:
            if sc == "disconnected":
                continue
            if key == "gas_lel":
                v = 0.0 if sc == "constant" else round(1.5 + 0.8 * abs(math.sin(t / 900.0)), 2)
            elif key == "gas_h2s":
                v = round(0.3 + 0.2 * abs(math.sin(t / 700.0)), 2)
            elif key == "air":
                v = 118 + 3 * math.sin(t / 400.0)
            else:
                v = r.get(key)
            if v is None:
                continue
            if sc == "stale" and ph % 14400 >= 12600:
                continue
            if sc == "dropouts" and int(t / step) % 5 == 0:
                continue
            n = full
            jitter = abs(math.sin(t * 0.37 + len(tag))) * (0.002 * abs(v) + 0.01)
            mn, mx = max(lo, v - jitter), min(hi, v + jitter)
            if key == "slips":
                mn = mx = v
            if sc == "stuck":
                if 3600 <= ph % 21600 < 4800 and (r.get("flow_in") or 0) > 50:
                    v = frozen.setdefault(int(ph // 21600), v)
                    mn = mx = v
            if sc == "zeros" and v < 0.05:
                v = mn = mx = 0.0
            if sc == "invalid" and int(t / step) % 211 == 0:
                mx = 9999.0
            if sc == "wiring" and int(t / step) % 10 == 0:
                v = mn = mx = -50.0
            o = out[tag]
            o["t"].append(t)
            o["avg"].append(v)
            o["n"].append(n)
            o["min"].append(mn)
            o["max"].append(mx)
    return out, rows, step


def demo_truth(epoch: float, rows: List[Dict[str, Any]], start: float, stop: float):
    """SYNTHETIC ground truth from the simulator schedule: operation per sample and pack-off episodes."""
    sch = schedule(epoch)
    sch.extend_to(stop)
    ops = []
    for r in rows:
        i = bisect.bisect_right(sch.starts, r["t"]) - 1
        s = sch.segs[i] if i >= 0 else None
        if s is None:
            ops.append(None)
            continue
        k = s.kind
        if k == "DRILL":
            ops.append("DRILLING_SLIDE" if (s.p or {}).get("slide") else "DRILLING_ROTARY")
        elif k == "CONN":
            ops.append("CONNECTION")
        elif k == "CIRC":
            ops.append("CIRCULATING")
        elif k == "REAM":
            ops.append("REAMING")
        elif k in ("TRIP_MOVE", "TRIP_SLIPS"):
            ops.append("TRIP_IN" if (s.b1 or 0) >= (s.b0 or 0) and k == "TRIP_MOVE" else ("TRIP_OUT" if k == "TRIP_MOVE" else None))
        else:
            ops.append("STATIONARY")
    eps = [(s.t0, s.t1) for s in sch.segs if s.kind == "DRILL" and (s.p or {}).get("anom") == "packoff" and s.t1 >= start and s.t0 <= stop]
    return {"ops": ops, "episodes": eps, "label": "SYNTHETIC GROUND TRUTH (demo simulator)"}


def demo_wellbore_records(epoch: float, stop: float) -> List[Dict[str, Any]]:
    """SAMPLE approved PP/FG profile, LOT/FIT at the casing shoes and a cuttings PSD lab result (all simulated)."""
    sch = schedule(epoch)
    sch.extend_to(stop)
    out = []
    pts = []
    for md in range(0, 3001, 150):
        pp = 1.03 + 0.12 * max(0.0, md - 600) / 2400 + (0.02 if md >= 2400 else 0.0)
        fg = 1.42 + 0.26 * md / 3000
        pts.append({"md": float(md), "pp_sg": round(pp, 3), "fg_sg": round(fg, 3)})
    out.append({"kind": "ppfg", "t": epoch, "md": None, "points": pts, "revision": "SAMPLE-1", "source": "SIMULATED geomechanics study",
                "approved_by": "simulator"})
    out.append({"kind": "fit", "t": epoch, "md": 300.0, "test_type": "FIT", "emw_sg": 1.47, "notes": "SAMPLE (simulated)"})
    # SAMPLE well-management records: wellbore, installed casing, rig / pump / surface-line specifications, benchmarks
    out.append({"kind": "wellbore", "t": epoch, "md": None, "wellbore_id": "WB-01", "name": "SAMPLE-WELL-01 main bore (SIMULATED)", "parent_id": None,
                "kickoff_md": None, "status": "actual", "spud_date": epoch, "vs_azimuth_deg": 200.0})
    out.append({"kind": "casing", "t": epoch, "md": 300.0, "name": "13 3/8\" surface casing (SIMULATED)", "string_type": "casing", "status": "installed",
                "od_in": 13.375, "id_in": 12.415, "drift_in": 12.259, "grade": "K55", "weight_ppf": 68.0, "top_md": 0.0})
    out.append({"kind": "rig_equipment", "t": epoch, "md": None, "drive_type": "Top drive (SIMULATED)", "block_weight_t": BLOCK_WEIGHT_T,
                "pump_count": 2, "pump_type": "triplex", "liner_in": SAMPLE_PUMPS["liner_in"], "stroke_in": SAMPLE_PUMPS["stroke_in"],
                "pump_eff_pct": SAMPLE_PUMPS["pump_eff_pct"], "pump_rating_psi": 5000, "hook_rating_t": 350, "top_drive_torque_knm": 50,
                "surface_lines": [{"name": "Standpipe", "length_m": 35.0, "id_in": 3.826}, {"name": "Rotary hose", "length_m": 20.0, "id_in": 3.0},
                                  {"name": "Top-drive gooseneck / wash pipe", "length_m": 8.0, "id_in": 3.0}], "spec_source": "SAMPLE rig data sheet (SIMULATED)"})
    for metric, val, hole in (("connection_s", 420.0, "any"), ("pre_connection_s", 150.0, "any"), ("post_connection_s", 120.0, "any"),
                              ("trip_in_mph", 450.0, "cased"), ("trip_in_mph", 320.0, "open"), ("trip_out_mph", 420.0, "cased"), ("trip_out_mph", 280.0, "open")):
        out.append({"kind": "benchmark", "t": epoch, "md": None, "metric": metric, "value": val, "hole": hole, "approval": "approved",
                    "source": "SAMPLE benchmark set (SIMULATED)"})
    out.append({"kind": "benchmark", "t": epoch, "md": None, "metric": "stand_time_s", "value": 2400.0, "hole": "any", "approval": "draft",
                "source": "SAMPLE draft (SIMULATED) - not applied"})
    if sch.cased_time is not None:
        # LOT after drilling out the shoe track: start of the first 8 1/2" drilling segment
        t_lot = next((sg.t0 for sg in sch.segs if sg.kind == "DRILL" and sg.d0 >= CASING_MD and sg.t0 >= sch.cased_time), None)
        out.append({"kind": "casing", "t": sch.cased_time + 26 * 3600, "md": CASING_MD, "name": "9 5/8\" intermediate casing (SIMULATED)", "string_type": "casing",
                    "status": "installed", "od_in": 9.625, "id_in": 8.681, "drift_in": 8.525, "grade": "L80", "weight_ppf": 47.0, "top_md": 0.0})
        if t_lot is not None:
            out.append({"kind": "fit", "t": t_lot, "md": CASING_MD, "test_type": "LOT", "emw_sg": 1.60, "notes": "SAMPLE (simulated)"})
    t_psd = math.floor(stop / 43200) * 43200
    if t_psd >= epoch:
        r = random.Random(int(t_psd))
        mu, sig = math.log(r.uniform(600, 900)), 0.75
        sizes = [45, 75, 106, 150, 250, 425, 600, 850, 1180, 1700, 2360]
        dens = [math.exp(-((math.log(x) - mu) ** 2) / (2 * sig * sig)) for x in sizes]
        tot = sum(dens)
        out.append({"kind": "psd", "t": t_psd, "md": round(sch.sample(t_psd)["depth"], 1) if sch.sample(t_psd) else None,
                    "bins": [{"size_um": x, "pct": round(100 * d / tot, 2)} for x, d in zip(sizes, dens)],
                    "sample_point": "shaker screens (SIMULATED)", "method": "sieve analysis (SIMULATED)"})
    return [x for x in out if x["t"] <= stop]


# ------------------------------------------------------------------ SIMULATED high-rate stream and accelerometer waveform (demo only)
HR_HZ = 5.0          # simulated high-rate surface stream (torque, RPM, WOB, SPP, flow)
VIB_FS = 1024.0      # simulated accelerometer sampling rate (Hz)


def _osc_amp(t: float) -> float:
    """Stick-slip-like oscillation amplitude (fraction of mean RPM): mild background, episodes of ~20 min every ~3 h."""
    ph = (t % 10800.0) / 10800.0
    return 0.07 + (0.55 * math.sin(math.pi * (ph - 0.80) / 0.12) if 0.80 <= ph <= 0.92 else 0.0)


def demo_highrate(epoch: float, start: float, stop: float, hz: float = HR_HZ) -> Dict[str, Any]:
    """SIMULATED high-rate surface data: the simulator's operation sampled at 1 s, interpolated to `hz`, plus torsional
    oscillation episodes during rotary drilling and pump-pulsation noise. Same operation/timeline as the 5 s demo rows."""
    sch = schedule(epoch)
    sch.extend_to(stop)
    t0 = math.ceil(max(start, epoch))
    base = []
    for k in range(int(stop - t0) + 1):
        row = sch.sample(t0 + k)
        if row is None:
            continue
        base.append(row)
    gaps = sch.gaps
    out = []
    dt = 1.0 / hz
    for a, b in zip(base, base[1:]):
        if b["t"] - a["t"] > 1.5 or any(g[0] <= a["t"] <= g[1] for g in gaps[-50:]):
            continue
        n = int(round((b["t"] - a["t"]) * hz))
        for j in range(n):
            t = a["t"] + j * dt
            f = j / n
            r = {k: (a[k] + (b[k] - a[k]) * f) if isinstance(a.get(k), (int, float)) and isinstance(b.get(k), (int, float)) else a.get(k)
                 for k in ("rpm", "torque", "wob", "spp", "flow_in", "bit_depth", "depth")}
            r["t"] = t
            if (r.get("rpm") or 0) > 40 and (a.get("wob") or 0) > 3:          # rotating on bottom
                amp = _osc_amp(t)
                period = 4.0 + 0.5 * math.sin(t / 900.0)
                s_ = math.sin(2 * math.pi * t / period)
                r["rpm"] = max(0.0, r["rpm"] * (1 + amp * s_))
                r["torque"] = r["torque"] * (1 - 0.45 * amp * s_ + 0.04 * math.sin(t * 7.3))
            if (r.get("flow_in") or 0) > 50:
                r["spp"] = r["spp"] * (1 + 0.006 * math.sin(2 * math.pi * t * 1.6) + 0.004 * math.sin(t * 3.1))
                r["flow_in"] = r["flow_in"] * (1 + 0.004 * math.sin(2 * math.pi * t * 1.6))
            out.append(r)
    return {"rows": out, "sample_s": dt, "span_s": stop - start, "source": f"SIMULATED high-rate stream ({hz:g} Hz)", "simulated": True}


def _vib_wave(t_end: float, rpm: float, wob: float, n: int, fs: float = VIB_FS) -> List[float]:
    r = random.Random(int(t_end))
    amp = _osc_amp(t_end)
    fr = max(rpm, 1.0) / 60.0
    comps = [(fr * h, 0.02 * (1 + 3 * amp) / h) for h in range(1, 6)]
    for f0, a0 in ((64.0, 0.10), (97.0, 0.07), (143.0, 0.12), (181.0, 0.16), (226.0, 0.09)):
        comps.append((f0, a0 * (0.4 + wob / 15.0) * (1 + 2.5 * amp)))
    ph = [r.uniform(0, 2 * math.pi) for _ in comps]
    return [sum(a * math.sin(2 * math.pi * f * (k / fs) + p) for (f, a), p in zip(comps, ph)) + r.gauss(0, 0.02) for k in range(n)]


def demo_waveform(epoch: float, start: float, stop: float, window_s: float = 30.0) -> Optional[Dict[str, Any]]:
    """SIMULATED accelerometer: 4096-sample record (1024 Hz) at the end of the window, plus RMS per window (from
    short simulated records) for the trend. Rotating on bottom only."""
    sch = schedule(epoch)
    sch.extend_to(stop)
    row = sch.sample(stop)
    series = []
    t = math.ceil(start / window_s) * window_s
    while t <= stop:
        rr = sch.sample(t)
        if rr and (rr.get("rpm") or 0) > 40 and (rr.get("wob") or 0) > 3:
            w = _vib_wave(t, rr["rpm"], rr["wob"], 256)
            series.append({"t": t, "g": round(math.sqrt(sum(x * x for x in w) / len(w)), 4)})
        t += window_s
    wave = None
    if row and (row.get("rpm") or 0) > 40 and (row.get("wob") or 0) > 3:
        wave = _vib_wave(stop, row["rpm"], row["wob"], 4096)
    return {"fs": VIB_FS, "g": wave, "t": stop, "sensor": "SIM-ACC near-bit accelerometer (SIMULATED, 1024 Hz)", "fmax": 250.0,
            "simulated": True, "rms_series": series}
