"""Isolated, synthetic concurrent SOAP/changeover experiment; no rig access."""
import datetime as dt
import json
import os
import subprocess
import sys
import time
import uuid

import requests
from lxml import etree
from sqlalchemy import create_engine, text
from zeep import Client
from zeep.transports import Transport

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
if os.getenv('DATABASE_URL') != DB or os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
    raise SystemExit('Isolated development database and mode required')
URL = 'http://127.0.0.1:18081/witsml'
START = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)


def soap_read(well, start, end, limit):
    session = requests.Session()
    session.auth = ('testclient', 'isolated-development-only')
    client = Client(URL + '?wsdl', transport=Transport(session=session, timeout=15))
    query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
             f'<log uidWell="well-{well}" uidWellbore="load-bore" uid="load-log">'
             f'<startDateTimeIndex>{start}</startDateTimeIndex><endDateTimeIndex>{end}</endDateTimeIndex>'
             '<logData/></log></logs>')
    before = time.monotonic()
    result = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query,
                                              OptionsIn=f'returnElements=all;maxReturnNodes={limit}', CapabilitiesIn='')
    elapsed = time.monotonic() - before
    assert result.Result in (1, 2), (result.Result, result.SuppMsgOut)
    root = etree.fromstring(result.XMLout.encode())
    data = root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
    return {'seconds': elapsed, 'result': result.Result, 'rows': data}


if len(sys.argv) > 1 and sys.argv[1] == 'client':
    print(json.dumps(soap_read(int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5]))))
    raise SystemExit(0)

from auth.utils import create_access_token
from db_models import Well
from sqlalchemy.orm import Session
from services.witsml_dev_access import install_dev_access
from services.witsml_assignments import ChangeoverRequest, changeover

