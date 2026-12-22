from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Float, DateTime, Enum
from sqlalchemy.orm import relationship
from database import Base
from datetime import datetime
import enum

class UserRole(str, enum.Enum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    email = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    role = Column(String, default=UserRole.VIEWER)
    is_active = Column(Boolean, default=True)

class WellStatus(str, enum.Enum):
    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"
    SUSPENDED = "suspended"

class Well(Base):
    __tablename__ = "wells"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    api_number = Column(String, unique=True, index=True)
    operator = Column(String)
    start_date = Column(DateTime, default=datetime.utcnow)
    end_date = Column(DateTime, nullable=True)
    status = Column(String, default=WellStatus.PLANNED)
    description = Column(String, nullable=True)
    rig_id = Column(String, nullable=True, index=True)
    planned_td = Column(Float, nullable=True)
    active_gto_id = Column(Integer, nullable=True)


class WitsmlWellAssignment(Base):
    __tablename__ = 'witsml_well_assignments'

    id = Column(Integer, primary_key=True)
    device_name = Column(String, nullable=False, index=True)
    well_id = Column(Integer, ForeignKey('wells.id', ondelete='RESTRICT'), nullable=False, index=True)
    wellbore_uid = Column(String, nullable=False)
    starts_at = Column(DateTime(timezone=True), nullable=False)
    ends_at = Column(DateTime(timezone=True), nullable=True)


class WellGTO(Base):
    __tablename__ = "well_gto"
    id = Column(Integer, primary_key=True, index=True)
    well_id = Column(Integer, ForeignKey("wells.id", ondelete="CASCADE"), index=True, nullable=False)
    rig_id = Column(String, nullable=False, index=True)
    gto_number = Column(String, nullable=False)
    gto_version = Column(String, nullable=False)
    is_active = Column(Boolean, default=False, index=True)
    status = Column(String, default="draft")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    sections = relationship("WellGTOSection", cascade="all, delete-orphan")
    formations = relationship("WellGTOFormationPressure", cascade="all, delete-orphan")
    targets = relationship("WellGTOTargetParameter", cascade="all, delete-orphan")


class WellGTOSection(Base):
    __tablename__ = "well_gto_sections"
    id = Column(Integer, primary_key=True)
    gto_id = Column(Integer, ForeignKey("well_gto.id", ondelete="CASCADE"), index=True, nullable=False)
    section_name = Column(String, nullable=False)
    depth_from = Column(Float, nullable=False)
    depth_to = Column(Float, nullable=False)
    hole_size = Column(Float, nullable=False)
    bit_size = Column(Float, nullable=False)
    casing_size = Column(Float, nullable=True)
    casing_shoe_depth = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WellGTOFormationPressure(Base):
    __tablename__ = "well_gto_formations_pressure"
    id = Column(Integer, primary_key=True)
    gto_id = Column(Integer, ForeignKey("well_gto.id", ondelete="CASCADE"), index=True, nullable=False)
    formation_name = Column(String, nullable=False)
    formation_top_depth = Column(Float, nullable=False)
    formation_bottom_depth = Column(Float, nullable=False)
    lithology = Column(String, nullable=True)
    mud_weight = Column(Float, nullable=False)
    pore_pressure = Column(Float, nullable=True)
    fracture_gradient = Column(Float, nullable=True)
    ecd_limit = Column(Float, nullable=True)
    safe_mud_window = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WellGTOTargetParameter(Base):
    __tablename__ = "well_gto_target_parameters"
    id = Column(Integer, primary_key=True)
    gto_id = Column(Integer, ForeignKey("well_gto.id", ondelete="CASCADE"), index=True, nullable=False)
    depth_from = Column(Float, nullable=False)
    depth_to = Column(Float, nullable=False)
    target_wob_min = Column(Float, nullable=True)
    target_wob_max = Column(Float, nullable=True)
    target_rpm_min = Column(Float, nullable=True)
    target_rpm_max = Column(Float, nullable=True)
    target_flow_min = Column(Float, nullable=True)
    target_flow_max = Column(Float, nullable=True)
    target_spp_min = Column(Float, nullable=True)
    target_spp_max = Column(Float, nullable=True)
    target_rop = Column(Float, nullable=True)
    torque_limit = Column(Float, nullable=True)
    max_trip_speed = Column(Float, nullable=True)
    expected_trouble_zone = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ModbusDevice(Base):
    __tablename__ = "modbus_devices"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)                     # e.g. "Engine 1", "Mud Pump 1"
    device_type = Column(String)                          # "engine", "mudpump", "bop"
    is_enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Modbus connection
    ip_address = Column(String, nullable=True)            # e.g. "192.168.1.10"
    port = Column(Integer, default=502)
    slave_id = Column(Integer, default=1)
    protocol = Column(String, default="tcp")              # tcp or rtu
    baud_rate = Column(Integer, default=9600)              # for RTU
    timeout = Column(String, default="1s")

    # Telegraf measurement
    measurement_name = Column(String, default="rig_sensors")


    # Collection interval for this device alone, e.g. "5s". Empty = the collector's global
    # interval (500 ms), which is what every device configured today uses.
    poll_interval = Column(String, nullable=True)

    # Which generator slot this device feeds on the Gen Set / Energy pages: "gs1".."gs4".
    # Empty for every non-generator device, so nothing else changes behaviour.
    generator_slot = Column(String, nullable=True, index=True)

    # Relationship
    registers = relationship("ModbusRegister", back_populates="device", cascade="all, delete-orphan", order_by="ModbusRegister.id")


