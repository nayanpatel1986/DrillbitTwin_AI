"""
Telegraf Config Sync Engine
Generates telegraf.conf from Modbus device configuration stored in the database,
and restarts the Telegraf container so changes take effect immediately.
"""
import os
import re
import tempfile
from database import SessionLocal
from database import ensure_timescale_schema, ensure_power_plant_schema
from db_models import ModbusDevice

# Path where telegraf.conf is mounted (shared volume between backend and telegraf)
TELEGRAF_CONF_PATH = os.getenv("TELEGRAF_CONF_PATH", "/telegraf-config/telegraf.conf")
# Optional host-visible copy. Leave unset in Docker so generated runtime state does
# not overwrite the source-controlled template under docker/telegraf.
HOST_TELEGRAF_CONF_PATH = os.getenv("TELEGRAF_HOST_CONF_PATH")



def _telemetry_database_url():
    configured = os.getenv("TIMESCALE_DATABASE_URL") or os.getenv("DATABASE_URL")
    if configured:
        return configured.replace("postgresql+psycopg2://", "postgresql://", 1)
    user = os.getenv("POSTGRES_USER")
    password = os.getenv("POSTGRES_PASSWORD")
    host = os.getenv("POSTGRES_HOST", "postgres")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "rig_manager")
    if not user or not password:
        raise RuntimeError("TimescaleDB connection requires DATABASE_URL or PostgreSQL credentials")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}?sslmode=disable"

# Map our DB data types to valid Telegraf inputs.modbus data types
DATA_TYPE_MAP = {
    "FLOAT32": "FLOAT32-IEEE",
    "FLOAT64": "FLOAT64-IEEE",
    "FLOAT16": "FLOAT16-IEEE",
    "INT16": "INT16",
    "INT32": "INT32",
    "INT64": "INT64",
    "UINT16": "UINT16",
    "UINT32": "UINT32",
    "UINT64": "UINT64",
}

# Map our byte_order to valid Telegraf options
BYTE_ORDER_MAP = {
    "ABCD": "ABCD",
    "DCBA": "DCBA",
    "BADC": "BADC",
    "CDAB": "CDAB",
    "AB": "AB",
    "BA": "BA",
}

DAQ10_MUD_VOLUME_FIELDS = {"TANK_1", "TANK_2", "TANK_3", "TRIP_TNK"}

# Generator controllers (CAT EMCP 4.4 power packs). These are read with function code 3 only and
# are never written to. They are kept off the DAQ-10 collection path in three ways: their own
# [[inputs.modbus]] block, their own poll interval, and a processor that only they pass.
GENERATOR_DEVICE_TYPES = {"catpowerpack"}
GENERATOR_SLOTS = ("gs1", "gs2", "gs3", "gs4")
# Slower than the 500 ms drilling cycle: generator electrical and engine values move slowly and the
# drilling feed must not wait behind them.
GENERATOR_DEFAULT_INTERVAL = "5s"


def is_generator_device(device):
    return getattr(device, "device_type", None) in GENERATOR_DEVICE_TYPES


# Devices DrillBit Twin only ever reads. The gas blending skid joins the power packs
# here: both are monitored plant, and neither is ever commanded by this application.
READ_ONLY_DEVICE_TYPES = GENERATOR_DEVICE_TYPES | {"dgb"}


def is_read_only_device(device):
    return getattr(device, "device_type", None) in READ_ONLY_DEVICE_TYPES