engine = create_engine(DB)
install_dev_access(engine)
device = 'concurrent-soap-' + uuid.uuid4().hex[:12]
client_procs = []
try:
    with Session(engine) as db:
        a = Well(name=device+'-a', api_number=device+'-a', status='active')
        b = Well(name=device+'-b', api_number=device+'-b', status='active')
        db.add_all([a, b]); db.flush(); first, second = a.id, b.id
        for well in (first, second):
            for sql in (
                "INSERT INTO witsml_dev_well_rigs VALUES (:well,'rig-a')",
                "INSERT INTO witsml_dev_well_settings VALUES (:well,'+00:00')",
                "INSERT INTO witsml_dev_wellbores VALUES (:well,'load-bore','Load Bore')",
                "INSERT INTO witsml_dev_logs VALUES (:well,'load-bore','load-log','Load Log')",
                "INSERT INTO witsml_dev_curves VALUES (:well,'load-bore','load-log','WOH','HKLD','t','none','t','t',true,true,'synthetic load fixture')"):
                db.execute(text(sql), {'well': well})
        assignment = db.execute(text("INSERT INTO witsml_well_assignments(device_name,well_id,wellbore_uid,starts_at,ends_at) VALUES (:d,:w,'load-bore',:s,NULL) RETURNING id"), {'d': device, 'w': first, 's': START}).scalar_one()
        for i in range(150):
            db.execute(text('INSERT INTO telemetry.modbus(time,tags,fields) VALUES (:t,CAST(:tags AS jsonb),CAST(:fields AS jsonb))'),
                       {'t': START + dt.timedelta(seconds=i), 'tags': json.dumps({'device_name': device}), 'fields': json.dumps({'WOH': i + 1})})
        db.commit()
    start, end = START.isoformat(), (START + dt.timedelta(seconds=149)).isoformat()
    headers = {'Authorization': 'Bearer ' + create_access_token({'sub': 'witsml-dev-admin'})}
    close_url = f'http://127.0.0.1:18082/witsml-server/assignments/{assignment}/changeover'
    boundary = (START + dt.timedelta(seconds=75)).isoformat()
    payload = {'next_well_id': second, 'next_wellbore_uid': 'load-bore', 'boundary': boundary}
    rejected = requests.post(close_url, headers=headers, json={**payload, 'next_wellbore_uid': 'missing'}, timeout=5)
    assert rejected.status_code == 400, (rejected.status_code, rejected.text)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT ends_at FROM witsml_well_assignments WHERE id=:id'), {'id': assignment}).scalar_one() is None
        assert conn.execute(text('SELECT count(*) FROM witsml_well_assignments WHERE device_name=:device'), {'device': device}).scalar_one() == 1
    with engine.begin() as conn:
        conflict_id = conn.execute(text("INSERT INTO witsml_well_assignments(device_name,well_id,wellbore_uid,starts_at,ends_at) VALUES (:device,:well,'load-bore',:start,:end) RETURNING id"),
                                   {'device': device + '-conflict', 'well': second, 'start': START + dt.timedelta(seconds=100), 'end': START + dt.timedelta(seconds=110)}).scalar_one()
    rejected = requests.post(close_url, headers=headers, json=payload, timeout=5)
    assert rejected.status_code == 400 and 'overlap' in rejected.text, rejected.text
    with engine.begin() as conn:
        assert conn.execute(text('SELECT ends_at FROM witsml_well_assignments WHERE id=:id'), {'id': assignment}).scalar_one() is None
        assert conn.execute(text('SELECT count(*) FROM witsml_well_assignments WHERE device_name=:device'), {'device': device}).scalar_one() == 1
        conn.execute(text('DELETE FROM witsml_well_assignments WHERE id=:id'), {'id': conflict_id})
    for _ in range(3):
        client_procs.append(subprocess.Popen([sys.executable, __file__, 'client', str(first), start, end, '50'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    with engine.connect() as monitor:
        for _ in range(100):
            monitor.execute(text('SELECT pg_stat_clear_snapshot()'))
            count = monitor.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND state='active' AND query LIKE 'SELECT pg_sleep(%'")).scalar_one()
            if count >= 2:
                break
            time.sleep(.02)
        else:
            raise AssertionError('Concurrent SOAP reads did not reach the injected delay')
    before = time.monotonic()
    timed_out = requests.post(close_url, headers=headers, json=payload, timeout=5)
    timeout_elapsed = time.monotonic() - before
    assert timed_out.status_code == 503 and timed_out.headers.get('Retry-After') == '1', (timed_out.status_code, timed_out.text)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT ends_at FROM witsml_well_assignments WHERE id=:id'), {'id': assignment}).scalar_one() is None
        assert conn.execute(text('SELECT count(*) FROM witsml_well_assignments WHERE device_name=:device'), {'device': device}).scalar_one() == 1
    insert_started = time.monotonic()
    with engine.begin() as insert:
        insert.execute(text("INSERT INTO telemetry.modbus(time,tags,fields) VALUES (now(),CAST(:tags AS jsonb),'{}'::jsonb)"), {'tags': json.dumps({'device_name': device+'-other'})})
    insert_elapsed = time.monotonic() - insert_started
    results = []
    for proc in client_procs:
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 0, err
        results.append(json.loads(out))
    assert all(r['result'] == 2 and [float(row.split(',')[1]) for row in r['rows']] == list(range(1, 51)) for r in results), results
    before = time.monotonic()
    changed = requests.post(close_url, headers=headers, json=payload, timeout=5)
    change_elapsed = time.monotonic() - before
    assert changed.status_code == 200, (changed.status_code, changed.text)
    assert changed.json()['closed']['ends_at'] == changed.json()['opened']['starts_at']
    a_page1 = soap_read(first, start, end, 50)
    a_page2 = soap_read(first, (START + dt.timedelta(seconds=50)).isoformat(), end, 50)
    b_page = soap_read(second, start, end, 100)
    a_values = [float(row.split(',')[1]) for row in a_page1['rows'] + a_page2['rows']]
    b_values = [float(row.split(',')[1]) for row in b_page['rows']]
    assert a_values == list(range(1, 76)), a_values
    assert b_values == list(range(76, 151)), b_values
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(bind=conn) as db:
            changeover(db, changed.json()['opened']['id'], ChangeoverRequest(next_well_id=first,
                next_wellbore_uid='load-bore', boundary=(START + dt.timedelta(seconds=120)).isoformat()))
            db.flush()
            tx.rollback()
    with engine.connect() as conn:
        assert conn.execute(text('SELECT ends_at FROM witsml_well_assignments WHERE id=:id'), {'id': changed.json()['opened']['id']}).scalar_one() is None
        assert conn.execute(text('SELECT count(*) FROM witsml_well_assignments WHERE device_name=:device'), {'device': device}).scalar_one() == 2
    assert max(r['seconds'] for r in results) < 5, results
    assert timeout_elapsed < 2 and change_elapsed < 2 and insert_elapsed < 1, (timeout_elapsed, change_elapsed, insert_elapsed)
    print(json.dumps({'workload': '3 separate SOAP client processes; 50 timestamp page; 800ms injected lock hold',
                      'read_seconds': [round(r['seconds'], 3) for r in results], 'lock_timeout_seconds': round(timeout_elapsed, 3),
                      'timeout_http': timed_out.status_code, 'retry_and_changeover_seconds': round(change_elapsed, 3),
                      'well_a_samples': len(a_values), 'well_b_samples': len(b_values), 'boundary_value_b': b_values[0],
                      'post_change_read_seconds': [round(r['seconds'], 3) for r in (a_page1,a_page2,b_page)],
                      'telemetry_insert_seconds': round(insert_elapsed, 3), 'rollback_after_flush': 'passed', 'errors': 'one intentionally induced lock-timeout HTTP 503',
                      'acceptance': 'all read values exact; read <5s; timeout/retry <2s; unrelated insert <1s'}))
finally:
    for proc in client_procs:
        if proc.poll() is None:
            proc.terminate(); proc.wait(timeout=5)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name' IN (:device,:other)"), {'device': device, 'other': device+'-other'})
        if 'first' in globals():
            for table in ('witsml_dev_curves','witsml_dev_logs','witsml_dev_wellbores','witsml_dev_well_settings','witsml_dev_well_rigs','witsml_well_assignments'):
                conn.execute(text(f'DELETE FROM {table} WHERE well_id IN (:a,:b)'), {'a': first, 'b': second})
            conn.execute(text('DELETE FROM wells WHERE id IN (:a,:b)'), {'a': first, 'b': second})
    engine.dispose()
