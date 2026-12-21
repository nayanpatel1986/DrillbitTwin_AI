"""Prepare EnerTwin readings for the existing Edge Sync transport, disabled by default."""
from datetime import datetime
import math
import os


def enqueue_verified(transport, observed_at, readings):
    """Accept approved units/field selection from a future historian feed, never a web request."""
    if os.environ.get("ENERTWIN_CENTRAL_SYNC_ENABLED") != "1":
        return False
    if not isinstance(observed_at, datetime) or observed_at.utcoffset() is None:
        raise ValueError("An actual source timestamp with timezone is required")
    if len(readings) > 64:
        raise ValueError("EnerTwin sync field limit")
    payload = {}
    for field, value in readings.items():
        if not isinstance(field, str) or not field.strip() or len(field) > 128:
            raise ValueError("Invalid EnerTwin sync field")
        if type(value) is bool or (type(value) in {int, float} and math.isfinite(value)):
            payload["enertwin." + field] = value
    if not payload:
        return False
    transport.enqueue_telemetry(payload, now_ms=int(observed_at.timestamp() * 1000))
    return True
