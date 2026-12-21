"""Create only synthetic records in the dedicated disposable database."""
import datetime as dt
import json
import os
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from db_models import Well

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
if os.getenv('DATABASE_URL') != DB or os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
    raise SystemExit('Isolated test database and mode required')
engine = create_engine(DB)
device = 'browser-atomic-synthetic'
start = dt.datetime(2019, 1, 1, tzinfo=dt.timezone.utc)
with Session(engine) as db:
    if db.query(Well).filter(Well.api_number.in_([device+'-a', device+'-b'])).first():
        raise SystemExit('Browser fixture already exists; do not overwrite it')
    a = Well(name='SYNTHETIC Browser Atomic A', api_number=device+'-a', status='active')
    b = Well(name='SYNTHETIC Browser Atomic B', api_number=device+'-b', status='active')
    db.add_all([a,b]); db.flush()
    for well in (a.id,b.id):
        for sql in ("INSERT INTO witsml_dev_well_rigs VALUES (:well,'rig-a')", "INSERT INTO witsml_dev_well_settings VALUES (:well,'+00:00')", "INSERT INTO witsml_dev_wellbores VALUES (:well,'browser-bore','SYNTHETIC Bore')", "INSERT INTO witsml_dev_logs VALUES (:well,'browser-bore','browser-log','SYNTHETIC Log')", "INSERT INTO witsml_dev_curves VALUES (:well,'browser-bore','browser-log','WOH','HKLD','t','none','t','t',true,true,'synthetic test only')"):
            db.execute(text(sql), {'well': well})
    assignment = db.execute(text("INSERT INTO witsml_well_assignments(device_name,well_id,wellbore_uid,starts_at,ends_at) VALUES (:device,:well,'browser-bore',:start,NULL) RETURNING id"), {'device':device,'well':a.id,'start':start}).scalar_one()
    for seconds,value in ((0,10),(1,20),(2,30)):
        db.execute(text('INSERT INTO telemetry.modbus(time,tags,fields) VALUES (:t, CAST(:tags AS jsonb), CAST(:fields AS jsonb))'), {'t':start+dt.timedelta(seconds=seconds), 'tags':json.dumps({'device_name':device}), 'fields':json.dumps({'WOH':value})})
    db.commit()
    print(f'SYNTHETIC fixture: first_well={a.id} second_well={b.id} assignment={assignment} boundary=2019-01-01T00:00:01Z')
engine.dispose()
