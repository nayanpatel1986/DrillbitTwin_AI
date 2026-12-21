"""Checks for the second round of power plant work.

Bands and hysteresis, state confirmation, energy counter rollover and reset, rig-clock period
boundaries, and the guarantee that reading history never changes what has been accumulated.

    DATABASE_URL=postgresql://witsmltest@127.0.0.1:25432/postgres python3 tests/check_power_plant_v2.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import SessionLocal                                   # noqa: E402
from db_models import GeneratorRuntimeTotal, GeneratorStateSpan     # noqa: E402
from services import power_plant as pp                              # noqa: E402

PASS, FAIL = [], []
SLOT = "gs_v2_test"


def check(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    print(f"  {'PASS' if condition else 'FAIL'}  {name}{('  -> ' + str(detail)) if detail and not condition else ''}")


CFG = dict(pp.DEFAULT_STATE_CONFIG)
live = lambda **kw: dict({"_connected": True}, **kw)


def check_bands():
    print("\nOperating bands (no load below 5%, low load 5 to below 30%, loaded at 30% and above)")
    cases = [
        (0.0, pp.RUNNING_UNLOADED), (4.9, pp.RUNNING_UNLOADED),
        (5.0, pp.RUNNING_LOW_LOAD), (29.9, pp.RUNNING_LOW_LOAD),
        (30.0, pp.RUNNING_LOADED), (87.0, pp.RUNNING_LOADED),
    ]
    for load, expected in cases:
        got = pp.classify(live(speed=1500, active_power_in_use=max(load, 0.1), load_percent=load), CFG)["state"]
        check(f"{load:>5.1f}% load -> {expected}", got == expected, got)
    check("the bands can be moved without touching code",
          pp.classify(live(speed=1500, active_power_in_use=100, load_percent=40),
                      dict(CFG, low_load_below_pct=60.0))["state"] == pp.RUNNING_LOW_LOAD)


def check_hysteresis():
    print("\nHysteresis (2% by default)")
    on_boundary = live(speed=1500, active_power_in_use=300, load_percent=29.0)
    check("a set already on load stays on load just under the boundary",
          pp.classify(on_boundary, CFG, pp.RUNNING_LOADED)["state"] == pp.RUNNING_LOADED)
    check("a set on low load does not step up until it clears the boundary",
          pp.classify(on_boundary, CFG, pp.RUNNING_LOW_LOAD)["state"] == pp.RUNNING_LOW_LOAD)
    check("it does step up once it clears the boundary by the margin",
          pp.classify(live(speed=1500, active_power_in_use=320, load_percent=32.1), CFG,
                      pp.RUNNING_LOW_LOAD)["state"] == pp.RUNNING_LOADED)
    check("the same applies at the no-load boundary",
          pp.classify(live(speed=1500, active_power_in_use=40, load_percent=5.5), CFG,
                      pp.RUNNING_UNLOADED)["state"] == pp.RUNNING_UNLOADED)
    check("with hysteresis off the boundary is sharp",
          pp.classify(live(speed=1500, active_power_in_use=290, load_percent=29.0),
                      dict(CFG, hysteresis_pct=0.0), pp.RUNNING_LOADED)["state"] == pp.RUNNING_LOW_LOAD)


def check_unknown():
    print("\nInvalid, missing and stale readings")
    check("no fresh data is unknown", pp.classify({"_connected": False}, CFG)["state"] == pp.UNKNOWN)
    check("a non-numeric reading is treated as missing, not as zero",
          pp.classify(live(speed="faulty", active_power_in_use=None), CFG)["state"] == pp.UNKNOWN)
    check("infinity is treated as missing",
          pp.classify(live(speed=float("inf"), active_power_in_use=None), CFG)["state"] == pp.UNKNOWN)
    check("running with no load percentage and no rating is unknown, not loaded",
          pp.classify(live(speed=1500, active_power_in_use=500), CFG)["state"] == pp.UNKNOWN)
    check("a configured rating lets the band be applied",
          pp.classify(live(speed=1500, active_power_in_use=500), CFG, None,
                      {"rated_power_kw": 1000})["state"] == pp.RUNNING_LOADED)
    check("a stale reading never reports as stopped",
          pp.classify({"_connected": False}, CFG)["state"] != pp.STOPPED)


def _reset(db):
    db.query(GeneratorStateSpan).filter(GeneratorStateSpan.slot == SLOT).delete()
    db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == SLOT).delete()
    db.commit()


def check_confirmation():
    print("\nState confirmation (15 s by default)")
    db = SessionLocal(); _reset(db)
    acc = pp.PowerPlantAccumulator()
    t0 = datetime(2026, 12, 16, 3, 0, 0, tzinfo=timezone.utc)
    step = lambda s, state, power=500.0: acc._advance(db, SLOT, "T", state, power,
                                                      t0 + timedelta(seconds=s), CFG, None)
    for s in range(0, 61, 5):
        step(s, pp.RUNNING_LOADED)
    step(65, pp.RUNNING_LOW_LOAD)          # one odd sample
    step(70, pp.RUNNING_LOADED)
    db.commit()
    states = [r.state for r in db.query(GeneratorStateSpan)
              .filter(GeneratorStateSpan.slot == SLOT).order_by(GeneratorStateSpan.started_at).all()]
    check("a single odd sample does not open a span of its own",
          pp.RUNNING_LOW_LOAD not in states, states)

    for s in range(75, 131, 5):            # a sustained change
        step(s, pp.RUNNING_LOW_LOAD)
    db.commit()
    states = [r.state for r in db.query(GeneratorStateSpan)
              .filter(GeneratorStateSpan.slot == SLOT).order_by(GeneratorStateSpan.started_at).all()]
    check("a change that holds is recorded", pp.RUNNING_LOW_LOAD in states, states)

    _reset(db)
    for s in range(0, 61, 5):
        step(s, pp.RUNNING_LOADED)
    step(65, pp.UNKNOWN, 0.0)
    db.commit()
    total = db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == SLOT).first()
    check("a controller that stops answering is recorded at once, not held for the window",
          total.last_state == pp.UNKNOWN, total.last_state)
    _reset(db); db.close()


def check_counter():
    print("\nController energy counter")
    db = SessionLocal(); _reset(db)
    acc = pp.PowerPlantAccumulator()
    total = GeneratorRuntimeTotal(slot=SLOT, device_name="T")
    db.add(total); db.flush()

    acc._advance_counter(total, 1000.0)
    check("the first reading sets the baseline and credits nothing",
          total.counter_energy_kwh == 0.0 and total.last_energy_counter == 1000.0)
    acc._advance_counter(total, 1250.0)
    check("a normal increase is credited", abs(total.counter_energy_kwh - 250.0) < 1e-9,
          total.counter_energy_kwh)

    total.last_energy_counter = pp.COUNTER_SPAN_KWH - 100.0
    before = total.counter_energy_kwh
    acc._advance_counter(total, 40.0)
    check("a rollover is credited across the wrap",
          abs(total.counter_energy_kwh - (before + 140.0)) < 1e-6, total.counter_energy_kwh)
    check("the rollover is counted", total.counter_rollovers == 1)

    before = total.counter_energy_kwh
    acc._advance_counter(total, 5.0)       # a drop that is not a wrap
    check("a counter reset credits nothing rather than guessing",
          abs(total.counter_energy_kwh - before) < 1e-9, total.counter_energy_kwh)
    check("the reset is counted", total.counter_resets == 1)
    check("the baseline follows the reset", total.last_energy_counter == 5.0)
    acc._advance_counter(total, 25.0)
    check("counting resumes after a reset",
          abs(total.counter_energy_kwh - (before + 20.0)) < 1e-9, total.counter_energy_kwh)
    db.rollback(); _reset(db); db.close()


def check_periods():
    print("\nRig-clock period boundaries (Indian Standard Time)")
    from zoneinfo import ZoneInfo
    ist = ZoneInfo(pp.RIG_TIMEZONE)
    now = datetime(2026, 12, 16, 20, 40, 0, tzinfo=timezone.utc)      # 02:10 IST on the 17th
    day0, day1, local0, _ = pp.period_bounds("day", CFG, now)
    check("a day starts at midnight on the rig's clock, not UTC midnight",
          local0.hour == 0 and local0.minute == 0 and local0.day == 17, local0.isoformat())
    check("that midnight is 18:30 the previous day in UTC",
          day0 == datetime(2026, 12, 16, 18, 30, tzinfo=timezone.utc), day0.isoformat())
    check("a day is 24 hours long", abs((day1 - day0).total_seconds() - 86400) < 1)

    s0, s1, slocal0, _ = pp.period_bounds("shift", CFG, now)
    check("a 12 hour shift starting at 06:00 puts 02:10 in the shift that began at 18:00",
          slocal0.hour == 18 and slocal0.day == 16, slocal0.isoformat())
    check("a shift is 12 hours long", abs((s1 - s0).total_seconds() - 12 * 3600) < 1)
    s0b, _s, slocal0b, _ = pp.period_bounds("shift", dict(CFG, shift_hours=8, shift_start_hour=6), now)
    check("an 8 hour shift pattern is honoured",
          slocal0b.hour == 22 and slocal0b.day == 16, slocal0b.isoformat())

    w0, w1, wlocal0, _ = pp.period_bounds("week", CFG, now)
    check("a week starts on Monday local time", wlocal0.weekday() == 0 and wlocal0.hour == 0,
          wlocal0.isoformat())
    check("a week is 7 days long", abs((w1 - w0).total_seconds() - 7 * 86400) < 1)
    m0, m1, mlocal0, _ = pp.period_bounds("month", CFG, now)
    check("a month starts on the first, local time", mlocal0.day == 1 and mlocal0.hour == 0,
          mlocal0.isoformat())
    check("December runs into January", (m1.astimezone(ist)).month == 1)


def check_gaps_and_idempotence():
    print("\nGaps, and reading history over and over")
    db = SessionLocal(); _reset(db)
    acc = pp.PowerPlantAccumulator()
    t0 = datetime(2026, 12, 16, 3, 0, 0, tzinfo=timezone.utc)
    cfg0 = dict(CFG, confirm_seconds=0.0)
    for s in range(0, 121, 10):
        acc._advance(db, SLOT, "T", pp.RUNNING_LOADED, 600.0, t0 + timedelta(seconds=s), cfg0, None)
    outage = pp.MAX_CREDITED_GAP_S + 300
    acc._advance(db, SLOT, "T", pp.RUNNING_LOADED, 600.0, t0 + timedelta(seconds=120 + outage), cfg0, None)
    db.commit()

    window = pp.totals_between(db, SLOT, t0, t0 + timedelta(seconds=120 + outage),
                               t0 + timedelta(seconds=120 + outage))
    check("the outage is counted as unknown, not as running",
          abs(window["durations_s"][pp.UNKNOWN] - outage) < 0.001, window["durations_s"])
    check("no running time is claimed for the outage",
          abs(window["durations_s"][pp.RUNNING_LOADED] - 120.0) < 0.001, window["durations_s"])
    energy_without_gap = 600.0 * 120.0 / 3600.0
    check("no energy is claimed for the outage",
          abs(window["energy_kwh"] - energy_without_gap) < 0.001, window["energy_kwh"])

    repeated = [pp.totals_between(db, SLOT, t0, t0 + timedelta(seconds=120 + outage),
                                  t0 + timedelta(seconds=120 + outage)) for _ in range(5)]
    check("asking for the same window five times gives the same answer five times",
          all(r["energy_kwh"] == repeated[0]["energy_kwh"] and
              r["durations_s"] == repeated[0]["durations_s"] for r in repeated))
    total_before = db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == SLOT).first()
    energy_before = float(total_before.energy_kwh or 0.0)
    for _ in range(5):
        pp.totals_between(db, SLOT, t0, t0 + timedelta(seconds=120 + outage))
    db.refresh(total_before)
    check("reading history does not change what has been accumulated",
          abs(float(total_before.energy_kwh or 0.0) - energy_before) < 1e-12)
    _reset(db); db.close()


if __name__ == "__main__":
    print("Power plant, second round")
    check_bands()
    check_hysteresis()
    check_unknown()
    check_confirmation()
    check_counter()
    check_periods()
    check_gaps_and_idempotence()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)
