"""Synthetic channel registry test in a disposable PostgreSQL schema."""
import uuid
import json
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from services.witsml_dev_access import DEV_DB, install_dev_access
from services.witsml21_dev_catalog import (install_well_discovery, publish_well,
    install_wellbore_discovery, publish_wellbore, install_log_discovery, publish_log)
from services.witsml21_dev_channels import (install_channel_registry, publish_channel,
    read_channel_history, channel_index_bounds, iter_channel_range_pages)

schema = 'witsml21_channels_' + uuid.uuid4().hex
base = create_engine(DEV_DB)
with base.begin() as conn:
    conn.execute(text(f'CREATE SCHEMA "{schema}"'))
engine = create_engine(DEV_DB, connect_args={'options': f'-csearch_path={schema}'})
try:
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE wells (id integer PRIMARY KEY,name text NOT NULL,status text NOT NULL)'))
        conn.execute(text("INSERT INTO wells VALUES (1,'SYNTHETIC','active')"))
    install_dev_access(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO witsml_dev_rigs VALUES ('synthetic-rig','Synthetic Rig','test')"))
        conn.execute(text("INSERT INTO witsml_dev_well_rigs VALUES (1,'synthetic-rig')"))
        conn.execute(text("INSERT INTO witsml_dev_wellbores VALUES (1,'bore','Synthetic Bore')"))
        conn.execute(text("INSERT INTO witsml_dev_logs VALUES (1,'bore','log','Synthetic Log')"))
        conn.execute(text("INSERT INTO witsml_dev_clients VALUES ('synthetic-client','00','00',true)"))
        conn.execute(text("INSERT INTO witsml_dev_grants VALUES ('synthetic-client','synthetic-rig')"))
        conn.execute(text('''CREATE TABLE witsml_well_assignments (
            device_name text,well_id integer,wellbore_uid text,starts_at timestamptz,ends_at timestamptz)'''))
        conn.execute(text('''INSERT INTO witsml_dev_curves(well_id,wellbore_uid,log_uid,source,mnemonic,
            source_unit,acquisition_conversion,historian_unit,output_unit,enabled,verified,evidence)
            VALUES (1,'bore','log','RAW','SYN','m','none','m','m',true,true,'synthetic units')'''))
        conn.execute(text('''INSERT INTO witsml21_dev_channel_references VALUES
            (1,'bore','log','SYN','SYN','d1880cb7-021c-4bf6-b0fd-5a733081dd32','eml23.PropertyKind',
             'Synthetic property','e1880cb7-021c-4bf6-b0fd-5a733081dd32','eml23.BusinessAssociate',
             'Synthetic company','synthetic references',true)'''))
    install_well_discovery(engine); publish_well(engine, 1)
    install_wellbore_discovery(engine); publish_wellbore(engine, 1, 'bore')
    install_log_discovery(engine); publish_log(engine, 1, 'bore', 'log')
    install_channel_registry(engine)
    first = publish_channel(engine, 1, 'bore', 'log', 'SYN', 'inactive')
    assert publish_channel(engine, 1, 'bore', 'log', 'SYN', 'inactive') == first
    engine.dispose()
    assert publish_channel(engine, 1, 'bore', 'log', 'SYN', 'inactive') == first
    with engine.connect() as conn:
        channel, lo, hi = channel_index_bounds(conn, 'synthetic-client', first[1])
        assert channel['mnemonic'] == 'SYN' and lo is None and hi is None
    from services import witsml_dev_etp12 as etp
    default_engine, etp.engine = etp.engine, engine
    try:
        uri = f'eml:///witsml21.Channel({first[1]})'
        metadata, errors = etp.channel_metadata('synthetic-client', {'empty': uri}, {})
        assert not errors and metadata['empty']['id'] == 1
        interval = metadata['empty']['indexes'][0]['interval']
        assert interval['startIndex']['item'] is None and interval['endIndex']['item'] is None
        encoded = etp.codec.encode(21, 'GetChannelMetadataResponse',
            {'metadata': metadata}, 2, 1)
        decoded = etp.codec.decode(encoded)
        assert decoded['body']['metadata']['empty']['indexes'][0]['interval'] == interval
        no_data = {'requestUuid': uuid.uuid4().bytes, 'channelRanges': [{
            'channelIds': [1], 'interval': {'startIndex': {'item': 0},
            'endIndex': {'item': 1000000}, 'uom': 's', 'depthDatum': ''},
            'secondaryIntervals': []}]}
        data, more = etp.channel_ranges('synthetic-client', no_data, {first[1]: 1})
        assert data == [] and more is False
    finally:
        etp.engine = default_engine
        default_engine.dispose()
    start = datetime(2001,1,1,tzinfo=timezone.utc)
    device = 'witsml21-test-' + uuid.uuid4().hex
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO witsml_well_assignments VALUES (:device,1,\'bore\',:start,NULL)'),
                     {'device':device,'start':start})
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            for seconds, fields in ((0,{'RAW':1.5}),(1,{}),(2,{'RAW':2.5}),(3,{})):
                conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
                    VALUES (:time,CAST(:tags AS jsonb),CAST(:fields AS jsonb))'''),
                    {'time':start+timedelta(seconds=seconds),'tags':json.dumps({'device_name':device}),'fields':json.dumps(fields)})
            channel, lo, hi = channel_index_bounds(conn,'synthetic-client',first[1])
            assert (lo,hi)==(start,start+timedelta(seconds=2))
            channel, samples, more = read_channel_history(conn,'synthetic-client',first[1],start,start+timedelta(seconds=2),limit=2)
            assert [value['SYN'] for _,value in samples] == [1.5,None] and more
            try:
                with engine.begin() as changer:
                    changer.execute(text("SET LOCAL lock_timeout = '150ms'"))
                    changer.execute(text('UPDATE witsml_well_assignments SET ends_at=:end WHERE device_name=:device'),
                                    {'end':start+timedelta(seconds=3),'device':device})
            except DBAPIError as exc:
                assert (getattr(exc.orig,'sqlstate',None) or getattr(exc.orig,'pgcode',None)) == '55P03', exc
            else:
                raise AssertionError('Changeover did not wait for the active history read')
            conn.execute(text("UPDATE witsml21_dev_well_resources SET status='completed' WHERE well_id=1"))
            try:
                read_channel_history(conn,'synthetic-client',first[1],start,start+timedelta(seconds=2))
            except ValueError:
                pass
            else:
                raise AssertionError('Open assignment on completed Well was readable')
            conn.execute(text("UPDATE witsml21_dev_well_resources SET status='active' WHERE well_id=1"))
            try:
                read_channel_history(conn,'unknown-client',first[1],start,start+timedelta(seconds=2))
            except LookupError:
                pass
            else:
                raise AssertionError('Unauthorized history was readable')
            next_device = device + '-next'
            conn.execute(text('UPDATE witsml_well_assignments SET ends_at=:end WHERE device_name=:device'),
                         {'end':start+timedelta(seconds=3),'device':device})
            conn.execute(text("INSERT INTO witsml_well_assignments VALUES (:device,1,'bore',:start,:end)"),
                         {'device':next_device,'start':start+timedelta(seconds=4),
                          'end':start+timedelta(seconds=5)})
            conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
                VALUES (:time,CAST(:tags AS jsonb),CAST(:fields AS jsonb))'''),
                {'time':start+timedelta(seconds=4),
                 'tags':json.dumps({'device_name':next_device}), 'fields':json.dumps({'RAW':4.5})})
            _, samples, more = read_channel_history(conn,'synthetic-client',first[1],
                start,start+timedelta(seconds=5),limit=10)
            assert [t for t,_ in samples] == [start,start+timedelta(seconds=1),
                start+timedelta(seconds=2),start+timedelta(seconds=4)] and not more
            assert [value['SYN'] for _,value in samples] == [1.5,None,2.5,4.5]
            pages = list(iter_channel_range_pages(conn, 'synthetic-client',
                [(first[1], 7, start, start+timedelta(seconds=5))],
                threading.Event(), page_size=2))
            assert [len(page) for page in pages] == [2,2]
            assert [item['value']['item'] for page in pages for item in page] == [1.5,None,2.5,4.5]
        finally:
            tx.rollback()
    with engine.begin() as conn:
        assert conn.execute(text('UPDATE witsml_well_assignments SET ends_at=:end WHERE device_name=:device'),
                            {'end':start+timedelta(seconds=3),'device':device}).rowcount == 1
    with engine.connect() as conn:
        tx = conn.begin()
        conn.execute(text("UPDATE witsml_dev_curves SET enabled=false WHERE mnemonic='SYN'"))
        tx.rollback()
    assert publish_channel(engine, 1, 'bore', 'log', 'SYN', 'inactive') == first
    with engine.begin() as conn:
        conn.execute(text("UPDATE witsml_dev_curves SET enabled=false WHERE mnemonic='SYN'"))
        assert conn.execute(text('SELECT deleted_at IS NOT NULL FROM witsml21_dev_channels')).scalar_one()
    try:
        publish_channel(engine, 1, 'bore', 'log', 'SYN', 'inactive')
    except ValueError:
        pass
    else:
        raise AssertionError('Disabled mapping was published')
    print('PASS: verified synthetic channels, empty metadata, two assignment intervals, rollback and invalidation')
finally:
    engine.dispose()
    with base.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    base.dispose()
