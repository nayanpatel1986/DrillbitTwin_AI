"""Read-only query corrections scoped to the Dynamic Gas Blending dashboard."""
import json
import re

DGB_UID = "23e59904-353c-4466-bdb8-d6743de7b454"
VALVES = {
    7: ("Skid Inlet Valve", "Inlet Blowdown Valve", "Outlet Shut Off Valve", "Outlet Blowdown Valve"),
    8: ("KOD Valve LCV-101", "CF Filter Valve", "Cascade Inlet Valve", "Condensate Drain Valve"),
}


def valve_query(source, labels):
    fields = re.findall(r'r\["_field"\] == "([^"]+)"', source)
    if len(fields) != 2 * len(labels):
        raise ValueError("Unexpected DGB feedback mapping")
    queries = []
    for label, opened, closed in zip(labels, fields[::2], fields[1::2]):
        if "open feedback" not in opened or "close feedback" not in closed:
            raise ValueError("Unexpected DGB feedback polarity")
        a, b = (f'r[{json.dumps(field)}]' for field in (opened, closed))
        queries.append(f'''from(bucket: "rigdata")
  |> range(start: -1m)
  |> filter(fn: (r) => r._measurement == "Energy Dashboard" and r.equipment == "Gas System"
      and (r._field == {json.dumps(opened)} or r._field == {json.dumps(closed)}))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> map(fn: (r) => ({{r with _field: {json.dumps(label)}, _value:
      if not exists {a} or not exists {b} then -1
      else if {a} and not {b} then 1
      else if {b} and not {a} then 0 else -1}}))
  |> last()''')
    tables = ", ".join(f"v{i}" for i in range(len(queries)))
    return "\n".join(f"v{i} = {query}" for i, query in enumerate(queries)) + f'\nunion(tables: [{tables}]) |> yield(name: "valve_status")'


DIESEL_QUERY = '''from(bucket: "rigdata")
  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)
  |> filter(fn: (r) => r._measurement == "Energy Dashboard" and
      ((r.equipment == "Power Pack 1" and r._field == "GS1 Fuel Consumption-Lt") or
       (r.equipment == "Power Pack 2" and r._field == "GS2 Fuel Consumption-Lt") or
       (r.equipment == "Power Pack 3" and r._field == "GS3 Fuel Consumption-Lt") or
       (r.equipment == "Power Pack 4" and r._field == "GS4 Fuel Consumption-Lt")))
  |> aggregateWindow(every: v.windowPeriod, fn: last, createEmpty: false)
  |> map(fn: (r) => ({r with spacing: int(v: r._time)}))
  |> difference(columns: ["_value", "spacing"], nonNegative: true)
  |> filter(fn: (r) => r.spacing == int(v: v.windowPeriod) and exists r._value)
  |> group(columns: ["_time"])
  |> reduce(identity: {total: 0.0, count: 0}, fn: (r, accumulator) =>
      ({total: accumulator.total + float(v: r._value), count: accumulator.count + 1}))
  |> filter(fn: (r) => r.count == 4)
  |> map(fn: (r) => ({_time: r._time, _field: "Diesel used per interval", _value: r.total}))
  |> group(columns: ["_field"])
  |> sort(columns: ["_time"])
  |> yield(name: "Total Diesel Consumption")'''


def dgb_query(panel, ref, source):
    if (panel, ref) in {(7, "C"), (8, "B")}:
        return valve_query(source, VALVES[panel])
    if (panel, ref) == (6, "C"):
        return DIESEL_QUERY
    if panel == 9:
        return ""  # Meter basis, generator attribution and electrical counter unit are unverified.
    return source
