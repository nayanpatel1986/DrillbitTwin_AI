"""Migration tests in a temporary schema of the explicitly disposable database."""
import uuid
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from types import SimpleNamespace
from services.witsml_dev_access import DEV_DB, install_dev_access, rollback_dev_retention, rollback_dev_channel_references, rollback_dev_activity
from services.witsml_dev_admin import cleanup_audit, save_channel_references, ChannelReferenceInput
from fastapi import HTTPException

schema = 'migration_test_' + uuid.uuid4().hex
base = create_engine(DEV_DB)
with base.begin() as conn:
    conn.execute(text(f'CREATE SCHEMA "{schema}"'))
engine = create_engine(DEV_DB, connect_args={'options': f'-csearch_path={schema}'})
try:
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE wells (id integer PRIMARY KEY)'))
    install_dev_access(engine)
    with engine.begin() as conn:
        assert conn.execute(text('SELECT version FROM witsml_dev_schema_version ORDER BY version')).scalars().all() == [1, 2, 3, 4]
        conn.execute(text("INSERT INTO witsml_dev_rigs VALUES ('fixture','Existing Rig','test')"))
        conn.execute(text('DELETE FROM witsml_dev_schema_version WHERE version=2'))
        conn.execute(text('DROP TABLE witsml_dev_audit_retention'))
    install_dev_access(engine)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT name FROM witsml_dev_rigs WHERE id='fixture'")).scalar_one() == 'Existing Rig'
        conn.execute(text('UPDATE witsml_dev_audit_retention SET retention_days=20'))
    try:
        rollback_dev_retention(engine)
    except ValueError:
        pass
    else:
        raise AssertionError('Rollback accepted a custom policy')
    with engine.begin() as conn:
        conn.execute(text('UPDATE witsml_dev_audit_retention SET retention_days=90'))
    rollback_dev_retention(engine)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT version FROM witsml_dev_schema_version ORDER BY version')).scalars().all() == [1, 3, 4]
        assert conn.execute(text("SELECT name FROM witsml_dev_rigs WHERE id='fixture'")).scalar_one() == 'Existing Rig'
    install_dev_access(engine)
    rollback_dev_channel_references(engine)
    install_dev_access(engine)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT version FROM witsml_dev_schema_version ORDER BY version')).scalars().all() == [1, 2, 3, 4]
    with engine.begin() as conn:
        conn.execute(text('UPDATE witsml_dev_activity_config SET timeout_seconds=30'))
    try:
        rollback_dev_activity(engine)
    except ValueError:
        pass
    else:
        raise AssertionError('Activity rollback discarded a custom timeout')
    with engine.begin() as conn:
        conn.execute(text('UPDATE witsml_dev_activity_config SET timeout_seconds=300'))
        conn.execute(text("INSERT INTO witsml_dev_access_audit(method,path,http_status,operation) VALUES ('POST','/witsml',200,'WMLS_GetFromStore')"))
    try:
        rollback_dev_activity(engine)
    except ValueError:
        pass
    else:
        raise AssertionError('Activity rollback discarded SOAP outcome audit')
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM witsml_dev_access_audit WHERE operation='WMLS_GetFromStore'"))
    rollback_dev_activity(engine)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT version FROM witsml_dev_schema_version ORDER BY version')).scalars().all() == [1, 2, 3]
    install_dev_access(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name FROM witsml_dev_rigs WHERE id='fixture'")).scalar_one() == 'Existing Rig'
        assert conn.execute(text('SELECT timeout_seconds FROM witsml_dev_activity_config')).scalar_one() == 300
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO wells VALUES (1)'))
        conn.execute(text("INSERT INTO witsml_dev_well_rigs VALUES (1,'fixture')"))
        conn.execute(text("INSERT INTO witsml_dev_wellbores VALUES (1,'bore','Synthetic Bore')"))
        conn.execute(text("INSERT INTO witsml_dev_logs VALUES (1,'bore','log','Synthetic Log')"))
        conn.execute(text("""INSERT INTO witsml_dev_curves(well_id,wellbore_uid,log_uid,source,mnemonic,source_unit,
            acquisition_conversion,historian_unit,output_unit) VALUES (1,'bore','log','test_source','TEST','m','none','m','m')"""))
    references = dict(global_mnemonic='TEST', property_uuid='d1880cb7-021c-4bf6-b0fd-5a733081dd32',
        property_type='eml23.PropertyKind', property_title='Synthetic property',
        company_uuid='e1880cb7-021c-4bf6-b0fd-5a733081dd32', company_type='eml23.BusinessAssociate',
        company_title='Synthetic company', evidence='', verified=True)
    with Session(engine) as db:
        try:
            save_channel_references(1,'bore','log','TEST',ChannelReferenceInput(**references), db, SimpleNamespace(username='test-admin'))
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError('Verification without evidence accepted')
        references['evidence'] = 'Synthetic test evidence'
        result = save_channel_references(1,'bore','log','TEST',ChannelReferenceInput(**references), db, SimpleNamespace(username='test-admin'))
        assert result['verified'] and not result['published']
    engine.dispose()
    with engine.connect() as conn:
        assert conn.execute(text('SELECT verified FROM witsml21_dev_channel_references')).scalar_one()
    try:
        rollback_dev_channel_references(engine)
    except ValueError:
        pass
    else:
        raise AssertionError('Rollback discarded Channel references')
    with Session(engine) as db:
        db.execute(text("INSERT INTO witsml_dev_admin_audit(actor,action,target,occurred_at) VALUES ('fixture','old','x',now()-interval '90 days 1 second'),('fixture','boundary','x',now()-interval '90 days')"))
        db.execute(text("INSERT INTO witsml_dev_access_audit(method,path,http_status,occurred_at) VALUES ('GET','/old',200,now()-interval '90 days 1 second'),('GET','/boundary',200,now()-interval '90 days')"))
        result = cleanup_audit(db, SimpleNamespace(username='test-admin'))
        assert result['admin_deleted'] == 1 and result['access_deleted'] == 1, result
        assert db.execute(text("SELECT action FROM witsml_dev_admin_audit WHERE actor='fixture'")).scalars().all() == ['boundary']
        assert db.execute(text('SELECT path FROM witsml_dev_access_audit')).scalars().all() == ['/boundary']
        assert db.execute(text("SELECT count(*) FROM witsml_dev_admin_audit WHERE action='cleanup_audit'")).scalar_one() == 1
    print('Audit retention cutoff and cleanup audit passed')
    print('Development migrations: clean install, upgrade preserving configuration, guarded rollback and re-upgrade passed')
finally:
    engine.dispose()
    with base.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    base.dispose()