class ModbusRegister(Base):
    __tablename__ = "modbus_registers"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("modbus_devices.id", ondelete="CASCADE"), index=True)
    field_name = Column(String)                           # e.g. "RPM", "OilPressure", "SPM"
    register_type = Column(String, default="holding")     # holding, input, coil, discrete
    function_code = Column(Integer, nullable=True)        # 01, 02, 03, 04, 05, 06, 15, 16
    address = Column(Integer)                             # Modbus register address
    data_type = Column(String, default="FLOAT32")         # UINT16, INT16, FLOAT32, etc.
    byte_order = Column(String, default="ABCD")           # ABCD, DCBA, BADC, CDAB
    scale = Column(Float, default=1.0)
    # Engineering value = raw * scale + offset. CAT EMCP 4.4 publishes several channels with a
    # non-zero offset (coolant/oil temperature -273, load and fuel level -251, power factor -1,
    # active/apparent/reactive power -2000000). Default 0.0 keeps every existing register unchanged.
    offset = Column(Float, default=0.0, nullable=True)
    unit = Column(String, nullable=True)                  # e.g. "rpm", "psi", "spm"
    
    # Safety Limits (Industrial Risk Protection)
    min_value = Column(Float, nullable=True)
    max_value = Column(Float, nullable=True)

    # Valid RAW band straight off the controller, before scale/offset. CAT EMCP 4.4 publishes
    # "not available" and "error" codes at the top of each range (65535/65534... for 16-bit,
    # 4294967295... for 32-bit). A raw reading outside this band is discarded instead of scaled,
    # so the page shows no value rather than a fabricated one. NULL = no band, nothing discarded.
    raw_min = Column(Float, nullable=True)
    raw_max = Column(Float, nullable=True)

    device = relationship("ModbusDevice", back_populates="registers")


class SystemPreference(Base):
    __tablename__ = "system_preferences"

    key = Column(String, primary_key=True, index=True)
    value = Column(String)  # JSON serialized string
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PlcWriteAudit(Base):
    """Every value DrillBit Twin was asked to send to a PLC: stored before the command goes out."""
    __tablename__ = "plc_write_audit"

    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    username = Column(String, index=True)
    device_id = Column(Integer, nullable=True)
    device_name = Column(String, nullable=True)
    action = Column(String)
    address = Column(Integer, nullable=True)
    field_name = Column(String, nullable=True)
    value = Column(String)
    outcome = Column(String)                               # requested, sent, failed
    detail = Column(String, nullable=True)


class RigMessage(Base):
    __tablename__ = "rig_messages"

    id = Column(Integer, primary_key=True, index=True)
    message_type = Column(String, default="general", index=True)
    priority = Column(String, default="normal", index=True)
    subject = Column(String, nullable=True)
    body = Column(String, nullable=False)
    status = Column(String, default="sent", index=True)
    sender_username = Column(String, nullable=False, index=True)
    acknowledged_by = Column(String, nullable=True)
    reply_text = Column(String, nullable=True)
    replied_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    acknowledged_at = Column(DateTime, nullable=True)
    replied_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ── Power plant (CAT EMCP 4.4) edge analytics ─────────────────────────────────
# Runtime and energy are accumulated on the edge server, never in the browser, and are written
# here so a server restart continues the same totals instead of starting again from zero.

class GeneratorStateSpan(Base):
    """One closed period of a single operating state for one generator slot.

    Spans never overlap: a slot has at most one open span (ended_at NULL) at any time, and a new
    span is only opened after the previous one has been closed at the same instant.
    """
    __tablename__ = "generator_state_spans"

    id = Column(Integer, primary_key=True, index=True)
    slot = Column(String, index=True, nullable=False)          # gs1..gs4
    device_name = Column(String, nullable=True)                # device this slot was reading
    state = Column(String, index=True, nullable=False)         # running_loaded / running_unloaded /
                                                               # running_low_load / stopped / unknown
    started_at = Column(DateTime, index=True, nullable=False)  # UTC
    ended_at = Column(DateTime, index=True, nullable=True)     # UTC, NULL while the span is open
    seconds = Column(Float, default=0.0)                       # closed duration, seconds
    energy_kwh = Column(Float, default=0.0)                    # energy accumulated inside this span
    mean_load_pct = Column(Float, nullable=True)
    samples = Column(Integer, default=0)


class GeneratorRuntimeTotal(Base):
    """Running totals per slot, carried across restarts."""
    __tablename__ = "generator_runtime_totals"

    slot = Column(String, primary_key=True, index=True)
    device_name = Column(String, nullable=True)
    running_loaded_s = Column(Float, default=0.0)
    running_unloaded_s = Column(Float, default=0.0)
    running_low_load_s = Column(Float, default=0.0)
    stopped_s = Column(Float, default=0.0)
    unknown_s = Column(Float, default=0.0)
    energy_kwh = Column(Float, default=0.0)
    # The controller's own cumulative energy counter, carried forward across rollover and reset.
    # Kept separate from the integrated figure above so the two can be compared at commissioning.
    counter_energy_kwh = Column(Float, default=0.0)
    last_energy_counter = Column(Float, nullable=True)
    counter_resets = Column(Integer, default=0)
    counter_rollovers = Column(Integer, default=0)
    # Number of times this generator has gone from not running to running.
    starts = Column(Integer, default=0)
    # A state has to hold for the configured confirmation time before it is recorded. The candidate
    # is kept here so a restart in the middle of one does not lose it.
    pending_state = Column(String, nullable=True)
    pending_since = Column(DateTime, nullable=True)
    # Active power from the previous sample. Energy over an interval is credited at the power that
    # was known to be held across it, matching the rule that a reading stands until a newer one
    # contradicts it. Integrating with the newer reading instead would charge a shutdown's final
    # interval at zero and quietly lose that energy.
    last_power_kw = Column(Float, default=0.0)
    last_state = Column(String, nullable=True)
    last_sample_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
