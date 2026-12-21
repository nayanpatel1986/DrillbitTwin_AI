from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from db_models import ModbusDevice, ModbusRegister, User
from auth.router import get_current_user
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
from services.telegraf_sync import runtime_field_name, sync_telegraf_config, GENERATOR_DEVICE_TYPES, GENERATOR_SLOTS

router = APIRouter(prefix="/modbus-config", tags=["modbus-config"])

DAQ10_MUD_VOLUME_FIELDS = {"TANK_1", "TANK_2", "TANK_3", "TRIP_TNK"}


def normalize_register_for_device(device: ModbusDevice, register_data: dict) -> dict:
    normalized = dict(register_data)
    # We no longer force scale/unit for DAQ10 mud volume fields to allow user configuration
    return normalized



# ── CAT EMCP 4.4 power pack (generator controller) ────────────────────────────
# Register reference: CAT EMCP 4 SCADA Data Links, Appendix A.
# Addresses below are 0-based Modbus addresses; the CAT document numbers them from 1, so the
# comment on each line gives the CAT register number for cross-checking against the manual.
# Engineering value = raw * scale + offset. raw_min/raw_max carry the CAT "not available" band:
# anything above raw_max is a status code, not a measurement, and is discarded.
# FC03 (read holding registers) only - the application never writes to a generator controller.
# Verified against the Cat EMCP 4 SCADA Data Links manual (LEBE0010), Appendix A.
U16_MAX = 64255.0           # CAT: 16-bit values above this are error/not-available codes
U32_MAX = 4211081215.0      # CAT: 32-bit values above this are error/not-available codes
# Power factor is the one channel with a narrower documented range: -1.0 to 1.0 at 1/16384 per
# bit, so the highest valid raw reading is 32768. Allowing the usual 64255 here would let a bad
# reading through as a power factor of up to 2.92.
PF_MAX = 32768.0

