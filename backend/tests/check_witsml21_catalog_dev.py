"""Exercise identity registration without touching existing development fixtures."""
import uuid

from sqlalchemy import create_engine, text

from services.witsml21_dev_catalog import install_catalog, register
from services.witsml_dev_access import DEV_DB


schema = 'witsml21_id_test_' + uuid.uuid4().hex
base = create_engine(DEV_DB)
with base.begin() as conn:
    conn.execute(text(f'CREATE SCHEMA "{schema}"'))
engine = create_engine(DEV_DB, connect_args={'options': f'-csearch_path={schema}'})
try:
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE witsml_dev_well_rigs (well_id integer PRIMARY KEY)'))
        conn.execute(text('CREATE TABLE witsml_dev_wellbores (well_id integer, uid text)'))
        conn.execute(text('CREATE TABLE witsml_dev_logs (well_id integer, wellbore_uid text, uid text)'))
        conn.execute(text('INSERT INTO witsml_dev_well_rigs VALUES (1),(2)'))
        conn.execute(text("INSERT INTO witsml_dev_wellbores VALUES (1,'bore'),(2,'bore')"))
        conn.execute(text("INSERT INTO witsml_dev_logs VALUES (1,'bore','log'),(2,'bore','log')"))
    install_catalog(engine)
    first = register(engine, 'Well', 1)
    assert register(engine, 'Well', 1) == first
    assert register(engine, 'Well', 2) != first
    assert register(engine, 'Wellbore', 1, 'bore') != register(engine, 'Wellbore', 2, 'bore')
    assert register(engine, 'Log', 1, 'bore', 'log') != register(engine, 'Log', 2, 'bore', 'log')
    engine.dispose()
    assert register(engine, 'Well', 1) == first
    try:
        register(engine, 'Log', 1, 'bore', 'unknown')
    except ValueError:
        pass
    else:
        raise AssertionError('Unconfigured object registered')
    print('Development catalog: stable UUIDs after reconnect, per-well isolation and unknown-object rejection passed')
finally:
    engine.dispose()
    with base.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    base.dispose()
