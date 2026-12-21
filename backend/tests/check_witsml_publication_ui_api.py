"""Exercise publication APIs against the isolated app and synthetic database."""
import os
import uuid
import requests
from sqlalchemy import create_engine, text
from auth.utils import create_access_token
from services.witsml_dev_access import DEV_DB

if os.getenv('DATABASE_URL') != DEV_DB or os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
    raise SystemExit('Isolated test environment required')
engine = create_engine(DEV_DB)
base = 'http://127.0.0.1:18082'
headers = {'Authorization': 'Bearer ' + create_access_token({'sub': 'witsml-dev-admin'})}
name = 'ui-' + uuid.uuid4().hex[:10]
with engine.connect() as conn:
    well = conn.execute(text("SELECT id FROM wells WHERE api_number='witsml-synthetic-1'")).scalar_one()
root = f'{base}/witsml-dev-admin/publication/wells/{well}'
try:
    assert requests.get(base + '/witsml-dev-admin/publication').status_code == 401
    r = requests.put(root, headers=headers, json={'rig_id': 'rig-b', 'timezone': '+05:30'})
    assert r.status_code == 409, r.text
    r = requests.put(root, headers=headers, json={'rig_id': 'rig-a', 'timezone': 'Asia/Kolkata'})
    assert r.status_code == 400, r.text
    r = requests.put(root, headers=headers, json={'rig_id': 'rig-a', 'timezone': '+05:30'})
    assert r.status_code == 200, r.text
    r = requests.put(root + '/wellbores/' + name, headers=headers, json={'name': name})
    assert r.status_code == 200, r.text
    log = root + '/wellbores/' + name + '/logs/' + name
    r = requests.put(log, headers=headers, json={'name': name})
    assert r.status_code == 200, r.text
    curve = {'source': 'WOH', 'source_unit': 't', 'acquisition_conversion': 'none', 'historian_unit': 't', 'output_unit': 't', 'enabled': True, 'verified': False, 'evidence': ''}
    r = requests.put(log + '/curves/HKLD', headers=headers, json=curve)
    assert r.status_code == 400, r.text
    curve.update(verified=True, evidence='synthetic fixture')
    r = requests.put(log + '/curves/HKLD', headers=headers, json=curve)
    assert r.status_code == 200, r.text
    data = requests.get(base + '/witsml-dev-admin/publication', headers=headers).json()
    assert any(c['wellbore_uid'] == name and c['enabled'] and c['verified'] for c in data['curves'])
    print('Publication API validation and persistence passed against isolated app')
finally:
    with engine.begin() as conn:
        params = {'well': well, 'name': name}
        conn.execute(text('DELETE FROM witsml_dev_curves WHERE well_id=:well AND wellbore_uid=:name'), params)
        conn.execute(text('DELETE FROM witsml_dev_logs WHERE well_id=:well AND wellbore_uid=:name'), params)
        conn.execute(text('DELETE FROM witsml_dev_wellbores WHERE well_id=:well AND uid=:name'), params)
    engine.dispose()
