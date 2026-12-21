"""Synthetic-only polling/reconnect regression against a separate SOAP process."""
import os
from datetime import datetime, timedelta, timezone

import requests
from lxml import etree
from requests.auth import HTTPBasicAuth
from sqlalchemy import create_engine, text
from zeep import Client
from zeep.transports import Transport

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
assert os.getenv('DATABASE_URL') == DB, 'Refusing to touch a non-development database'
engine = create_engine(DB)
url = 'http://127.0.0.1:18081/witsml'
base = datetime(2026, 1, 1, 0, 3, tzinfo=timezone.utc)
stop = base + timedelta(seconds=10)


def client():
    session = requests.Session()
    session.auth = HTTPBasicAuth('client-b', 'isolated-development-only')
    return Client(url + '?wsdl', transport=Transport(session=session, timeout=10))


def request(soap, start, limit=2):
    query = (f'<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
             f'<log uidWell="{well_uid}" uidWellbore="synthetic-bore" uid="synthetic-log">'
             f'<startDateTimeIndex>{start.isoformat()}</startDateTimeIndex>'
             f'<endDateTimeIndex>{stop.isoformat()}</endDateTimeIndex><logData/></log></logs>')
    response = soap.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query,
        OptionsIn=f'returnElements=all;maxReturnNodes={limit}', CapabilitiesIn='')
    assert response.Result in (1, 2), response
    root = etree.fromstring(response.XMLout.encode())
    rows = root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
    return response.Result, [(datetime.fromisoformat(row.split(',')[0]), row.split(',')[1]) for row in rows]


with engine.begin() as conn:
    conn.execute(text('''DELETE FROM telemetry.modbus WHERE tags->>'device_name'='synthetic-device'
        AND time>=:start AND time<:stop'''), {'start': base, 'stop': stop})

try:
    soap = client()
    wells = soap.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=(
        '<wells xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
        '<well uid=""><name/></well></wells>'), OptionsIn='returnElements=all', CapabilitiesIn='')
    root = etree.fromstring(wells.XMLout.encode())
    well_uid = root.xpath('//*[local-name()="well"][*[local-name()="name" and text()="Synthetic Second Well"]]/@uid')[0]
    insert = text('''INSERT INTO telemetry.modbus(time,tags,fields)
        VALUES (:time, CAST(:tags AS jsonb), CAST(:fields AS jsonb))''')
    with engine.begin() as conn:
        for seconds, fields in ((0, '{"LOAD_KN":20}'), (1, '{}'), (2, '{"LOAD_KN":22}')):
            conn.execute(insert, {'time': base + timedelta(seconds=seconds),
                'tags': '{"device_name":"synthetic-device"}', 'fields': fields})
    first_code, first = request(soap, base)
    assert first_code == 2 and [t for t, _ in first] == [base, base + timedelta(seconds=1)]
    second_code, second = request(soap, first[-1][0])
    assert second_code == 1 and second[0] == first[-1] and second[-1] == (base + timedelta(seconds=2), '22.0')
    assert first[-1][1] == '', 'Missing measurement must remain blank'
    with engine.begin() as conn:
        conn.execute(insert, {'time': base + timedelta(seconds=4),
            'tags': '{"device_name":"synthetic-device"}', 'fields': '{"LOAD_KN":24}'})
    soap = client()  # A new authenticated connection must resume from the saved last index.
    _, after_reconnect = request(soap, second[-1][0])
    assert [t for t, _ in after_reconnect] == [base + timedelta(seconds=2), base + timedelta(seconds=4)]
    assert after_reconnect[-1][1] == '24.0'
    _, repeat = request(soap, after_reconnect[-1][0])
    assert repeat == [after_reconnect[-1]], 'Inclusive poll must be deduplicated by the client'
    with engine.begin() as conn:
        conn.execute(insert, {'time': base + timedelta(seconds=3),
            'tags': '{"device_name":"synthetic-device"}', 'fields': '{"LOAD_KN":23}'})
    _, cursor_only = request(soap, after_reconnect[-1][0])
    assert all(t != base + timedelta(seconds=3) for t, _ in cursor_only)
    _, replay = request(soap, base + timedelta(seconds=2), limit=5)
    assert (base + timedelta(seconds=3), '23.0') in replay
    with engine.begin() as conn:
        conn.execute(text('''UPDATE telemetry.modbus SET fields=CAST(:fields AS jsonb)
            WHERE tags->>'device_name'='synthetic-device' AND time=:time'''),
            {'fields': '{"LOAD_KN":21}', 'time': base})
    _, cursor_after_correction = request(soap, after_reconnect[-1][0])
    assert all(t != base for t, _ in cursor_after_correction)
    _, full_replay = request(soap, base, limit=5)
    assert (base, '21.0') in full_replay
    print('PASS: bounded pagination, blank gap, new reading, reconnect and inclusive-boundary dedup')
    print('LIMITATION CONFIRMED: timestamp-only cursor missed late insert and correction; wider replay recovered both')
finally:
    with engine.begin() as conn:
        conn.execute(text('''DELETE FROM telemetry.modbus WHERE tags->>'device_name'='synthetic-device'
            AND time>=:start AND time<:stop'''), {'start': base, 'stop': stop})
