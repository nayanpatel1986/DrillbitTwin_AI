"""Does the application start against a database that predates the power pack columns?

This exists because of a real failure. The launcher writes the collector configuration in a short
lived process of its own, before the backend starts, and that process reads the device table
through the same models. On a database without the new columns it failed with
"column modbus_devices.poll_interval does not exist" and the whole start-up aborted.

The check restores a copy of a database without those columns and then runs the start-up steps in
the order the launcher runs them.

    DATABASE_URL=postgresql://witsmltest@127.0.0.1:25432/postgres \
    STARTUP_TEST_DUMP=/path/to/rig_manager.dump python3 tests/check_startup_order.py

Without a dump it builds the "before" schema from the previous models instead.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -> ' + str(detail)) if detail and not ok else ''}")


def admin_url():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        print("DATABASE_URL is not set"); sys.exit(2)
    return url


def run(code, url, conf_dir):
    env = dict(os.environ, DATABASE_URL=url, TIMESCALE_REQUIRED="false",
               JWT_SECRET=os.environ.get("JWT_SECRET", "startup-order-check"),
               TELEGRAF_CONF_PATH=os.path.join(conf_dir, "telegraf.conf"),
               PYTHONPATH=BACKEND)
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env,
                          capture_output=True, text=True)


def main():
    import sqlalchemy
    base = admin_url()
    target = base.rsplit("/", 1)[0] + "/startup_order_check"
    engine = sqlalchemy.create_engine(base, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(sqlalchemy.text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = 'startup_order_check' AND pid <> pg_backend_pid()"))
        conn.execute(sqlalchemy.text("DROP DATABASE IF EXISTS startup_order_check"))
        conn.execute(sqlalchemy.text("CREATE DATABASE startup_order_check"))

    dump = os.environ.get("STARTUP_TEST_DUMP")
    print("Building a database without the power pack columns")
    if dump and os.path.exists(dump):
        subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "-d", target, dump],
                       capture_output=True)
        print(f"  restored from {dump}")
    else:
        # Build the previous shape by hand: the tables the launcher reads, without the new columns.
        builder = sqlalchemy.create_engine(target)
        with builder.begin() as conn:
            conn.execute(sqlalchemy.text("""
                CREATE TABLE modbus_devices (
                    id SERIAL PRIMARY KEY, name VARCHAR, device_type VARCHAR,
                    is_enabled BOOLEAN DEFAULT TRUE, created_at TIMESTAMP,
                    ip_address VARCHAR, port INTEGER DEFAULT 502, slave_id INTEGER DEFAULT 1,
                    protocol VARCHAR DEFAULT 'tcp', baud_rate INTEGER DEFAULT 9600,
                    timeout VARCHAR DEFAULT '1s', measurement_name VARCHAR DEFAULT 'rig_sensors')"""))
            conn.execute(sqlalchemy.text("""
                CREATE TABLE modbus_registers (
                    id SERIAL PRIMARY KEY, device_id INTEGER REFERENCES modbus_devices(id) ON DELETE CASCADE,
                    field_name VARCHAR, register_type VARCHAR DEFAULT 'holding', function_code INTEGER,
                    address INTEGER, data_type VARCHAR DEFAULT 'FLOAT32',
                    byte_order VARCHAR DEFAULT 'ABCD', scale FLOAT DEFAULT 1.0, unit VARCHAR,
                    min_value FLOAT, max_value FLOAT)"""))
            conn.execute(sqlalchemy.text(
                "INSERT INTO modbus_devices (name, device_type, ip_address) "
                "VALUES ('DAQ-10', 'daq10', '10.1.0.191')"))
            conn.execute(sqlalchemy.text(
                "INSERT INTO modbus_registers (device_id, field_name, function_code, address, data_type) "
                "VALUES (1, 'WOB', 3, 11102, 'FLOAT32')"))
        builder.dispose()
        print("  built the previous schema from scratch")

    probe = sqlalchemy.create_engine(target)
    with probe.connect() as conn:
        present = conn.execute(sqlalchemy.text(
            "SELECT count(*) FROM information_schema.columns WHERE table_name='modbus_devices' "
            "AND column_name IN ('poll_interval','generator_slot')")).scalar()
    probe.dispose()
    check("the starting database really is missing the new columns", present == 0, present)

    conf_dir = tempfile.mkdtemp(prefix="startup-order-")
    print("\nStart-up, in the order the launcher runs it")
    first = run("from services.telegraf_sync import sync_telegraf_config; sync_telegraf_config()",
                target, conf_dir)
    check("step 1: the collector configuration is written before the backend starts",
          first.returncode == 0, (first.stderr or "").strip().splitlines()[-1:] )
    check("step 1 wrote a configuration file",
          os.path.exists(os.path.join(conf_dir, "telegraf.conf")))

    second = run("import database, db_models\n"
                 "database.Base.metadata.create_all(bind=database.engine)\n"
                 "database.ensure_well_gto_schema()\n"
                 "database.ensure_power_plant_schema()\n"
                 "database.ensure_timescale_schema(require_extension=False)\n"
                 "print('ok')", target, conf_dir)
    check("step 2: the backend's own migration then runs",
          second.returncode == 0, (second.stderr or "").strip().splitlines()[-1:])

    third = run("from services.telegraf_sync import sync_telegraf_config; sync_telegraf_config()",
                target, conf_dir)
    check("step 3: writing the configuration again is harmless", third.returncode == 0,
          (third.stderr or "").strip().splitlines()[-1:])

    probe = sqlalchemy.create_engine(target)
    with probe.connect() as conn:
        cols = {r[0] for r in conn.execute(sqlalchemy.text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='modbus_devices'"))}
        regs = {r[0] for r in conn.execute(sqlalchemy.text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='modbus_registers'"))}
        zeroed = conn.execute(sqlalchemy.text(
            'SELECT count(*) FROM modbus_registers WHERE "offset" IS DISTINCT FROM 0.0')).scalar()
        slots = conn.execute(sqlalchemy.text(
            "SELECT count(*) FROM modbus_devices WHERE generator_slot IS NOT NULL")).scalar()
    probe.dispose()
    check("the device columns were added", {"poll_interval", "generator_slot"} <= cols)
    check("the register columns were added", {"offset", "raw_min", "raw_max"} <= regs)
    check("existing registers were left at offset 0", zeroed == 0, zeroed)
    check("no existing device was given a generator slot", slots == 0, slots)

    with engine.connect() as conn:
        # Close anything the steps above left connected, or the drop is refused.
        conn.execute(sqlalchemy.text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = 'startup_order_check' AND pid <> pg_backend_pid()"))
        conn.execute(sqlalchemy.text("DROP DATABASE IF EXISTS startup_order_check"))
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
