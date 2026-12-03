# DrillBit Twin (offline Windows edition) with Rig Analytics and Ask DrillBit Twin

Source of the DrillBit Twin rig-monitoring application as installed on the E-1400-7 Windows PC (offline, no Docker).

* `backend/` – FastAPI backend (TimescaleDB/PostgreSQL), Modbus read-only acquisition, Rig Analytics API,
  Ask DrillBit Twin (`services/assistant*.py`, local model only, read-only tools, PDF/CSV reports).
* `frontend/` – React/Vite dashboard (`npm ci && npx vite build`), served by nginx from `frontend/dist`.
* `launcher.py`, `DrillbitTwin start/stop.bat`, `local_ai.py` – Windows launcher, optional local AI (llama.cpp on 127.0.0.1).
* `Claude outputs/DrillbitTwin_LocalAI_Bundle_v1.0.0/` – offline installer for the local AI (scripts and manifest only).

Not in this repository (by design): `config.env` and all passwords, databases (`data/`), logs, the bundled runtimes
(`runtime/`: Python, PostgreSQL, nginx, Telegraf, llama.cpp) and AI model files. Seed passwords must be supplied through
`config.env` (`ADMIN_PASSWORD`, `OPERATOR_PASSWORD`). Model files are obtained through the approved transfer process
listed in `Claude outputs/DrillbitTwin_LocalAI_Bundle_v1.0.0/TO_TRANSFER.txt`.

Safety: Rig Analytics and Ask DrillBit Twin are read-only towards PLCs and rig equipment.

The core app does contain PLC write endpoints (`backend/services/modbus_router.py`: coils, registers, floats, bulk
registers, and the TWINSTOP hooter). They are **disabled unless `MODBUS_WRITE_ENABLED=true`** is set in `config.env`.
When enabled:

* only operator and admin accounts can write;
* writes outside the documented exemption lists (calibration triggers, depth, stroke counters, calibration heights)
  need the Manager PIN (`MANAGER_PIN`) in the `X-Safety-PIN` header, checked server-side; after 5 wrong PINs in
  15 minutes the user is locked out (`PIN_MAX_FAILURES`, `PIN_LOCKOUT_SECONDS`);
* configured register min/max limits apply to single, float and bulk writes;
* every attempt is logged to the `drillbit.modbus.audit` logger.

Settings that hold secrets or switch data sources (`sync_config`, `etp_config`, `analytics_data_mode`,
`mud_pump_config_*`) can only be read or changed through their own role-checked endpoints, not `/preferences`.
