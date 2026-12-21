"""History cache must return exactly what a full query returns. Throwaway pgserver DB; test data only.
Usage: python integration_history_cache.py <backend_dir> <pg_data_dir>"""
import os, sys, time
from datetime import datetime, timedelta, timezone
backend, data_dir = sys.argv[1], sys.argv[2]
import pgserver
srv = pgserver.get_server(data_dir, cleanup_mode="stop")
os.environ["DATABASE_URL"] = srv.get_uri(); os.environ["TIMESCALE_REQUIRED"] = "false"
sys.path.insert(0, backend)
from sqlalchemy import text
from database import engine, ensure_timescale_schema
ensure_timescale_schema(require_extension=False)
import services.timescale as ts
W = ts.TimescaleWrapper()
FIELDS = "jsonb_build_object('wob', round((10+5*sin(e/37))::numeric,3), 'rpm', round((100+20*cos(e/53))::numeric,3), 'hookload', round((150+mod(e::bigint,17))::numeric,2), 'bit_depth', round((1000+e/1000)::numeric,3), 'slips', mod(e::bigint/60,2), 'txt', 'x')"
def fill(a, b):
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO telemetry.modbus (time, tags, fields) SELECT to_timestamp(e), '{{}}'::jsonb, {FIELDS} "
                       "FROM (SELECT CAST(:a AS double precision) + i * 0.5 AS e FROM generate_series(0, CAST(floor((CAST(:b AS double precision) - CAST(:a AS double precision)) * 2) AS int)) i) g"), {"a": a, "b": b})
with engine.begin() as c:
    c.execute(text("DELETE FROM telemetry.modbus"))
now = time.time(); last = now
fill(now - 7 * 3600, now)
def compare(rng, fields=None):
    stop = datetime.now(timezone.utc); start = ts.TimescaleWrapper._range_start(rng) + (stop - datetime.now(timezone.utc))
    t0 = time.time(); got = W._query_window(start, stop, "modbus", fields); tc = time.time() - t0
    ts.clear_history_cache()
    t0 = time.time(); ref = W._query_window(start, stop, "modbus", fields); tf = time.time() - t0
    assert got == ref, (rng, len(got), len(ref), next(((a, b) for a, b in zip(got, ref) if a != b), None))
    return tc, tf
ok = 0
for rng in ["-10m", "-30m", "-2h", "-6h", "-20h"]:
    for fields in (None, ["wob", "rpm", "slips"]):
        ts.clear_history_cache()
        W._query_window(ts.TimescaleWrapper._range_start(rng), datetime.now(timezone.utc), "modbus", fields)  # warm
        for step in range(3):
            n = time.time(); fill(last + 0.5, n); last = n
            time.sleep(1.3)
            # warm again so the compared call is a cache hit
            W._query_window(ts.TimescaleWrapper._range_start(rng), datetime.now(timezone.utc), "modbus", fields)
            n = time.time(); fill(last + 0.5, n); last = n
            tc, tf = compare(rng, fields); ok += 1
        print(f"{rng:5} fields={'all' if not fields else 'sel'} cached {tc*1000:.0f} ms vs full {tf*1000:.0f} ms", flush=True)
# back-dated write clears the cache and is reflected
W._query_window(ts.TimescaleWrapper._range_start("-2h"), datetime.now(timezone.utc), "modbus", None)
W.write_values("modbus", datetime.now(timezone.utc) - timedelta(minutes=30), {"wob": 999.0})
assert not ts._HIST_CACHE
tc, tf = compare("-2h"); ok += 1
# rows handed out are copies (callers mutate them)
r = W._query_window(ts.TimescaleWrapper._range_start("-30m"), datetime.now(timezone.utc), "modbus", None)
r[5]["wob"] = -1; r2 = W._query_window(ts.TimescaleWrapper._range_start("-30m"), datetime.now(timezone.utc), "modbus", None)
assert all(x.get("wob") != -1 for x in r2); ok += 1
print("PASS", ok)
