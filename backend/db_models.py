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
    unit = Column(String, nullable=True)                  # e.g. "rpm", "psi", "spm"
    
    # Safety Limits (Industrial Risk Protection)
    min_value = Column(Float, nullable=True)
    max_value = Column(Float, nullable=True)

    device = relationship("ModbusDevice", back_populates="registers")


class SystemPreference(Base):
    __tablename__ = "system_preferences"

    key = Column(String, primary_key=True, index=True)
    value = Column(String)  # JSON serialized string
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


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
