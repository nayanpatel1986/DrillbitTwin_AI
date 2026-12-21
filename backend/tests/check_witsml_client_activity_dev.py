"""Isolated HTTP + separate Zeep process checks for SOAP client activity."""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from sqlalchemy import create_engine, text
from zeep import Client
from zeep.transports import Transport

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
if os.getenv('DATABASE_URL') != DB:
    raise SystemExit('Disposable development database required')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth.utils import create_access_token
from services.witsml_dev_admin import activity_state

now = datetime.now(timezone.utc)
assert activity_state(now, None, None, 0, 300) == 'No requests received'
assert activity_state(now, now - timedelta(minutes=10), None, 1, 300) == 'Inactive'
base = 'http://127.0.0.1:18081'
admin = {'Authorization': 'Bearer ' + create_access_token({'sub': 'witsml-dev-admin'})}
username = 'activity-' + uuid.uuid4().hex[:10]
password = 'synthetic-activity-password'
engine = create_engine(DB)
failure_id = None


def activity():
    response = requests.get(base + '/witsml-dev-admin/client-activity', headers=admin, timeout=5)
    assert response.status_code == 200, response.text
    return response.json()


try:
    assert requests.get(base + '/witsml-dev-admin/client-activity', timeout=5).status_code == 401
    created = requests.post(base + '/witsml-dev-admin/clients/' + username, headers=admin,
        json={'password': password, 'rig_ids': ['rig-b']}, timeout=5)
    assert created.status_code == 201, created.text
    entry = next(c for c in activity()['clients'] if c['username'] == username)
    assert entry['status'] == 'No requests received' and entry['last_operation'] is None

    session = requests.Session()
    session.auth = (username, password)
    client = Client(base + '/witsml?wsdl', transport=Transport(session=session, timeout=10))
    query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
             '<log uidWell="well-6" uidWellbore="synthetic-bore" uid="synthetic-log">'
             '<startDateTimeIndex>2026-01-01T00:00:02Z</startDateTimeIndex>'
             '<endDateTimeIndex>2026-01-01T00:00:04Z</endDateTimeIndex><logData/></log></logs>')
    result = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query,
        OptionsIn='returnElements=all', CapabilitiesIn='')
    assert result.Result == 1
    state = activity()
    entry = next(c for c in state['clients'] if c['username'] == username)
    assert entry['status'] == 'Recently active' and entry['last_operation'] == 'WMLS_GetFromStore'
    assert entry['last_result'] == '1' and entry['last_log_sample_count'] == 1
    assert entry['last_log_data_at'] and state['status'] == 'Recently active'
    prior_success = entry['last_success_at']
    denied = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query.replace('well-6', 'well-5'),
        OptionsIn='returnElements=all', CapabilitiesIn='')
    assert denied.Result == -414
    entry = next(c for c in activity()['clients'] if c['username'] == username)
    assert entry['last_result'] == '-414' and entry['last_success_at'] == prior_success
    assert entry['last_log_sample_count'] == 1

    empty_query = query.replace('2026-01-01T00:00:02Z', '2099-01-01T00:00:02Z').replace(
        '2026-01-01T00:00:04Z', '2099-01-01T00:00:04Z')
    empty = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=empty_query,
        OptionsIn='returnElements=all', CapabilitiesIn='')
    assert empty.Result == 1
    entry = next(c for c in activity()['clients'] if c['username'] == username)
    assert entry['last_log_data_at'] and entry['last_log_sample_count'] == 0, entry

    bad = requests.get(base + '/witsml?wsdl', auth=(username, 'wrong-password'), timeout=5)
    assert bad.status_code == 401
    with engine.connect() as conn:
        failure_id = conn.execute(text('SELECT max(id) FROM witsml_dev_access_audit WHERE http_status=401')).scalar_one()
    state = activity()
    assert state['status'] == 'Authentication failed' and state['recent_auth_failures'] >= 1
    assert state['last_auth_failure_at']

    changed = requests.put(base + '/witsml-dev-admin/client-activity/timeout', headers=admin,
        json={'timeout_seconds': 5}, timeout=5)
    assert changed.status_code == 200 and activity()['timeout_seconds'] == 5
    with engine.begin() as conn:
        conn.execute(text("UPDATE witsml_dev_access_audit SET occurred_at=now()-interval '10 seconds' WHERE client_id=:user"),
                     {'user': username})
    entry = next(c for c in activity()['clients'] if c['username'] == username)
    assert entry['status'] == 'Inactive' and entry['last_success_at'] and entry['last_log_sample_count'] == 0
    assert requests.put(base + '/witsml-dev-admin/client-activity/timeout', headers=admin,
        json={'timeout_seconds': 4}, timeout=5).status_code == 422
    print('PASS: no requests, recently active, auth failed, inactive, timeout persistence and log sample count')
finally:
    requests.put(base + '/witsml-dev-admin/client-activity/timeout', headers=admin,
        json={'timeout_seconds': 300}, timeout=5)
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM witsml_dev_access_audit WHERE client_id=:user'), {'user': username})
        if failure_id is not None:
            conn.execute(text('DELETE FROM witsml_dev_access_audit WHERE id=:id AND client_id IS NULL AND http_status=401'),
                         {'id': failure_id})
        conn.execute(text('DELETE FROM witsml_dev_grants WHERE username=:user'), {'user': username})
        conn.execute(text('DELETE FROM witsml_dev_clients WHERE username=:user'), {'user': username})
    engine.dispose()
