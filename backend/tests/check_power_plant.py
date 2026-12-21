"""Checks for the power plant analytics: classification, non-overlapping durations, gap handling.

Run against the isolated development database:
    DATABASE_URL=postgresql://witsmltest@127.0.0.1:25432/postgres python3 tests/check_power_plant.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import SessionLocal                                   # noqa: E402
from db_models import GeneratorRuntimeTotal, GeneratorStateSpan     # noqa: E402
from services import power_plant as pp                              # noqa: E402

PASS, FAIL = [], []


def check(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    print(f"  {'PASS' if condition else 'FAIL'}  {name}{('  -> ' + detail) if detail and not condition else ''}")


# ── classification ────────────────────────────────────────────────────────────
def check_classification():
    print("\nClassification")
    live = lambda **kw: dict({"_connected": True}, **kw)

    check("loaded when running and drawing power",
          pp.classify(live(speed=1500, active_power_in_use=820, load_percent=68), 30.0)["state"] == pp.RUNNING_LOADED)
    check("low load when below the configured threshold",
          pp.classify(live(speed=1500, active_power_in_use=143, load_percent=12), 30.0)["state"] == pp.RUNNING_LOW_LOAD)
    check("the bands come from configuration, not from code",
          pp.classify(live(speed=1500, active_power_in_use=143, load_percent=12),
                      dict(pp.DEFAULT_STATE_CONFIG, low_load_below_pct=10.0))["state"] == pp.RUNNING_LOADED)
    check("unloaded when turning with zero power",
          pp.classify(live(speed=1498, active_power_in_use=0, load_percent=0), 30.0)["state"] == pp.RUNNING_UNLOADED)
    check("stopped when engine speed is zero",
          pp.classify(live(speed=0, active_power_in_use=0), 30.0)["state"] == pp.STOPPED)
    check("no data is unknown, never stopped",
          pp.classify({"_connected": False}, 30.0)["state"] == pp.UNKNOWN)
    check("turning but power not reported is unknown, not loaded",
          pp.classify(live(speed=1500), 30.0)["state"] == pp.UNKNOWN)
    check("power absent and speed absent is unknown",
          pp.classify(live(coolant_temp=70), 30.0)["state"] == pp.UNKNOWN)
    check("at exactly the threshold the set counts as loaded, not low load",
          pp.classify(live(speed=1500, active_power_in_use=300, load_percent=30.0), 30.0)["state"] == pp.RUNNING_LOADED)
    check("every state is one of the five declared states",
          all(pp.classify(v, 30.0)["state"] in pp.STATES for v in
              [live(speed=1500, active_power_in_use=820, load_percent=68), live(speed=0), {"_connected": False}]))


# ── the ledger ────────────────────────────────────────────────────────────────
class FakeAccumulator(pp.PowerPlantAccumulator):
    """Drives _advance directly so timing can be controlled exactly."""


def check_ledger():
    print("\nState ledger")
    db = SessionLocal()
    slot = "gs_test"
    db.query(GeneratorStateSpan).filter(GeneratorStateSpan.slot == slot).delete()
    db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == slot).delete()
    db.commit()

    acc = FakeAccumulator()
    t0 = datetime(2026, 12, 15, 6, 0, 0, tzinfo=timezone.utc)

    # confirm_seconds 0: this test is about the span ledger. The confirmation delay has its own
    # checks in check_power_plant_v2.py.
    ledger_cfg = dict(pp.DEFAULT_STATE_CONFIG, confirm_seconds=0.0)

    def step(seconds, state, power):
        acc._advance(db, slot, "Test Engine", state, power, t0 + timedelta(seconds=seconds), ledger_cfg)
        db.commit()

    # 0-30 s stopped, 30-90 s loaded at 600 kW, 90-120 s unloaded
    step(0, pp.STOPPED, 0.0)
    step(10, pp.STOPPED, 0.0)
    step(20, pp.STOPPED, 0.0)
    step(30, pp.STOPPED, 0.0)
    step(40, pp.RUNNING_LOADED, 600.0)
    step(50, pp.RUNNING_LOADED, 600.0)
    step(60, pp.RUNNING_LOADED, 600.0)
    step(70, pp.RUNNING_LOADED, 600.0)
    step(80, pp.RUNNING_LOADED, 600.0)
    step(90, pp.RUNNING_LOADED, 600.0)
    step(100, pp.RUNNING_UNLOADED, 0.0)
    step(110, pp.RUNNING_UNLOADED, 0.0)
    step(120, pp.RUNNING_UNLOADED, 0.0)

    total = db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == slot).first()
    durations = {state: float(getattr(total, pp.TOTAL_COLUMNS[state]) or 0.0) for state in pp.STATES}
    observed = sum(durations.values())
    check("durations sum to the observed wall-clock time",
          abs(observed - 120.0) < 0.001, f"{observed}")
    # A state stands until contradicted, so the interval before the first sample reporting a new
    # state belongs to the old one: stopped 0-40 s, loaded 40-100 s, unloaded 100-120 s.
    check("stopped time is counted once", abs(durations[pp.STOPPED] - 40.0) < 0.001, str(durations))
    check("loaded time is counted once", abs(durations[pp.RUNNING_LOADED] - 60.0) < 0.001, str(durations))
    check("unloaded time is counted once", abs(durations[pp.RUNNING_UNLOADED] - 20.0) < 0.001, str(durations))
    check("running time is never claimed for an unconfirmed interval",
          durations[pp.RUNNING_LOADED] + durations[pp.RUNNING_UNLOADED] == 80.0, str(durations))
    check("energy covers the whole loaded period at the power that was held",
          abs(float(total.energy_kwh) - 600.0 * 60.0 / 3600.0) < 0.001, str(total.energy_kwh))

    spans = (db.query(GeneratorStateSpan).filter(GeneratorStateSpan.slot == slot)
             .order_by(GeneratorStateSpan.started_at).all())
    overlapping = False
    for earlier, later in zip(spans, spans[1:]):
        if earlier.ended_at is None or earlier.ended_at > later.started_at:
            overlapping = True
    check("no two spans overlap", not overlapping)
    check("spans form an unbroken chain",
          all(a.ended_at == b.started_at for a, b in zip(spans, spans[1:])))

    # a gap longer than the credit limit becomes its own unknown span
    before_unknown = durations[pp.UNKNOWN]
    gap = pp.MAX_CREDITED_GAP_S + 60.0
    step(120 + gap, pp.RUNNING_LOADED, 600.0)
    db.commit()
    total = db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == slot).first()
    check("a long outage is credited to unknown, not to the previous state",
          abs(float(total.unknown_s) - (before_unknown + gap)) < 0.001, str(total.unknown_s))
    check("a long outage adds no energy",
          abs(float(total.energy_kwh) - 10.0) < 0.001, str(total.energy_kwh))
    check("the outage leaves the observed total equal to wall-clock time",
          abs(sum(float(getattr(total, pp.TOTAL_COLUMNS[s2]) or 0.0) for s2 in pp.STATES)
              - (120.0 + gap)) < 0.001)
    spans = (db.query(GeneratorStateSpan).filter(GeneratorStateSpan.slot == slot)
             .order_by(GeneratorStateSpan.started_at).all())
    check("the outage is visible as its own span",
          any(s.state == pp.UNKNOWN and abs(float(s.seconds) - gap) < 0.001 for s in spans))
    check("still no overlap after the outage",
          all(a.ended_at is not None and a.ended_at <= b.started_at for a, b in zip(spans, spans[1:])))

    db.query(GeneratorStateSpan).filter(GeneratorStateSpan.slot == slot).delete()
    db.query(GeneratorRuntimeTotal).filter(GeneratorRuntimeTotal.slot == slot).delete()
    db.commit()
    db.close()


# ── fuel ──────────────────────────────────────────────────────────────────────
def check_fuel():
    print("\nFuel reporting")
    db = SessionLocal()

    class Reg:
        def __init__(self, name):
            self.field_name = name

    class Device:
        def __init__(self, regs, slot="gs1"):
            self.registers = [Reg(r) for r in regs]
            self.generator_slot = slot

    cat_fields = [r["field_name"] for r in __import__(
        "services.modbus_config", fromlist=["CAT_POWERPACK_REGISTERS"]).CAT_POWERPACK_REGISTERS]
    result = pp.fuel_availability(db, Device(cat_fields))
    check("fuel is unavailable on the supplied CAT register set", result["available"] is False)
    check("the reason names the missing channel", "fuel rate" in result["reason"].lower())
    result = pp.fuel_availability(db, Device(cat_fields + ["fuel_rate_lph"]))
    check("a configured but unverified fuel channel is still not shown", result["available"] is False)
    check("an unverified channel says so", "verified" in result["reason"].lower())
    db.close()


if __name__ == "__main__":
    print("Power plant analytics checks")
    check_classification()
    check_ledger()
    check_fuel()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)
