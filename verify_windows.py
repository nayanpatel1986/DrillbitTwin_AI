"""Read-only smoke checks against the running Windows package."""
from datetime import timedelta
import json
import os
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests
from sqlalchemy import text
import launcher

config = launcher.environment()
base = launcher.URL
response = requests.get(base + '/login', timeout=10)
response.raise_for_status()
assert '<html' in response.text.lower()
scripts = re.findall(r'<script[^>]+src="([^"]+)"', response.text)
assert scripts and all('/src/' not in path for path in scripts), 'Frontend is not a production build'
for path in scripts:
    asset = requests.get(base + path, timeout=20)
    asset.raise_for_status()
    assert 'html' not in asset.headers.get('Content-Type', ''), 'Missing compiled JavaScript'
health = requests.get(base + '/api/health', timeout=10)
health.raise_for_status()
assert health.json()['live_mode'] is True

from database import SessionLocal, engine
from db_models import User, Well, ModbusDevice
from auth.utils import create_access_token

with SessionLocal() as db:
    user = db.query(User).filter(User.role == 'admin').first()
    assert user is not None, 'No restored administrator account'
    token = create_access_token({'sub': user.username})
    counts = {'users': db.query(User).count(), 'wells': db.query(Well).count(),
              'modbus_devices': db.query(ModbusDevice).count()}
headers = {'Authorization': 'Bearer ' + token}
login = requests.post(base + '/api/auth/login', data={
    'username': config.get('ADMIN_USERNAME', 'Drillbit_Twin'),
    'password': config.get('ADMIN_PASSWORD', 'Ongc@123'),
}, timeout=15)
login.raise_for_status()
assert login.json().get('access_token'), 'Login did not return a token'
with engine.connect() as connection:
    version = connection.execute(text(
        "SELECT extversion FROM pg_extension WHERE extname='timescaledb'"
    )).scalar_one_or_none()
    assert version, 'TimescaleDB extension is not active'
    latest = connection.execute(text("SELECT max(time) FROM telemetry.modbus")).scalar_one_or_none()
    assert latest is not None, 'No migrated Modbus history'
response = requests.get(base + '/api/rig/history-range', headers=headers, params={
    'start': (latest - timedelta(hours=2)).isoformat(),
    'stop': (latest + timedelta(seconds=1)).isoformat(),
}, timeout=120)
response.raise_for_status()
result = response.json()
assert result, 'History endpoint returned no rows'
print(json.dumps({'health': health.json(), 'restored': counts,
                  'timescale_version': version,
                  'latest_history_utc': latest.isoformat(),
                  'history_response_type': type(result).__name__,
                  'history_items': len(result)}, indent=2))
