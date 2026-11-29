"""Legacy import compatibility. Live telemetry is stored in TimescaleDB."""

from services.timescale import TimescaleWrapper

InfluxWrapper = TimescaleWrapper