CAT_POWERPACK_REGISTERS = [
    # ── Generator output ──────────────────────────────────────────────────────
    {"field_name": "generator_voltage_v",     "register_type": "holding", "function_code": 3, "address": 99,  "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "V",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 100
    {"field_name": "generator_current_a",     "register_type": "holding", "function_code": 3, "address": 100, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "A",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 101
    {"field_name": "generator_frequency_hz",  "register_type": "holding", "function_code": 3, "address": 101, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.0078125,        "offset": 0.0,        "unit": "Hz",   "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 102
    {"field_name": "power_factor",            "register_type": "holding", "function_code": 3, "address": 102, "data_type": "UINT16", "byte_order": "AB",   "scale": 6.103515625e-05,  "offset": -1.0,       "unit": "",     "raw_min": 0.0, "raw_max": PF_MAX},    # CAT 103
    {"field_name": "generator_load_pct",      "register_type": "holding", "function_code": 3, "address": 104, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.0078125,        "offset": -251.0,     "unit": "%",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 105
    {"field_name": "active_power_kw",         "register_type": "holding", "function_code": 3, "address": 105, "data_type": "UINT32", "byte_order": "ABCD", "scale": 0.001,            "offset": -2000000.0, "unit": "kW",   "raw_min": 0.0, "raw_max": U32_MAX},   # CAT 106
    # ── Line voltages and phase currents ──────────────────────────────────────
    {"field_name": "voltage_ry_v",            "register_type": "holding", "function_code": 3, "address": 107, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "V",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 108
    {"field_name": "voltage_yb_v",            "register_type": "holding", "function_code": 3, "address": 108, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "V",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 109
    {"field_name": "voltage_br_v",            "register_type": "holding", "function_code": 3, "address": 109, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "V",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 110
    {"field_name": "current_r_a",             "register_type": "holding", "function_code": 3, "address": 110, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "A",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 111
    {"field_name": "current_y_a",             "register_type": "holding", "function_code": 3, "address": 111, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "A",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 112
    {"field_name": "current_b_a",             "register_type": "holding", "function_code": 3, "address": 112, "data_type": "UINT16", "byte_order": "AB",   "scale": 1.0,              "offset": 0.0,        "unit": "A",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 113
    # ── Power and energy ──────────────────────────────────────────────────────
    {"field_name": "apparent_power_kva",      "register_type": "holding", "function_code": 3, "address": 137, "data_type": "UINT32", "byte_order": "ABCD", "scale": 0.001,            "offset": -2000000.0, "unit": "kVA",  "raw_min": 0.0, "raw_max": U32_MAX},   # CAT 138
    {"field_name": "reactive_power_kvar",     "register_type": "holding", "function_code": 3, "address": 140, "data_type": "UINT32", "byte_order": "ABCD", "scale": 0.001,            "offset": -2000000.0, "unit": "kVAR", "raw_min": 0.0, "raw_max": U32_MAX},   # CAT 141
    {"field_name": "energy_exported_kwh",     "register_type": "holding", "function_code": 3, "address": 143, "data_type": "UINT32", "byte_order": "ABCD", "scale": 1.0,              "offset": 0.0,        "unit": "kWh",  "raw_min": 0.0, "raw_max": U32_MAX},   # CAT 144
    # ── Engine ────────────────────────────────────────────────────────────────
    {"field_name": "fuel_level_pct",          "register_type": "holding", "function_code": 3, "address": 197, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.0078125,        "offset": -251.0,     "unit": "%",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 198
    {"field_name": "engine_oil_temp_c",       "register_type": "holding", "function_code": 3, "address": 198, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.03125,          "offset": -273.0,     "unit": "\u00b0C",   "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 199
    {"field_name": "engine_oil_pressure_kpa", "register_type": "holding", "function_code": 3, "address": 199, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.125,            "offset": 0.0,        "unit": "kPa",  "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 200
    {"field_name": "engine_coolant_temp_c",   "register_type": "holding", "function_code": 3, "address": 200, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.03125,          "offset": -273.0,     "unit": "\u00b0C",   "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 201
    {"field_name": "battery_voltage_v",       "register_type": "holding", "function_code": 3, "address": 201, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.05,             "offset": 0.0,        "unit": "V",    "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 202
    {"field_name": "engine_rpm",              "register_type": "holding", "function_code": 3, "address": 202, "data_type": "UINT16", "byte_order": "AB",   "scale": 0.125,            "offset": 0.0,        "unit": "rpm",  "raw_min": 0.0, "raw_max": U16_MAX},   # CAT 203
    {"field_name": "engine_hours",            "register_type": "holding", "function_code": 3, "address": 203, "data_type": "UINT32", "byte_order": "ABCD", "scale": 0.05,             "offset": 0.0,        "unit": "hrs",  "raw_min": 0.0, "raw_max": U32_MAX},   # CAT 204
]

# GENERATOR_DEVICE_TYPES / GENERATOR_SLOTS are defined in telegraf_sync and imported above, so the
# configuration API and the collector configuration can never disagree about which devices are
# generator controllers.

# ── Default registers per device type ──────────────────────
# ─────────────────────────────────────────────────────────────────────────────
# Dynamic Gas Blending skid (DGB).
#
# Field names follow the P&ID tag of each instrument so a reading can always be
# traced back to the device on the skid.
#
# EVERY ADDRESS BELOW IS A PLACEHOLDER. The skid PLC's own register map has not
# been supplied, so the addresses are sequential stand-ins and must be set from
# that map, per tag, before the PLC is connected. Data type and byte order may
# also need changing to match the PLC. Nothing here is read from the plant until
# that is done.
#
# The skid is monitored only. DrillBit Twin never writes to it.
# ─────────────────────────────────────────────────────────────────────────────
DGB_ANALOGUE = [
    # field_name                      P&ID tag   unit     placeholder address
    ("gas_inlet_pressure_psi",        "PT-101",  "psi",   0),
    ("gas_inlet_temperature_c",       "TT-101",  "\u00b0C",    2),
    ("cascade_inlet_pressure_psi",    "PT-102",  "psi",   4),
    ("skid_outlet_pressure_psi",      "PT-103",  "psi",   6),
    ("skid_outlet_temperature_c",     "TT-102",  "\u00b0C",    8),
    ("heater_outlet_temperature_c",   "TT-103",  "\u00b0C",   10),
    ("heater_control_temperature_c",  "TT-104",  "\u00b0C",   12),
    ("skid_outlet_mass_flow_m3h",     "MFM-101", "m\u00b3/h",  14),
    ("cumulative_gas_flow_m3",        "MFM-101", "m\u00b3",    16),
]

# Each valve reports two separate contacts. Both are read; the state is worked out
# from the pair, so a valve stuck between positions or wired wrong is visible
# rather than silently reported as open or closed.
DGB_VALVES = [
    # prefix                        description                      open tag    closed tag  open addr
    ("esd_101_inlet",               "Gas inlet shut-off ESD-101",    "ZSO-101",  "ZSC-101",   0),
    ("esd_101a_cascade_inlet",      "Cascade inlet ESD-101A",        "ZSO-101",  "ZSC-101",   2),
    ("esd_102_skid_outlet",         "Skid outlet shut-off ESD-102",  "ZSO-104",  "ZSC-104",   4),
    ("bdv_101_blowdown",            "Blowdown BDV-101",              "ZSO-105",  "ZSC-105",   6),
    ("bdv_102_outlet_blowdown",     "Skid outlet blowdown BDV-102",  "ZSO-106",  "ZSC-106",   8),
    ("lcv_101_kod_drain",           "KOD-101 drain LCV-101",         "ZSO-101",  "ZSC-101",  10),
    ("lcv_102_filter_drain",        "Filter CF-101A drain LCV-102",  "ZSO-102",  "ZSC-102",  12),
    ("lcv_103_condensate_drain",    "Condensate tank drain LCV-103", "ZSO-103",  "ZSC-103",  14),
]

DGB_GAS_SKID_REGISTERS = (
    [{"field_name": name, "register_type": "holding", "function_code": 3, "address": addr,
      "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0, "offset": 0.0, "unit": unit}
     for name, tag, unit, addr in DGB_ANALOGUE]
    + [{"field_name": prefix + suffix, "register_type": "discrete", "function_code": 2,
        "address": addr + step, "data_type": "UINT16", "byte_order": "AB",
        "scale": 1.0, "offset": 0.0, "unit": ""}
       for prefix, desc, open_tag, closed_tag, addr in DGB_VALVES
       for suffix, step in (("_open_fb", 0), ("_closed_fb", 1))]
)

# P&ID tag and description per field, for the commissioning sheet and the UI.
DGB_FIELD_NOTES = {name: {"tag": tag, "unit": unit} for name, tag, unit, _ in DGB_ANALOGUE}
for _prefix, _desc, _open, _closed, _a in DGB_VALVES:
    DGB_FIELD_NOTES[_prefix + "_open_fb"] = {"tag": _open, "unit": "", "valve": _desc, "contact": "open"}
    DGB_FIELD_NOTES[_prefix + "_closed_fb"] = {"tag": _closed, "unit": "", "valve": _desc, "contact": "closed"}

DEFAULT_REGISTERS = {
    "engine": [
        {"field_name": "RPM", "register_type": "holding", "address": 0, "data_type": "FLOAT32", "scale": 1.0, "unit": "rpm"},
        {"field_name": "OilPressure", "register_type": "holding", "address": 2, "data_type": "FLOAT32", "scale": 1.0, "unit": "psi"},
        {"field_name": "OilTemperature", "register_type": "holding", "address": 4, "data_type": "FLOAT32", "scale": 1.0, "unit": "°C"},
        {"field_name": "CoolantTemp", "register_type": "holding", "address": 6, "data_type": "FLOAT32", "scale": 1.0, "unit": "°C"},
        {"field_name": "ExhaustTemp", "register_type": "holding", "address": 8, "data_type": "FLOAT32", "scale": 1.0, "unit": "°C"},
        {"field_name": "FuelRate", "register_type": "holding", "address": 10, "data_type": "FLOAT32", "scale": 1.0, "unit": "L/hr"},
        {"field_name": "RunHours", "register_type": "holding", "address": 12, "data_type": "FLOAT32", "scale": 1.0, "unit": "hrs"},
        {"field_name": "LoadPercent", "register_type": "holding", "address": 14, "data_type": "FLOAT32", "scale": 1.0, "unit": "%"},
        {"field_name": "InstFuelCons", "register_type": "holding", "address": 255, "data_type": "UINT16", "scale": 0.05, "unit": "L/hr"},
        {"field_name": "TotalFuelCons", "register_type": "holding", "address": 891, "data_type": "UINT32", "scale": 1.0, "unit": "L"},
        {"field_name": "OverallPowerFactor", "register_type": "holding", "address": 102, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "TotalReactivePower", "register_type": "holding", "address": 140, "data_type": "UINT32", "scale": 1.0, "unit": "kVAR"},
        {"field_name": "TotalPercentKW", "register_type": "holding", "address": 104, "data_type": "UINT16", "scale": 1.0, "unit": "%"},
    ],
    "catpowerpack": CAT_POWERPACK_REGISTERS,
    "dgb": DGB_GAS_SKID_REGISTERS,
    "mudpump": [
        {"field_name": "SPM", "register_type": "holding", "address": 0, "data_type": "FLOAT32", "scale": 1.0, "unit": "spm"},
        {"field_name": "DischargePressure", "register_type": "holding", "address": 2, "data_type": "FLOAT32", "scale": 1.0, "unit": "psi"},
        {"field_name": "LinerSize", "register_type": "holding", "address": 4, "data_type": "FLOAT32", "scale": 1.0, "unit": "in"},
        {"field_name": "Vibration", "register_type": "holding", "address": 6, "data_type": "FLOAT32", "scale": 1.0, "unit": "ips"},
        {"field_name": "MotorCurrent", "register_type": "holding", "address": 8, "data_type": "FLOAT32", "scale": 1.0, "unit": "A"},
    ],
    "bop": [
        {"field_name": "AnnularPressure", "register_type": "holding", "address": 0, "data_type": "FLOAT32", "scale": 1.0, "unit": "psi"},
        {"field_name": "AccumulatorPressure", "register_type": "holding", "address": 2, "data_type": "FLOAT32", "scale": 1.0, "unit": "psi"},
        {"field_name": "ManifoldPressure", "register_type": "holding", "address": 4, "data_type": "FLOAT32", "scale": 1.0, "unit": "psi"},
        {"field_name": "AnnularStatus", "register_type": "coil", "address": 0, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "PipeRamStatus", "register_type": "coil", "address": 1, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "BlindRamStatus", "register_type": "coil", "address": 2, "data_type": "UINT16", "scale": 1.0, "unit": ""},
    ],
    "twinstop": [
        {"field_name": "H1", "register_type": "holding", "function_code": 3, "address": 448, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "H2", "register_type": "holding", "function_code": 3, "address": 464, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "H3", "register_type": "holding", "function_code": 3, "address": 480, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "H4", "register_type": "holding", "function_code": 3, "address": 640, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "H5", "register_type": "holding", "function_code": 3, "address": 656, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "Cal_Reset", "register_type": "coil", "function_code": 5, "address": 483, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "Set_Zero", "register_type": "coil", "function_code": 5, "address": 402, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "Calibrate_At_Known_Height", "register_type": "coil", "function_code": 5, "address": 403, "data_type": "UINT16", "scale": 1.0, "unit": ""},
        {"field_name": "Known_Height", "register_type": "holding", "function_code": 16, "address": 528, "data_type": "FLOAT32", "scale": 1.0, "unit": "ft"},
        {"field_name": "Crownomatic", "register_type": "holding", "function_code": 3, "address": 2306, "data_type": "FLOAT32", "scale": 1.0, "unit": "m", "byte_order": "CDAB", "min_value": 0.0, "max_value": 34.0},
        {"field_name": "Flooromatic", "register_type": "holding", "function_code": 3, "address": 2308, "data_type": "FLOAT32", "scale": 1.0, "unit": "m", "byte_order": "CDAB", "min_value": 0.0, "max_value": 34.0},
        {"field_name": "AlarmOffset", "register_type": "holding", "function_code": 3, "address": 2310, "data_type": "FLOAT32", "scale": 1.0, "unit": "m", "byte_order": "CDAB", "min_value": 0.0, "max_value": 5.0},
        {"field_name": "BH", "register_type": "holding", "function_code": 3, "address": 416, "data_type": "FLOAT32", "scale": 1.0, "unit": "m", "byte_order": "CDAB"},
        {"field_name": "Point1Capture", "register_type": "holding", "function_code": 3, "address": 440, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "Point2Capture", "register_type": "holding", "function_code": 3, "address": 456, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "Point3Capture", "register_type": "holding", "function_code": 3, "address": 472, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "Point4Capture", "register_type": "holding", "function_code": 3, "address": 632, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "Point5Capture", "register_type": "holding", "function_code": 3, "address": 648, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
        {"field_name": "LiveEncounterCount", "register_type": "holding", "function_code": 3, "address": 408, "data_type": "FLOAT32", "scale": 1.0, "unit": "", "byte_order": "CDAB"},
    ],
    # ── DAQ-10: Full register map ───────────────────────────────────────────────
    # Positions 1-2  : Hook Load (WOH / WOB)
    # Positions 3-9  : Mud Pump telemetry (seven channels)
    # Position  10   : Spare AI channel
    # All addresses below are PLACEHOLDER defaults.
    # Configure the real addresses in User Management → Modbus → DAQ-10.
    "daq10": [
        # ── Hook Load ──────────────────────────────────────────────────────────
        {"field_name": "WOH",      "register_type": "holding", "function_code": 3, "address": 1018,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 0.453592, "unit": "ton"},
        {"field_name": "WOB",      "register_type": "holding", "function_code": 3, "address": 11102, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 0.453592, "unit": "ton"},
        # ── Mud Pump ───────────────────────────────────────────────────────────
        {"field_name": "MP1_SPM",  "register_type": "holding", "function_code": 3, "address": 20,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "spm"},
        {"field_name": "MP2_SPM",  "register_type": "holding", "function_code": 3, "address": 22,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "spm"},
        {"field_name": "STROKES1", "register_type": "holding", "function_code": 3, "address": 24,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": ""},
        {"field_name": "STROKES2", "register_type": "holding", "function_code": 3, "address": 26,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": ""},
        {"field_name": "STP_PRS",  "register_type": "holding", "function_code": 3, "address": 28,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "psi"},
        {"field_name": "TOT_STRK", "register_type": "holding", "function_code": 3, "address": 30,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": ""},
        {"field_name": "TOT_SPM",  "register_type": "holding", "function_code": 3, "address": 32,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "spm"},
        # ── Spare ──────────────────────────────────────────────────────────────
        {"field_name": "AI-10",    "register_type": "holding", "function_code": 3, "address": 34,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": ""},
        # ── Rotary Performance ─────────────────────────────────────────────────
        {"field_name": "RPM",      "register_type": "holding", "function_code": 3, "address": 36,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "rpm"},
        {"field_name": "TORQUE",   "register_type": "holding", "function_code": 3, "address": 38,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "kNm"},
        {"field_name": "RAP",      "register_type": "holding", "function_code": 3, "address": 40,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "psi"},
        {"field_name": "TONG_TRQ", "register_type": "holding", "function_code": 3, "address": 42,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "ft-lbf"},
        # ── Gas Monitoring ─────────────────────────────────────────────────────
        {"field_name": "LEL_SS",   "register_type": "holding", "function_code": 3, "address": 2302,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0,       "unit": "%"},
        {"field_name": "LEL_BN",   "register_type": "holding", "function_code": 3, "address": 2300,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0,       "unit": "%"},
        {"field_name": "H2S_SS",   "register_type": "holding", "function_code": 3, "address": 1066,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0,       "unit": "ppm"},
        {"field_name": "H2S_BN",   "register_type": "holding", "function_code": 3, "address": 2304,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0,       "unit": "ppm"},
        # ── Mud Volume ─────────────────────────────────────────────────────────
        {"field_name": "TANK_1",   "register_type": "holding", "function_code": 3, "address": 52,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "m³"},
        {"field_name": "TANK_2",   "register_type": "holding", "function_code": 3, "address": 54,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "m³"},
        {"field_name": "TANK_3",   "register_type": "holding", "function_code": 3, "address": 56,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "m³"},
        {"field_name": "TRIP_TNK", "register_type": "holding", "function_code": 3, "address": 58,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "m³"},
        {"field_name": "TOTAL_VOL", "register_type": "holding", "function_code": 3, "address": 1166, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 0.158987,      "unit": "m³"},
        {"field_name": "FLOW_RT",  "register_type": "holding", "function_code": 3, "address": 60,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "gpm"},
        {"field_name": "FLOW_OUT", "register_type": "holding", "function_code": 3, "address": 62,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "%"},
        {"field_name": "GAIN_LSS", "register_type": "holding", "function_code": 3, "address": 64,    "data_type": "FLOAT32", "byte_order": "ABCD", "scale": 1.0,       "unit": "bbl"},
        # ── Physical Depth (Added as requested) ────────────────────────────────
        {"field_name": "ROP",      "register_type": "holding", "function_code": 3, "address": 1142,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0,       "unit": "ft/hr"},
        {"field_name": "Depth",    "register_type": "holding", "function_code": 3, "address": 1242,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 0.3048,    "unit": "m"},
        {"field_name": "BitDepth", "register_type": "holding", "function_code": 3, "address": 1234,  "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 0.3048,    "unit": "m"},
        {"field_name": "SLIPS_STAT", "register_type": "holding", "function_code": 3, "address": 1202, "data_type": "UINT32", "byte_order": "CDAB", "scale": 1.0},
        {"field_name": "BH",         "register_type": "holding", "function_code": 3, "address": 1100, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0, "unit": "m"},
        {"field_name": "EDMS COUNT", "register_type": "holding", "function_code": 3, "address": 1298, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0},
        {"field_name": "CROWNOMATIC", "register_type": "holding", "function_code": 3, "address": 2306, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0, "unit": "m", "min_value": 0.0, "max_value": 34.0},
        {"field_name": "FLOOROMATIC", "register_type": "holding", "function_code": 3, "address": 2308, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0, "unit": "m", "min_value": 0.0, "max_value": 34.0},
        {"field_name": "ALARAMOFFSET", "register_type": "holding", "function_code": 3, "address": 2310, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0, "unit": "m", "min_value": 0.0, "max_value": 5.0},
        {"field_name": " AIR PRESSURE SET POINT", "register_type": "holding", "function_code": 3, "address": 2318, "data_type": "FLOAT32", "byte_order": "CDAB", "scale": 1.0, "unit": "psi"},
    ],
}


# ── Pydantic Models ───────────────────────────────────────

class RegisterCreate(BaseModel):
    field_name: str
    register_type: str = "holding"
    function_code: Optional[int] = 3
    address: int = 0
    data_type: str = "FLOAT32"
    byte_order: str = "ABCD"
    scale: float = 1.0
    offset: float = 0.0
    unit: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    raw_min: Optional[float] = None
    raw_max: Optional[float] = None


class RegisterResponse(BaseModel):
    id: int
    device_id: int
    field_name: str
    register_type: str
    function_code: Optional[int]
    address: int
    data_type: str
    byte_order: str
    scale: float
    offset: Optional[float] = 0.0
    unit: Optional[str]
    min_value: Optional[float]
    max_value: Optional[float]
    raw_min: Optional[float] = None
    raw_max: Optional[float] = None

    class Config:
        from_attributes = True


class DeviceCreate(BaseModel):
    name: str
    device_type: str = "engine"
    is_enabled: bool = True
    ip_address: Optional[str] = None
    port: int = 502
    slave_id: int = 1
    protocol: str = "tcp"
    baud_rate: int = 9600
    timeout: str = "1s"
    measurement_name: str = "rig_sensors"
    poll_interval: Optional[str] = None
    generator_slot: Optional[str] = None


class DeviceUpdate(DeviceCreate):
    name: Optional[str] = None


class DeviceResponse(BaseModel):
    id: int
    name: str
    device_type: str
    is_enabled: bool
    created_at: Optional[datetime] = None
    ip_address: Optional[str] = None
    port: int
    slave_id: int
    protocol: str
    baud_rate: int
    timeout: str
    measurement_name: str
    poll_interval: Optional[str] = None
    generator_slot: Optional[str] = None
    registers: List[RegisterResponse] = []

    class Config:
        from_attributes = True


def _assign_generator_slot(db, device, requested=None):
    """Give a generator controller its own gs1..gs4 slot.

    The slot is what keeps the four power packs apart everywhere downstream, so it is assigned
    once, is unique, and is never handed to a non-generator device.
    """
    if device.device_type not in GENERATOR_DEVICE_TYPES:
        device.generator_slot = None
        return
    taken = {
        row.generator_slot
        for row in db.query(ModbusDevice).filter(ModbusDevice.id != device.id).all()
        if row.generator_slot
    }
    wanted = (requested or device.generator_slot or "").strip().lower()
    if wanted and wanted not in GENERATOR_SLOTS:
        raise HTTPException(status_code=400, detail=f"Generator slot must be one of {', '.join(GENERATOR_SLOTS)}")
    if wanted and wanted in taken:
        raise HTTPException(status_code=409, detail=f"Generator slot {wanted} is already used by another device")
    if not wanted:
        wanted = next((slot for slot in GENERATOR_SLOTS if slot not in taken), None)
        if wanted is None:
            raise HTTPException(status_code=409, detail="All four generator slots (gs1-gs4) are already in use")
    device.generator_slot = wanted


def require_admin(current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


# ── Device CRUD ────────────────────────────────────────────

@router.get("/", response_model=List[DeviceResponse])
def list_devices(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.query(ModbusDevice).order_by(ModbusDevice.created_at.desc()).all()


@router.post("/", response_model=DeviceResponse)
def create_device(
    device_data: DeviceCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    data_dict = device_data.dict()
    requested_slot = data_dict.pop("generator_slot", None)
    new_device = ModbusDevice(**data_dict)
    db.add(new_device)
    db.flush()
    _assign_generator_slot(db, new_device, requested_slot)

    # Auto-populate default registers
    defaults = DEFAULT_REGISTERS.get(device_data.device_type, [])
    for reg in defaults:
        db.add(ModbusRegister(device_id=new_device.id, **normalize_register_for_device(new_device, reg)))

    db.commit()
    db.refresh(new_device)
    sync_telegraf_config()
    return new_device


@router.put("/{device_id}", response_model=DeviceResponse)
def update_device(
    device_id: int,
    device_data: DeviceUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    changes = device_data.dict(exclude_unset=True)
    requested_slot = changes.pop("generator_slot", None)
    for key, value in changes.items():
        setattr(device, key, value)
    if requested_slot is not None or device.device_type not in GENERATOR_DEVICE_TYPES:
        _assign_generator_slot(db, device, requested_slot)
    db.commit()
    db.refresh(device)
    sync_telegraf_config()
    return device


@router.delete("/{device_id}")
def delete_device(
    device_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    db.delete(device)
    db.commit()
    sync_telegraf_config()
    return {"detail": "Device deleted"}


@router.put("/{device_id}/toggle", response_model=DeviceResponse)
def toggle_device(
    device_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    device.is_enabled = not device.is_enabled
    db.commit()
    db.refresh(device)
    sync_telegraf_config()
    return device


# ── Register CRUD ──────────────────────────────────────────

@router.put("/{device_id}/registers/bulk", response_model=List[RegisterResponse])
def bulk_update_registers(
    device_id: int,
    registers: List[RegisterCreate],
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    device = db.query(ModbusDevice).filter(ModbusDevice.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    db.query(ModbusRegister).filter(ModbusRegister.device_id == device_id).delete()
    new_regs = []
    for r in registers:
        reg_data = normalize_register_for_device(device, r.dict())
        reg = ModbusRegister(device_id=device_id, **reg_data)
        db.add(reg)
        new_regs.append(reg)
    db.commit()
    for r in new_regs:
        db.refresh(r)
    sync_telegraf_config()
    return new_regs

import socket

@router.get("/status")
def get_modbus_status(db: Session = Depends(get_db)):
    """Check connectivity to all enabled Modbus devices via a fast TCP connection ping."""
    devices = db.query(ModbusDevice).filter(ModbusDevice.is_enabled == True).all()
    status_map = {}
    
    for dev in devices:
        if dev.protocol == "tcp" and dev.ip_address:
            try:
                # 0.5 sec timeout for quick polling
                sock = socket.create_connection((dev.ip_address, dev.port), timeout=0.5)
                sock.close()
                status_map[dev.id] = {"connected": True}
            except Exception:
                status_map[dev.id] = {"connected": False}
        else:
            status_map[dev.id] = {"connected": False} # RTU or missing IP
            
    return status_map
def get_daq10_dashboard_mappings(db: Session):
    """
    Retrieves the actual Modbus addresses and device IDs for parameters 
    mapped to the Drilling Twin dashboard roles.
    """
    try:
        daq10 = db.query(ModbusDevice).filter(ModbusDevice.device_type == "daq10").first()
        if not daq10:
            return {}, {}

        dashboard_roles = [
            "HookLoad",          # pos 0  → WOH
            "WeightOnBit",       # pos 1  → WOB
            "SPM1",              # pos 2  → PUMP 1
            "SPM2",              # pos 3  → PUMP 2
            "PumpStrokes1",      # pos 4  → STROKES 1
            "PumpStrokes2",      # pos 5  → STROKES 2
            "StandpipePressure", # pos 6  → STANDPIPE PRESSURE
            "TotalStrokes",      # pos 7  → TOTAL STROKES
            "TotalSPM",          # pos 8  → TOTAL SPM
            "RPM",               # pos 9  → RPM
            "Torque",            # pos 10 → ROTARY TORQUE
            "rap",               # pos 11 → Rig air pressure
            "Pipe Torque",       # pos 12 → TONG TORQUE
            "LELGasSS",          # pos 13 → LEL SS
            "LELGasBN",          # pos 14 → LEL BN
            "H2SGasSS",          # pos 15 → H2S SS
            "H2SGasBN",          # pos 16 → H2S BN
            "PitVolume1",        # pos 17 → TANK 1
            "PitVolume2",        # pos 18 → TANK 2
            "PitVolume3",        # pos 19 → TANK 3
            "TripTank1",         # pos 20 → TRIP TANK
            "FlowRate",          # pos 21 → FLOW IN
            "FlowOutPercent",    # pos 22 → FLOW OUT
            "GainLoss",          # pos 23 → GAIN LOSS
            "Depth",             # pos 24 → Depth
            "BitDepth",          # pos 25 → BitDepth
            "ROP",               # pos 26 → ROP
            "RigActivity",       # pos 27 → RIG ACTIVITY
            "SLIPS_STAT",        # pos 28 → SLIP STATUS
            "TotalVolume",       # pos 29 → TOTAL VOLUME (Added at end to avoid shifting)
            "BlockPosition",     # pos 30 → Block Position / BH
        ]
        
        mappings = {}
        units = {}
        # Get registers in order of creation/ID to match the roles
        regs = db.query(ModbusRegister).filter(ModbusRegister.device_id == daq10.id).order_by(ModbusRegister.id).all()
        
        name_to_role = {
            "WOH": "HookLoad",
            "WOB": "WeightOnBit",
            "PUMP1": "SPM1",
            "MP1_SPM": "SPM1",
            "PUMP2": "SPM2",
            "MP2_SPM": "SPM2",
            "STROKES1": "PumpStrokes1",
            "STROKES2": "PumpStrokes2",
            "STP_PRS": "StandpipePressure",
            "TOT_STRK": "TotalStrokes",
            "TOT_SPM": "TotalSPM",
            "RPM": "RPM",
            "TORQUE": "Torque",
            "RAP": "rap",
            "AIR_PRESSURE": "rap",
            "AIRPRESSURE": "rap",
            "RIG_AIR_PRESSURE": "rap",
            "TONG_TRQ": "Pipe Torque",
            "LEL_SS": "LELGasSS",
            "LEL_BN": "LELGasBN",
            "H2S_SS": "H2SGasSS",
            "H2S_BN": "H2SGasBN",
            "TANK_1": "PitVolume1",
            "TANK_2": "PitVolume2",
            "TANK_3": "PitVolume3",
            "TRIP_TNK": "TripTank1",
            "FLOW_IN": "FlowRate",
            "FLOW_RT": "FlowRate",
            "FLOW_OUT": "FlowOutPercent",
            "GAIN_LSS": "GainLoss",
            "TOTAL_VOL": "TotalVolume",
            "DEPTH": "Depth",
            "BITDEPTH": "BitDepth",
            "ROP": "ROP",
            "SLIPS_STAT": "SLIPS_STAT",
            "BH": "BlockPosition",
            "ACTIVITY": "RigActivity",
            "RIG_ACTIVITY": "RigActivity",
            "CROWNOMATIC": "Crownomatic",
            "FLOOROMATIC": "Flooromatic",
            "FLOROMATIC": "Flooromatic",
            "ALARAMOFFSET": "AlarmOffset",
            "ALARM_OFFSET": "AlarmOffset",
        }

        # First pass: map by name
        mapped_indices = set()
        for i, reg in enumerate(regs):
            name_clean = reg.field_name.strip().upper().replace(" ", "_")
            
            # Smart matching for Air Pressure (e.g. "AIR PRESSURE", "AIR PRESSURE SET POINT", etc.)
            if ("AIR" in name_clean) and ("PRESS" in name_clean or "PRS" in name_clean):
                if ("SET" in name_clean) or ("POINT" in name_clean) or ("SP" in name_clean):
                    key = "AirPressureSetPoint"
                else:
                    key = "rap"
            elif name_clean in name_to_role:
                key = name_to_role[name_clean]
            else:
                continue
                
            mappings[runtime_field_name(daq10, reg)] = key
            units[f"{key}_LABEL"] = reg.field_name
            units[f"{key}_ADDR"] = reg.address
            units[f"{key}_DEV"] = reg.device_id
            if reg.unit:
                units[f"{key}_UNIT"] = reg.unit
            mapped_indices.add(i)

        # Second pass: fallback to index-based for any unmapped registers
        for i, reg in enumerate(regs):
            if i in mapped_indices:
                continue
            if i < len(dashboard_roles):
                key = dashboard_roles[i]
                if key not in mappings.values():
                    mappings[runtime_field_name(daq10, reg)] = key
                    units[f"{key}_LABEL"] = reg.field_name
                    units[f"{key}_ADDR"] = reg.address
                    units[f"{key}_DEV"] = reg.device_id
                    if reg.unit:
                        units[f"{key}_UNIT"] = reg.unit
                    
        return mappings, units
    except Exception as exc:
        print(f"DAQ-10 dynamic mapping error: {exc}", flush=True)
        return {}, {}
