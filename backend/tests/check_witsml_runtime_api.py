"""Check managed lifecycle through the isolated full-app management API."""
import os
import time
import requests
from auth.utils import create_access_token

if os.getenv('DATABASE_URL') != 'postgresql://witsmltest@127.0.0.1:25432/postgres' or os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
    raise SystemExit('Isolated development environment required')
root = 'http://127.0.0.1:18082'
headers = {'Authorization': 'Bearer ' + create_access_token({'sub': 'witsml-dev-admin'})}
assert requests.get(root+'/witsml-dev-admin/runtime', timeout=5).status_code == 401
def status():
    response = requests.get(root+'/witsml-dev-admin/runtime', headers=headers, timeout=5)
    assert response.status_code == 200, response.text
    values = response.json()['versions']
    assert [v['state'] for v in values[1:]] == ['unavailable', 'unavailable']
    return values[0]

try:
    assert status()['state'] == 'stopped'
    result = requests.post(root+'/witsml-dev-admin/runtime/start', headers=headers, timeout=5)
    assert result.status_code == 200 and result.json()['state'] in ('starting', 'healthy'), result.text
    for _ in range(100):
        current = status()
        if current['state'] == 'healthy':
            break
        assert current['state'] == 'starting', current
        time.sleep(.1)
    else:
        raise AssertionError('Managed SOAP not healthy')
    assert current['endpoint'] == 'http://127.0.0.1:18081/witsml'
    health = requests.get(root+'/health/edge', headers=headers, timeout=5).json()
    plc = next(c for c in health['components'] if c['name'] == 'Collector / PLC link')
    assert plc['status'] == 'unknown' and health['grade'] in ('MISSING', 'STALE', 'PARTIAL', 'LIVE')
    print('Authenticated API: stopped -> starting/healthy; 2.x unavailable; PLC unknown independently of freshness')
finally:
    result = requests.post(root+'/witsml-dev-admin/runtime/stop', headers=headers, timeout=10)
    assert result.status_code == 200 and result.json()['state'] == 'stopped', result.text
    print('Authenticated API: managed SOAP stopped')
