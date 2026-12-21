"""HTTP checks against the disposable localhost development service only."""
import os
import sys
import uuid
import requests
from sqlalchemy import create_engine, text

DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
if os.getenv('DATABASE_URL') != DEV_DB:
    raise SystemExit('Development database required')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from auth.utils import create_access_token

engine = create_engine(DEV_DB)
suffix = uuid.uuid4().hex[:12]
admin, viewer, rig, client = ('adm-' + suffix, 'viewer-' + suffix, 'rig-' + suffix, 'client-' + suffix)
base = 'http://127.0.0.1:18081/witsml-dev-admin'
old, new = 'isolated-old-password', 'isolated-new-password'
try:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users(username,email,hashed_password,role,is_active) VALUES "
                          "(:a,:ae,'unused','admin',true),(:v,:ve,'unused','viewer',true)"),
                     {'a': admin, 'ae': admin + '@example.invalid', 'v': viewer, 've': viewer + '@example.invalid'})
    ah = {'Authorization': 'Bearer ' + create_access_token({'sub': admin})}
    vh = {'Authorization': 'Bearer ' + create_access_token({'sub': viewer})}
    assert requests.get(base + '/rigs', timeout=5).status_code == 401
    assert requests.get(base + '/rigs', headers=vh, timeout=5).status_code == 403
    assert requests.get(base + '/client-activity', timeout=5).status_code == 401
    assert requests.get(base + '/client-activity', headers=vh, timeout=5).status_code == 403
    assert requests.put(base + '/client-activity/timeout', headers=vh,
                        json={'timeout_seconds': 600}, timeout=5).status_code == 403
    assert requests.get(base + '/publication-freshness', timeout=5).status_code == 401
    assert requests.get(base + '/publication-freshness', headers=vh, timeout=5).status_code == 403
    freshness = requests.get(base + '/publication-freshness', headers=ah, timeout=5)
    assert freshness.status_code == 200, freshness.text
    assert freshness.json()['plc_connection'] == 'unknown'
    assert freshness.json()['latest_sample_at'] and freshness.json()['logs']
    r = requests.put(base + '/rigs/' + rig, headers=ah, json={'name': 'Synthetic rig', 'rig_type': 'test'}, timeout=5)
    assert r.status_code == 200, r.text
    r = requests.post(base + '/clients/' + client, headers=ah, json={'password': old, 'rig_ids': [rig]}, timeout=10)
    assert r.status_code == 201 and old not in r.text, r.text
    assert requests.get('http://127.0.0.1:18081/witsml?wsdl', auth=(client, old), timeout=10).status_code == 200
    r = requests.post(base + '/clients/' + client + '/rotate', headers=ah, json={'password': new}, timeout=10)
    assert r.status_code == 200 and new not in r.text, r.text
    assert requests.get('http://127.0.0.1:18081/witsml?wsdl', auth=(client, old), timeout=10).status_code == 401
    assert requests.get('http://127.0.0.1:18081/witsml?wsdl', auth=(client, new), timeout=10).status_code == 200
    assert requests.post(base + '/clients/' + client + '/revoke', headers=ah, timeout=5).status_code == 200
    assert requests.get('http://127.0.0.1:18081/witsml?wsdl', auth=(client, new), timeout=10).status_code == 401
    with engine.connect() as conn:
        events = conn.execute(text('SELECT action,target FROM witsml_dev_admin_audit WHERE actor=:actor'), {'actor': admin}).all()
        assert len(events) == 4 and old not in str(events) and new not in str(events)
        access = conn.execute(text('SELECT client_id,peer,method,path,http_status FROM witsml_dev_access_audit WHERE client_id=:client'), {'client': client}).all()
        assert access and old not in str(access) and new not in str(access)
    print('Admin/viewer enforcement, rig creation, client rotation, revocation and redacted management audit passed')
finally:
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM witsml_dev_admin_audit WHERE actor=:a'), {'a': admin})
        conn.execute(text('DELETE FROM witsml_dev_grants WHERE username=:u'), {'u': client})
        conn.execute(text('DELETE FROM witsml_dev_clients WHERE username=:u'), {'u': client})
        conn.execute(text('DELETE FROM witsml_dev_rigs WHERE id=:r'), {'r': rig})
        conn.execute(text('DELETE FROM users WHERE username IN (:a,:v)'), {'a': admin, 'v': viewer})
    engine.dispose()
