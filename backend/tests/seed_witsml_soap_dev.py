"""Seed synthetic records only into the dedicated local development database."""
import os
import sys
import json
from datetime import datetime, timezone

if os.getenv('DATABASE_URL') != 'postgresql://witsmltest@127.0.0.1:25432/postgres':
    raise SystemExit('Refusing to seed a non-development database')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from database import SessionLocal, engine
from db_models import Well, WitsmlWellAssignment
from sqlalchemy import text
from services.witsml_dev_access import install_dev_access, set_client

description = '{"witsmlTimeZone":"+05:30","witsmlRigProfile":{"rig_id":"synthetic-rig","rig_name":"Synthetic Rig","rig_type":"test"},"witsmlWellbores":{"synthetic-bore":"Synthetic Wellbore"},"witsmlLogs":{"synthetic-bore":{"uid":"synthetic-log","name":"Synthetic Time Log","channels":[{"source":"WOH","mnemonic":"HKLD","source_unit":"t","acquisition_conversion":"none","historian_unit":"t","unit":"t","enabled":true,"unit_verified":true,"evidence":"synthetic fixture"}]}}}'
second_config = json.loads(description)
second_config['witsmlRigProfile'] = {'rig_id': 'synthetic-rig-b', 'rig_name': 'Synthetic Rig B', 'rig_type': 'test-b'}
second_config['witsmlLogs']['synthetic-bore']['channels'][0].update(
    source='LOAD_KN', source_unit='kN', historian_unit='kN', unit='kN')
second_description = json.dumps(second_config)
install_dev_access(engine)

with SessionLocal.begin() as db:
    well = db.query(Well).filter(Well.api_number == 'witsml-synthetic-1').first()
    if not well:
        well = Well(name='Synthetic WITSML Well', api_number='witsml-synthetic-1', status='active',
                    description=description)
        db.add(well)
        db.flush()
        db.add(WitsmlWellAssignment(device_name='synthetic-device', well_id=well.id,
                                    wellbore_uid='synthetic-bore', starts_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                    ends_at=datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc)))
    else:
        well.description = description
        assignment = db.query(WitsmlWellAssignment).filter_by(well_id=well.id, device_name='synthetic-device').first()
        assignment.ends_at = datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc)
    second = db.query(Well).filter(Well.api_number == 'witsml-synthetic-2').first()
    if not second:
        second = Well(name='Synthetic Second Well', api_number='witsml-synthetic-2', status='active', description=second_description)
        db.add(second); db.flush()
        db.add(WitsmlWellAssignment(device_name='synthetic-device', well_id=second.id,
                                    wellbore_uid='synthetic-bore', starts_at=datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc),
                                    ends_at=None))
    else:
        second.description = second_description
        second.status = 'active'
        assignment = db.query(WitsmlWellAssignment).filter_by(well_id=second.id, device_name='synthetic-device').first()
        assignment.ends_at = None
    third = db.query(Well).filter(Well.api_number == 'witsml-synthetic-3').first()
    if not third:
        third = Well(name='Synthetic Multi Interval Well', api_number='witsml-synthetic-3', status='completed', description=description)
        db.add(third); db.flush()
        for start, end in ((0, 2), (4, 6)):
            db.add(WitsmlWellAssignment(device_name='synthetic-multi', well_id=third.id,
                wellbore_uid='synthetic-bore', starts_at=datetime(2026, 1, 1, 0, 0, start, tzinfo=timezone.utc),
                ends_at=datetime(2026, 1, 1, 0, 0, end, tzinfo=timezone.utc)))
    else:
        third.description = description
    db.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name'='synthetic-device'"))
    insert = text('INSERT INTO telemetry.modbus(time,tags,fields) VALUES (:time, CAST(:tags AS jsonb), CAST(:fields AS jsonb))')
    for sec, fields in ((0, '{"WOH":12.5}'), (1, '{}'), (2, '{"LOAD_KN":140}')):
        db.execute(insert, {'time': datetime(2026, 1, 1, 0, 0, sec, tzinfo=timezone.utc),
                            'tags': '{"device_name":"synthetic-device"}', 'fields': fields})
    from datetime import timedelta
    for sec in range(10, 111):
        db.execute(insert, {'time': datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=sec),
                            'tags': '{"device_name":"synthetic-device"}', 'fields': '{"LOAD_KN":10}'})
    db.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name'='synthetic-multi'"))
    for sec in (0, 1, 2, 3, 4, 5, 6):
        db.execute(insert, {'time': datetime(2026, 1, 1, 0, 0, sec, tzinfo=timezone.utc),
                            'tags': '{"device_name":"synthetic-multi"}', 'fields': '{"WOH":1}'})
    for rig, name, kind in [('rig-a', 'Synthetic Rig A', 'land'), ('rig-b', 'Synthetic Rig B', 'offshore')]:
        db.execute(text('INSERT INTO witsml_dev_rigs(id,name,rig_type) VALUES (:id,:name,:kind) ON CONFLICT(id) DO UPDATE SET name=:name,rig_type=:kind'),
                   {'id': rig, 'name': name, 'kind': kind})
    for item, rig in [(well, 'rig-a'), (second, 'rig-b'), (third, 'rig-a')]:
        db.execute(text('INSERT INTO witsml_dev_well_rigs(well_id,rig_id) VALUES (:well,:rig) ON CONFLICT(well_id) DO UPDATE SET rig_id=:rig'),
                   {'well': item.id, 'rig': rig})
        db.execute(text("INSERT INTO witsml_dev_well_settings(well_id,timezone) VALUES (:well,'+05:30') ON CONFLICT(well_id) DO UPDATE SET timezone=EXCLUDED.timezone"), {'well': item.id})
        db.execute(text("INSERT INTO witsml_dev_wellbores(well_id,uid,name) VALUES (:well,'synthetic-bore','Synthetic Wellbore') ON CONFLICT DO NOTHING"), {'well': item.id})
        db.execute(text("INSERT INTO witsml_dev_logs(well_id,wellbore_uid,uid,name) VALUES (:well,'synthetic-bore','synthetic-log','Synthetic Time Log') ON CONFLICT DO NOTHING"), {'well': item.id})
        source, unit = ('LOAD_KN', 'kN') if rig == 'rig-b' else ('WOH', 't')
        db.execute(text('''INSERT INTO witsml_dev_curves(well_id,wellbore_uid,log_uid,source,mnemonic,source_unit,acquisition_conversion,historian_unit,output_unit,enabled,verified,evidence)
            VALUES (:well,'synthetic-bore','synthetic-log',:source,'HKLD',:unit,'none',:unit,:unit,true,true,'synthetic fixture')
            ON CONFLICT(well_id,wellbore_uid,log_uid,mnemonic) DO UPDATE SET source=:source,source_unit=:unit,historian_unit=:unit,output_unit=:unit'''),
            {'well': item.id, 'source': source, 'unit': unit})
    conn = db.connection()
    for user in ('testclient', 'client-a', 'client-b', 'revoked-client'):
        set_client(conn, user, 'isolated-development-only')
    for user, rig in [('testclient', 'rig-a'), ('testclient', 'rig-b'), ('client-a', 'rig-a'), ('client-b', 'rig-b'), ('revoked-client', 'rig-a')]:
        db.execute(text('INSERT INTO witsml_dev_grants(username,rig_id) VALUES (:user,:rig) ON CONFLICT DO NOTHING'), {'user': user, 'rig': rig})
    db.execute(text("UPDATE witsml_dev_clients SET active=false WHERE username='revoked-client'"))
