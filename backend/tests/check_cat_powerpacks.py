"""Checks for the CAT EMCP 4.4 power pack configuration and collector output.

Run against the isolated development database:
    DATABASE_URL=postgresql://witsmltest@127.0.0.1:25432/postgres python3 tests/check_cat_powerpacks.py
"""
import os
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import SessionLocal                                        # noqa: E402
from db_models import ModbusDevice                                       # noqa: E402
from services.telegraf_sync import generate_telegraf_conf                # noqa: E402
from services.modbus_config import CAT_POWERPACK_REGISTERS               # noqa: E402

PASS, FAIL = [], []


def check(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    print(f"  {'PASS' if condition else 'FAIL'}  {name}{('  -> ' + detail) if detail and not condition else ''}")


def main():
    db = SessionLocal()
    conf_text = generate_telegraf_conf(db, request_mode=None)
    conf = tomllib.loads(conf_text)
    devices = {d.name: d for d in db.query(ModbusDevice).all()}
    inputs = {block["tags"]["device_name"]: block for block in conf["inputs"]["modbus"]}
    generators = [name for name, d in devices.items() if d.device_type == "catpowerpack"]

    print("Register table")
    check("the CAT table carries 22 channels", len(CAT_POWERPACK_REGISTERS) == 22,
          str(len(CAT_POWERPACK_REGISTERS)))
    check("every CAT channel is read with function code 3",
          all(r["function_code"] == 3 for r in CAT_POWERPACK_REGISTERS))
    check("every CAT channel is a holding register",
          all(r["register_type"] == "holding" for r in CAT_POWERPACK_REGISTERS))
    offsets = {r["field_name"]: r["offset"] for r in CAT_POWERPACK_REGISTERS if r["offset"]}
    check("the eight offset channels are present", len(offsets) == 8, str(sorted(offsets)))
    check("temperatures carry the -273 offset",
          offsets.get("engine_coolant_temp_c") == -273.0 and offsets.get("engine_oil_temp_c") == -273.0)
    check("percentages carry the -251 offset",
          offsets.get("generator_load_pct") == -251.0 and offsets.get("fuel_level_pct") == -251.0)
    check("power channels carry the -2000000 offset",
          all(offsets.get(f) == -2000000.0 for f in
              ("active_power_kw", "apparent_power_kva", "reactive_power_kvar")))
    check("power factor carries the -1 offset", offsets.get("power_factor") == -1.0)
    check("every channel declares a valid raw band",
          all(r["raw_min"] is not None and r["raw_max"] is not None for r in CAT_POWERPACK_REGISTERS))

    print("\nCollector configuration")
    check("each power pack has its own input block",
          all(name in inputs for name in generators), str(sorted(inputs)))
    check("each power pack has its own controller address",
          len({inputs[n]["controller"] for n in generators}) == len(generators))
    check("each power pack carries its own slot tag",
          len({inputs[n]["tags"].get("generator_slot") for n in generators}) == len(generators))
    check("power packs are polled on their own interval, not the drilling interval",
          all(inputs[n].get("interval") and inputs[n]["interval"] != conf["agent"]["interval"]
              for n in generators))
    check("power pack values are collected raw, for scaling in the processor",
          all("scale" not in inputs[n]["holding_registers"][0] for n in generators))
    check("no coils or discrete inputs are configured on a power pack",
          all(not inputs[n].get("coils") and not inputs[n].get("discrete_inputs") for n in generators))

    print("\nScaling processor")
    processors = conf.get("processors", {}).get("starlark", [])
    check("a processor is generated", len(processors) >= 1, str(len(processors)))
    if processors:
        names = set(processors[0].get("tagpass", {}).get("device_name", []))
        check("the processor only accepts the power packs", names == set(generators), str(names))
        source = processors[0]["source"]
        check("the processor applies offsets", "+ -273.0" in source and "+ -2000000.0" in source)
        check("the processor discards out-of-band readings", "metric.fields.pop(" in source)
        daq_device = next((d for d in devices.values() if d.device_type == "daq10"), None)
        if daq_device:
            daq_fields = {r.field_name for r in daq_device.registers}
            check("no DAQ-10 field appears in the processor",
                  not any(f'"{f}"' in source for f in daq_fields))

    print("\nDAQ-10 isolation")
    daq = next((b for n, b in inputs.items() if devices[n].device_type == "daq10"), None)
    if daq:
        check("DAQ-10 keeps the global collection interval", daq.get("interval") is None)
        check("DAQ-10 values are still scaled on the input",
              all("scale" in r for r in daq["holding_registers"]))
        check("DAQ-10 carries no generator slot tag", "generator_slot" not in daq["tags"])

    print("\nRead-only")
    check("no write function code is configured on a power pack",
          all(r["function_code"] in (3, 4) for r in CAT_POWERPACK_REGISTERS))
    from services.modbus_router import deny_write_to_read_only_device
    from fastapi import HTTPException

    class FakeDevice:
        device_type = "catpowerpack"
        name = "Engine 1"

    try:
        deny_write_to_read_only_device(FakeDevice())
        check("writing to a power pack is refused", False, "no exception raised")
    except HTTPException as error:
        check("writing to a power pack is refused", error.status_code == 403, str(error.status_code))

    class DaqDevice:
        device_type = "daq10"
        name = "DAQ-10"

    try:
        deny_write_to_read_only_device(DaqDevice())
        check("the guard does not affect other device types", True)
    except HTTPException:
        check("the guard does not affect other device types", False)

    db.close()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