def _toml_string(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _build_address_list(address, data_type):
    """Build the address array for a register based on its data type."""
    if data_type in ("FLOAT32", "FLOAT32-IEEE", "INT32", "UINT32"):
        return f"[{address}, {address+1}]"
    elif data_type in ("FLOAT64", "FLOAT64-IEEE", "INT64", "UINT64"):
        return f"[{address}, {address+1}, {address+2}, {address+3}]"
    else:
        return f"[{address}]"


def runtime_field_name(device, register):
    """Return the stable telemetry field used for a configured register.

    DAQ-10 configuration is editable at runtime, so the storage key includes
    its decoding type. The
    API maps this key back to the configured dashboard role, keeping UI field
    names stable after an address, byte order, scale, or type save.
    """
    if device.device_type != "daq10":
        return register.field_name
    # Preserve case so legacy entries such as "AIR PRESSURE SET POINT" and
    # "air pressure set point" remain distinct instead of producing a
    # duplicate Telegraf field name.
    name = re.sub(r"[^A-Za-z0-9_]+", "_", register.field_name.strip()).strip("_")
    data_type = re.sub(r"[^A-Za-z0-9]+", "", register.data_type.upper())
    return f"DAQ10_{name}_{data_type or 'VALUE'}"


# ── Optional: fewer Modbus requests per poll (read-only) ───────────────────────────────────────────────────────────
# Off unless data/modbus_requests.json says {"enabled": true, "max_fill": N}. Written only by modbus_optimize.py after
# a one-shot test read against the real device succeeded. Same registers, same field names, same tags, same scaling:
# the DAQ-10 fields are read in a few larger blocks ("request" style, optimization "max_insert") instead of one request
# per contiguous group. Up to N unused registers between two fields may be read along (and discarded). Read-only:
# function code 3/4 reads only, nothing is ever written to the PLC.
REQUEST_MODE_FILE = "modbus_requests.json"

# ── Optional: run the power packs in their own collector process ──────────────
# Off unless data/collector_split.json says {"enabled": true}. When on, the main configuration
# holds the drilling devices only and a second configuration, telegraf-powerpacks.conf, holds the
# generator controllers. Run with a second collector instance against that file. Each device still
# appears in exactly one configuration, so nothing is polled twice.
SPLIT_MODE_FILE = "collector_split.json"
POWERPACK_CONF_NAME = "telegraf-powerpacks.conf"


def collector_split_enabled():
    path = os.path.join(os.path.dirname(os.path.abspath(TELEGRAF_CONF_PATH)), SPLIT_MODE_FILE)
    try:
        import json
        with open(path, encoding="utf-8") as stream:
            return json.load(stream).get("enabled") is True
    except Exception:
        return False


def request_mode_settings():
    path = os.path.join(os.path.dirname(os.path.abspath(TELEGRAF_CONF_PATH)), REQUEST_MODE_FILE)
    try:
        import json
        with open(path, encoding="utf-8") as stream:
            cfg = json.load(stream)
        fill = int(cfg.get("max_fill", 0))
        if cfg.get("enabled") is True and 1 <= fill <= 120:
            return {"max_fill": fill}
    except Exception:
        pass
    return None


REQUEST_TYPE_MAP = {"FLOAT32": "FLOAT32", "FLOAT64": "FLOAT64", "FLOAT16": "FLOAT16", "INT16": "INT16", "INT32": "INT32",
                    "INT64": "INT64", "UINT16": "UINT16", "UINT32": "UINT32", "UINT64": "UINT64"}


def _request_mode_block(device, holding_regs, input_regs, max_fill):
    """[[inputs.modbus]] body in "request" style for one device, or None when a register cannot be expressed."""
    groups = {}
    for register_name, regs in (("holding", holding_regs), ("input", input_regs)):
        for reg in regs:
            rtype = REQUEST_TYPE_MAP.get(str(reg.data_type).upper().replace("-IEEE", ""))
            bo = BYTE_ORDER_MAP.get(reg.byte_order, "ABCD")
            if rtype is None or len(bo) != 4:
                return None
            groups.setdefault((register_name, bo), []).append((reg, rtype))
    out = ""
    for (register_name, bo), regs in groups.items():
        out += "  [[inputs.modbus.request]]\n"
        out += f"    slave_id = {device.slave_id}\n"
        out += f'    byte_order = "{bo}"\n'
        out += f'    register = "{register_name}"\n'
        out += '    optimization = "max_insert"\n'
        out += f"    optimization_max_register_fill = {int(max_fill)}\n"
        out += "    fields = [\n"
        for reg, rtype in sorted(regs, key=lambda item: item[0].address):
            scale = reg.scale if reg.scale not in (None, 0.0) else 1.0
            # scale is always written so every value is FLOAT64, exactly as in the "register" style
            out += f'      {{ address = {reg.address}, name = "{runtime_field_name(device, reg)}", type = "{rtype}", scale = {float(scale)} }},\n'
        out += "    ]\n\n"
    return out


def _generator_field_rules(device):
    """(field name -> scale, offset, raw band) for one generator device, in register order."""
    rules = []
    for reg in sorted(device.registers, key=lambda r: r.address):
        scale = reg.scale if reg.scale not in (None, 0.0) else 1.0
        offset = float(getattr(reg, "offset", 0.0) or 0.0)
        raw_min = getattr(reg, "raw_min", None)
        raw_max = getattr(reg, "raw_max", None)
        rules.append((
            runtime_field_name(device, reg),
            float(scale),
            offset,
            None if raw_min is None else float(raw_min),
            None if raw_max is None else float(raw_max),
        ))
    return rules


def _starlark_source(rules):
    """Starlark that turns raw controller values into engineering values.

    Written as one function with no loops so it stays readable next to the CAT register table, and
    so a bad reading is dropped rather than scaled into a plausible-looking number.
    """
    body = [
        "# Generated from the Modbus register configuration. Raw controller value -> engineering",
        "# value: value = raw * scale + offset. Readings outside the valid raw band are CAT",
        "# not-available/error codes and are discarded, never scaled.",
        "def apply(metric):",
    ]
    for name, scale, offset, raw_min, raw_max in rules:
        literal = '"%s"' % name.replace("\\", "\\\\").replace('"', '\\"')
        body.append("    if %s in metric.fields:" % literal)
        body.append("        raw = metric.fields[%s]" % literal)
        checks = []
        if raw_min is not None:
            checks.append("raw < %r" % raw_min)
        if raw_max is not None:
            checks.append("raw > %r" % raw_max)
        if checks:
            body.append("        if %s:" % " or ".join(checks))
            body.append("            metric.fields.pop(%s)" % literal)
            body.append("        else:")
            body.append("            metric.fields[%s] = float(raw) * %r + %r" % (literal, scale, offset))
        else:
            body.append("        metric.fields[%s] = float(raw) * %r + %r" % (literal, scale, offset))
    body.append("    if len(metric.fields) == 0:")
    body.append("        return None")
    body.append("    return metric")
    return "\n".join(body)


def _generator_processor_block(devices):
    """Starlark processor(s) for the generator controllers, and nothing else.

    tagpass on device_name means these processors only ever see metrics from the power packs: the
    DAQ-10 metrics are not matched, are not copied, and take no extra work in the pipeline.
    Devices that share identical register scaling share one processor.
    """
    generators = [d for d in devices if is_generator_device(d) and d.ip_address and d.registers]
    if not generators:
        return ""
    grouped = {}
    for device in generators:
        rules = _generator_field_rules(device)
        grouped.setdefault(tuple(rules), []).append(device.name)
    out = ""
    for order, (rules, names) in enumerate(sorted(grouped.items(), key=lambda item: item[1]), start=1):
        name_list = ", ".join('"%s"' % _toml_string(n) for n in sorted(names))
        out += "# ── Generator scaling/offset (read-only transform of collected values) ──\n"
        out += "[[processors.starlark]]\n"
        out += f"  order = {order}\n"
        out += "  source = '''\n"
        out += _starlark_source(list(rules)) + "\n"
        out += "'''\n"
        out += "  [processors.starlark.tagpass]\n"
        out += f"    device_name = [{name_list}]\n\n"
    return out


def generate_telegraf_conf(db, request_mode="auto", scope="all") -> str:
    """Generate collector configuration from the database.

    request_mode: "auto" = data/modbus_requests.json decides; None = classic per-register style; {"max_fill": N} = request
    style with that fill (used by modbus_optimize.py to build a candidate for its test read).
    scope: "all" (every enabled device, the behaviour this has always had), "drilling" (everything
    except the generator controllers) or "generators" (the generator controllers alone). The last
    two are for running the power packs in a collector process of their own.
    """
    if request_mode == "auto":
        request_mode = request_mode_settings()
    
    # ── Agent section (static) ──
    conf = f"""[agent]
  interval = "500ms"
  round_interval = true
  metric_batch_size = 1000
  metric_buffer_limit = 10000
  collection_jitter = "0s"
  flush_interval = "500ms"
  flush_jitter = "0s"
  precision = ""
  hostname = "modbus"
  omit_hostname = false

[[inputs.internal]]
  collect_memstats = true

[[outputs.postgresql]]
  connection = "{_toml_string(_telemetry_database_url())}"
  schema = "telemetry"
  tags_as_jsonb = true
  fields_as_jsonb = true
  timestamp_column_name = "time"
  timestamp_column_type = "timestamp with time zone"
  namepass = ["modbus", "realtime_drilling", "witsml"]
  create_templates = []
  add_column_templates = []

"""
    
    # ── Read all enabled Modbus devices ──
    devices = db.query(ModbusDevice).filter(ModbusDevice.is_enabled == True).all()
    if scope == "drilling":
        devices = [d for d in devices if not is_generator_device(d)]
    elif scope == "generators":
        devices = [d for d in devices if is_generator_device(d)]

    if not devices:
        conf += "# No Modbus devices configured or enabled.\n"
        return conf
    
    for device in devices:
        if not device.ip_address:
            conf += f"# Skipped '{device.name}': no IP address configured\n\n"
            continue
        
        # Group registers by type or function code
        holding_regs = [r for r in device.registers if r.function_code == 3 or (r.function_code is None and r.register_type == "holding")]
        input_regs = [r for r in device.registers if r.function_code == 4 or (r.function_code is None and r.register_type == "input")]
        coil_regs = [r for r in device.registers if r.function_code == 1 or (r.function_code is None and r.register_type == "coil")]
        discrete_regs = [r for r in device.registers if r.function_code == 2 or (r.function_code is None and r.register_type == "discrete")]
        
        if not device.registers:
            conf += f"# Skipped '{device.name}': no registers configured\n\n"
            continue
        
        # ── Device header ──
        conf += f"# ── {device.name} ({device.device_type}) ──\n"
        conf += f"[[inputs.modbus]]\n"
        conf += f'  name = "{device.measurement_name}"\n'
        conf += f'  slave_id = {device.slave_id}\n'
        conf += f'  timeout = "{device.timeout}"\n'
        conf += f'  name_override = "modbus"\n'
        poll_interval = (getattr(device, "poll_interval", None) or "").strip()
        if not poll_interval and is_generator_device(device):
            poll_interval = GENERATOR_DEFAULT_INTERVAL
        if poll_interval:
            # Own interval: this input is gathered on its own schedule, so a slow or unreachable
            # device cannot delay the 500 ms drilling collection.
            conf += f'  interval = "{_toml_string(poll_interval)}"\n'
        request_body = None
        if request_mode and device.device_type == "daq10" and device.protocol == "tcp" and not coil_regs and not discrete_regs:
            request_body = _request_mode_block(device, holding_regs, input_regs, request_mode["max_fill"])
        conf += f'  configuration_type = "{"request" if request_body else "register"}"\n'
        
        if device.protocol == "tcp":
            conf += f'  controller = "tcp://{device.ip_address}:{device.port}"\n'
        else:
            conf += f'  controller = "file:///dev/ttyUSB0"\n'
            conf += f'  baud_rate = {device.baud_rate}\n'
            conf += f'  data_bits = 8\n'
            conf += f'  parity = "N"\n'
            conf += f'  stop_bits = 1\n'
        
        conf += f'\n'
        
        if request_body:
            conf += request_body
            holding_regs, input_regs = [], []   # already in the request definitions above

        raw_mode = is_generator_device(device)

        # ── Holding registers as inline table array ──
        if holding_regs:
            conf += '  holding_registers = [\n'
            for reg in holding_regs:
                dt = DATA_TYPE_MAP.get(reg.data_type, reg.data_type)
                bo = BYTE_ORDER_MAP.get(reg.byte_order, "ABCD")
                scale = reg.scale
                if scale == 0.0:
                    scale = 1.0  # Safety fallback: Telegraf fails on scale=0.0
                # Use 2-char byte_order for 16-bit types, 4-char for 32/64-bit
                if dt in ("INT16", "UINT16", "FLOAT16-IEEE"):
                    bo = bo[:2] if len(bo) >= 2 else bo
                addr = _build_address_list(reg.address, reg.data_type)
                field_name = runtime_field_name(device, reg)
                if raw_mode:
                    # Raw value straight off the controller. Scale, offset and the reserved-value
                    # check are applied together in the Starlark processor below, because an offset
                    # cannot be expressed on the input itself.
                    conf += f'    {{ name = "{field_name}", byte_order = "{bo}", data_type = "{dt}", address = {addr} }},\n'
                else:
                    conf += f'    {{ name = "{field_name}", byte_order = "{bo}", data_type = "{dt}", scale = {scale}, address = {addr} }},\n'
            conf += '  ]\n\n'
        
        # ── Input registers as inline table array ──
        if input_regs:
            conf += '  input_registers = [\n'
            for reg in input_regs:
                dt = DATA_TYPE_MAP.get(reg.data_type, reg.data_type)
                bo = BYTE_ORDER_MAP.get(reg.byte_order, "ABCD")
                scale = reg.scale
                if scale == 0.0:
                    scale = 1.0
                if dt in ("INT16", "UINT16", "FLOAT16-IEEE"):
                    bo = bo[:2] if len(bo) >= 2 else bo
                addr = _build_address_list(reg.address, reg.data_type)
                field_name = runtime_field_name(device, reg)
                if raw_mode:
                    # Raw value straight off the controller. Scale, offset and the reserved-value
                    # check are applied together in the Starlark processor below, because an offset
                    # cannot be expressed on the input itself.
                    conf += f'    {{ name = "{field_name}", byte_order = "{bo}", data_type = "{dt}", address = {addr} }},\n'
                else:
                    conf += f'    {{ name = "{field_name}", byte_order = "{bo}", data_type = "{dt}", scale = {scale}, address = {addr} }},\n'
            conf += '  ]\n\n'
        
        # ── Coils ──
        if coil_regs:
            conf += '  coils = [\n'
            for reg in coil_regs:
                conf += f'    {{ name = "{reg.field_name}", address = [{reg.address}] }},\n'
            conf += '  ]\n\n'
        
        # ── Discrete inputs ──
        if discrete_regs:
            conf += '  discrete_inputs = [\n'
            for reg in discrete_regs:
                conf += f'    {{ name = "{reg.field_name}", address = [{reg.address}] }},\n'
            conf += '  ]\n\n'
        
        # Tags
        conf += f'  [inputs.modbus.tags]\n'
        conf += f'    device_name = "{device.name}"\n'
        conf += f'    device_type = "{device.device_type}"\n'
        conf += f'    rig_id = "E-1400-1"\n'
        if is_generator_device(device) and getattr(device, "generator_slot", None):
            # The slot keeps the four power packs apart downstream even though they publish
            # identical field names.
            conf += f'    generator_slot = "{_toml_string(device.generator_slot)}"\n'
        conf += f'\n'

    conf += _generator_processor_block(devices)

    return conf


def _write_config(path, content):
    """Publish complete UTF-8 configurations so reloaders never read partial writes."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         dir=directory, delete=False) as stream:
            temporary = stream.name
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def sync_telegraf_config():
    """Read DB, generate telegraf.conf, write it, and restart Telegraf container."""
    db = SessionLocal()
    try:
        ensure_timescale_schema()
        # The launcher writes this configuration in its own process before the backend starts, so
        # the device table is read here first. Make sure the columns the models expect are in
        # place rather than relying on the backend having started.
        ensure_power_plant_schema()
        split = collector_split_enabled()
        conf_content = generate_telegraf_conf(db, scope="drilling" if split else "all")

        # Write to the shared volume
        _write_config(TELEGRAF_CONF_PATH, conf_content)

        print(f"TELEGRAF SYNC: Config written to {TELEGRAF_CONF_PATH}"
              f"{' (drilling devices only)' if split else ''}", flush=True)

        powerpack_path = os.path.join(os.path.dirname(os.path.abspath(TELEGRAF_CONF_PATH)),
                                      POWERPACK_CONF_NAME)
        if split:
            _write_config(powerpack_path, generate_telegraf_conf(db, scope="generators"))
            print(f"TELEGRAF SYNC: Power pack config written to {powerpack_path}", flush=True)
        elif os.path.exists(powerpack_path):
            # Split mode was turned off: leave no stale file behind that a second collector could
            # still be reading, which would poll the controllers twice.
            os.replace(powerpack_path, powerpack_path + ".disabled")
            print("TELEGRAF SYNC: Split mode off; power pack config retired", flush=True)
        
        if HOST_TELEGRAF_CONF_PATH:
            try:
                _write_config(HOST_TELEGRAF_CONF_PATH, conf_content)
                print(f"TELEGRAF SYNC: Config also written to {HOST_TELEGRAF_CONF_PATH}", flush=True)
            except Exception as e:
                print(f"TELEGRAF SYNC: Could not write host copy: {e}", flush=True)
        
        # Restart logic removed: The new secure Telegraf Reloader (reloader.sh) 
        # now handles this automatically by watching for file changes.
        print("TELEGRAF SYNC: Config updated. Reloader sidecar will restart Telegraf shortly.", flush=True)
        
    except Exception as e:
        print(f"TELEGRAF SYNC ERROR: {e}", flush=True)
        raise e
    finally:
        db.close()
