"""Isolated ETP 1.2 core transport experiment; no WITSML data service yet."""
import os
import asyncio
import time
import uuid
import hmac
import re
import threading
from queue import Queue, Empty, Full
from collections import deque
from pathlib import Path
from datetime import datetime, timedelta, timezone

from lxml import etree

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from services import etp12_codec as codec
from services.witsml_dev_access import DEV_DB, authenticate, active_rig_grants, active_credential_stamp
from services import witsml21_dev_objects as objects
from services import witsml21_dev_channels as channels

if os.getenv('WITSML_DEV_DATABASE_URL') != DEV_DB:
    raise RuntimeError('ETP experiment requires the dedicated development database')

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
engine = create_engine(DEV_DB, pool_size=4, max_overflow=4, pool_timeout=5)
timeout = os.getenv('WITSML_DEV_ETP_IDLE_SECONDS', '30')
if not timeout.isdigit() or not 1 <= int(timeout) <= 300:
    raise RuntimeError('Invalid development ETP idle timeout')
IDLE_SECONDS = int(timeout)
DISCOVERY_ENABLED = os.getenv('WITSML_DEV_ETP_WELL_DISCOVERY') == '1'
STORE_ENABLED = os.getenv('WITSML_DEV_ETP_WELL_STORE') == '1'
BORE_ENABLED = os.getenv('WITSML_DEV_ETP_WELLBORE') == '1'
LOG_ENABLED = BORE_ENABLED and os.getenv('WITSML_DEV_ETP_LOG') == '1'
CHANNEL_ENABLED = LOG_ENABLED and os.getenv('WITSML_DEV_ETP_CHANNEL_METADATA') == '1'
CHANNEL_DATA_ENABLED = CHANNEL_ENABLED and os.getenv('WITSML_DEV_ETP_CHANNEL_DATA') == '1'
WELL_URI = re.compile(r'eml:///witsml21\.Well\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)\Z')
BORE_URI = re.compile(r'eml:///witsml21\.Wellbore\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)\Z')
LOG_URI = re.compile(r'eml:///witsml21\.Log\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)\Z')
SET_URI = re.compile(r'eml:///witsml21\.ChannelSet\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)\Z')
CHANNEL_URI = re.compile(r'eml:///witsml21\.Channel\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)\Z')
SCHEMA = None
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
RANGE_ITEM_LIMIT = 1_000_000
RANGE_TIMEOUT_SECONDS = 120
RANGE_TEST_DELAY_MS = int(os.getenv('WITSML_DEV_ETP_RANGE_TEST_DELAY_MS', '0'))
# ChannelSubscribe live data (Protocol 21). Opt-in, isolated development experiment only.
# The historian is READ on a timer. No database trigger is installed and no extra PLC traffic is
# created, so a subscriber can never slow acquisition. The poll period is what the server advertises
# as ChangeDetectionPeriod, and it is the real limit of how quickly a change can be noticed.
SUBSCRIBE_ENABLED = CHANNEL_DATA_ENABLED and os.getenv('WITSML_DEV_ETP_CHANNEL_SUBSCRIBE') == '1'
SUBSCRIPTION_POLL_SECONDS = float(os.getenv('WITSML_DEV_ETP_POLL_SECONDS') or 1)
SUBSCRIPTION_LIMIT = 20
SUBSCRIPTION_PAGE = 256
# Corrections are only detected inside this trailing window; an older correction is NOT delivered.
CORRECTION_WINDOW_SECONDS = int(os.getenv('WITSML_DEV_ETP_CORRECTION_WINDOW_S') or 300)
ANNOTATION_RETENTION_SECONDS = 3600
ANNOTATION_LIMIT = 200
if not 0 <= RANGE_TEST_DELAY_MS <= 250:
    raise RuntimeError('Invalid isolated range test delay')


def epoch_microseconds(timestamp):
    return (timestamp.astimezone(timezone.utc) - EPOCH) // timedelta(microseconds=1)


def channel_metadata(client, requests, channel_ids):
    if not requests:
        raise ValueError('At least one Channel URI is required')
    if len(requests) > 20:
        raise OverflowError('At most 20 channels per metadata request')
    metadata, errors = {}, {}
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            for key, uri in requests.items():
                match = CHANNEL_URI.fullmatch(uri)
                if not match:
                    errors[key] = {'code':9,'message':'Invalid Channel URI'}
                    continue
                try:
                    row, start, stop = channels.channel_index_bounds(conn,client,match.group(1))
                except LookupError:
                    errors[key] = {'code':11,'message':'Channel or indexed samples not found'}
                    continue
                if match.group(1) not in channel_ids:
                    if len(channel_ids) >= 100:
                        raise OverflowError('Session channel limit exceeded')
                    channel_ids[match.group(1)] = len(channel_ids)+1
                interval = {'startIndex':{'item':epoch_microseconds(start) if start is not None else None},
                            'endIndex':{'item':epoch_microseconds(stop) if stop is not None else None},
                            'uom':'s','depthDatum':''}
                metadata[key] = {'uri':uri,'id':channel_ids[match.group(1)],
                    'indexes':[{'indexKind':'DateTime','interval':interval,'direction':'Increasing',
                                'name':'TIME','uom':'s','depthDatum':'','indexPropertyKindUri':'','filterable':True}],
                    'channelName':row['mnemonic'],'dataKind':'typeDouble','uom':row['output_unit'],
                    'depthDatum':'','channelClassUri':f"eml:///{row['property_type']}({row['property_uuid']})",
                    'status':'Active' if row['publication_status']=='active' else 'Inactive',
                    'source':'','axisVectorLengths':[],'attributeMetadata':[],'customData':{}}
        finally:
            tx.rollback()
    return metadata, errors


def parse_channel_ranges(body, channel_ids):
    if not body['channelRanges']:
        raise ValueError('At least one channel range is required')
    if len(body['channelRanges']) > 10:
        raise OverflowError('At most 10 ranges per request')
    by_id = {value:key for key,value in channel_ids.items()}
    requests = []
    seen = set()
    for item in body['channelRanges']:
        if not item['channelIds']:
            raise ValueError('Each range requires at least one Channel ID')
        interval = item['interval']
        start, stop = interval['startIndex']['item'], interval['endIndex']['item']
        if item['secondaryIntervals'] or interval['uom'] != 's' or interval['depthDatum']:
            raise NotImplementedError('Only primary time ranges in seconds are supported')
        if (isinstance(start,bool) or isinstance(stop,bool) or not isinstance(start,int) or
                not isinstance(stop,int) or start > stop):
            raise ValueError('A bounded timestamp-microsecond interval is required')
        for channel_id in item['channelIds']:
            if channel_id not in by_id:
                raise LookupError('Channel ID not found in this session')
            if channel_id in seen:
                raise ValueError('Repeated channel ranges are not supported')
            seen.add(channel_id)
            requests.append((by_id[channel_id],channel_id,start,stop))
    if len(requests) > 20:
        raise OverflowError('At most 20 channels per range request')
    return sorted(requests)


def channel_ranges(client, body, channel_ids, limit=100):
    requests = parse_channel_ranges(body, channel_ids)
    data, more = [], False
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            for channel_uuid,channel_id,start,stop in requests:
                try:
                    lower,upper = EPOCH+timedelta(microseconds=start), EPOCH+timedelta(microseconds=stop)
                except OverflowError as exc:
                    raise ValueError('Timestamp out of range') from exc
                row, values, partial = channels.read_channel_history(conn,client,channel_uuid,lower,upper,
                                                                     limit=max(1,limit-len(data)))
                if len(data) == limit and values:
                    more = True
                    break
                data.extend({'channelId':channel_id,'indexes':[{'item':epoch_microseconds(timestamp)}],
                             'value':{'item':sample[row['mnemonic']]},'valueAttributes':[]} for timestamp,sample in values)
                if partial:
                    more = True
                    break
        finally:
            tx.rollback()
    return data, more


def produce_range_pages(client, requests, cancelled, output, limit=RANGE_ITEM_LIMIT):
    """Read one stable snapshot and apply backpressure via a two-page queue."""
    started = time.monotonic()

    def put(kind, value=None):
        while not cancelled.is_set():
            try:
                output.put((kind, value), timeout=0.1)
                return
            except Full:
                if time.monotonic() - started > RANGE_TIMEOUT_SECONDS:
                    raise TimeoutError('Range response backpressure timed out')

    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                conn.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                conn.execute(text("SET LOCAL statement_timeout = '5s'"))
                count = 0
                dated = [(channel_uuid, channel_id, EPOCH+timedelta(microseconds=start),
                          EPOCH+timedelta(microseconds=stop))
                         for channel_uuid, channel_id, start, stop in requests]
                for page in channels.iter_channel_range_pages(conn, client, dated, cancelled):
                    if cancelled.is_set():
                        return
                    if time.monotonic() - started > RANGE_TIMEOUT_SECONDS:
                        raise TimeoutError('Range read timed out')
                    remaining = limit - count
                    if len(page) > remaining:
                        if remaining:
                            put('page', page[:remaining])
                        put('limit')
                        return
                    put('page', page)
                    count += len(page)
                    if RANGE_TEST_DELAY_MS:
                        time.sleep(RANGE_TEST_DELAY_MS / 1000)
                put('done')
            finally:
                tx.rollback()
    except Exception as exc:
        # If the client has stalled with a full queue, the websocket deadline
        # handles the failure; do not block this worker while reporting it.
        try:
            output.put_nowait(('error', exc))
        except Full:
            pass
if STORE_ENABLED:
    schema_path = Path(os.environ.get('WITSML21_SCHEMA_ROOT', '')) / 'energyml/data/witsml/v2.1/xsd_schemas/WitsmlAllObjects.xsd'
    if not schema_path.is_file():
        raise RuntimeError('WITSML21_SCHEMA_ROOT must point to the extracted WITSML 2.1 package')
    SCHEMA = etree.XMLSchema(etree.parse(str(schema_path), etree.XMLParser(no_network=True, resolve_entities=False)))


def index_interval(start_microseconds, end_microseconds):
    """A primary time interval in the same units the range path already uses."""
    return {'startIndex': {'item': int(start_microseconds)}, 'endIndex': {'item': int(end_microseconds)},
            'uom': 's', 'depthDatum': ''}


def read_subscription_updates(client, wanted, now):
    """Read newly appended samples, and corrections where the client asked for them.

    One short read-only snapshot per poll. Every value returned is a stored sample read through the
    same grant, publication and assignment checks as the range path; nothing is interpolated, filled
    in or carried forward. Each subscription yields at most one page per poll, so a client that falls
    behind simply catches up over several polls instead of the server buffering without limit.
    """
    appended, corrections = {}, {}
    cancelled = threading.Event()
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            for key, channel_uuid, channel_id, cursor, changes, remembered in wanted:
                items = []
                lower = EPOCH + timedelta(microseconds=cursor + 1)
                if lower <= now:
                    for page in channels.iter_channel_range_pages(conn, client,
                            [(channel_uuid, channel_id, lower, now)], cancelled,
                            page_size=SUBSCRIPTION_PAGE):
                        items.extend(page)
                        if len(items) >= SUBSCRIPTION_PAGE:
                            del items[SUBSCRIPTION_PAGE:]
                            break
                appended[key] = items
                if not (changes and remembered):
                    continue
                # Re-read only the remembered window and report values that have actually changed.
                window_start = EPOCH + timedelta(microseconds=min(remembered))
                window_stop = EPOCH + timedelta(microseconds=max(remembered))
                current = {}
                for page in channels.iter_channel_range_pages(conn, client,
                        [(channel_uuid, channel_id, window_start, window_stop)], cancelled,
                        page_size=SUBSCRIPTION_PAGE):
                    for item in page:
                        current[item['indexes'][0]['item']] = item
                changed = [item for stamp, item in sorted(current.items())
                           if stamp in remembered and item['value']['item'] != remembered[stamp]]
                if changed:
                    corrections[key] = changed
        finally:
            tx.rollback()
    return appended, corrections


def resource(row, kind='Well'):
    active = 'Active' if row['status'] == 'active' else 'Inactive'
    changed = int(row['changed_at'].timestamp() * 1000000)
    created = int(row['created_at'].timestamp() * 1000000)
    return {'uri': f"eml:///witsml21.{kind}({row['object_uuid']})", 'alternateUris': [],
        'name': row['name'], 'sourceCount': None, 'targetCount': None,
        'lastChanged': changed, 'storeLastWrite': changed, 'storeCreated': created,
        'activeStatus': active, 'customData': {}}


def get_well_objects(client, body, allow_bore=False, allow_log=False, allow_channel=False):
    if body['format'] not in ('', 'xml'):
        raise ValueError('Only XML format is supported')
    if len(body['uris']) > 20:
        raise OverflowError('At most 20 URIs per request')
    result, errors = {}, {}
    total_bytes = 0
    with engine.connect() as conn:
        for key, uri in body['uris'].items():
            bore = BORE_URI.fullmatch(uri) if allow_bore else None
            log = LOG_URI.fullmatch(uri) if allow_log else None
            channel_set = SET_URI.fullmatch(uri) if allow_channel else None
            channel = CHANNEL_URI.fullmatch(uri) if allow_channel else None
            match = bore or log or channel_set or channel or WELL_URI.fullmatch(uri)
            if not match:
                errors[key] = {'code': 9, 'message': 'Invalid or unsupported Well URI'}
                continue
            if channel_set or channel:
                rows = channels.authorized_channels(conn, client,
                    set_uuid=match.group(1) if channel_set else None,
                    channel_uuid=match.group(1) if channel else None)
                if not rows:
                    errors[key] = {'code':11,'message':'Object not found'}
                    continue
                first = rows[0]
                if channel_set:
                    node = channels.channel_set_node(rows)
                    row = dict(first, object_uuid=first['set_uuid'], name=first['log_name'] + ' channels',
                               status='active' if any(r['publication_status']=='active' for r in rows) else 'inactive',
                               created_at=first['set_created'], changed_at=first['set_changed'])
                    kind = 'ChannelSet'
                else:
                    node = channels.channel_node(first)
                    row = dict(first, name=first['mnemonic'], status=first['publication_status'])
                    kind = 'Channel'
                xml = objects.validated_xml(node, SCHEMA)
                if len(xml) + total_bytes > 48000:
                    errors[key] = {'code':17,'message':'Experimental response size exceeded'}
                    continue
                total_bytes += len(xml)
                result[key] = {'resource':resource(row,kind),'format':'xml','blobId':None,'data':xml}
                continue
            if log:
                row = conn.execute(text('''SELECT l.*,w.status,b.object_uuid AS parent_uuid,b.name AS parent_name
                    FROM witsml21_dev_log_resources l
                    JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.bore_uid
                    JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                    JOIN witsml_dev_grants g ON g.rig_id=w.rig_id
                    JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                    WHERE g.username=:user AND l.object_uuid=CAST(:id AS uuid)
                    AND l.deleted_at IS NULL AND b.deleted_at IS NULL AND w.deleted_at IS NULL'''),
                    {'user':client,'id':match.group(1)}).mappings().first()
            elif bore:
                row = conn.execute(text('''SELECT b.*, w.status,w.object_uuid AS parent_uuid,w.name AS parent_name
                    FROM witsml21_dev_bore_resources b JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                    JOIN witsml_dev_grants g ON g.rig_id=w.rig_id
                    JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                    WHERE g.username=:user AND b.object_uuid=CAST(:id AS uuid)
                    AND b.deleted_at IS NULL AND w.deleted_at IS NULL'''),
                    {'user': client, 'id': match.group(1)}).mappings().first()
            else:
                row = conn.execute(text('''SELECT r.* FROM witsml21_dev_well_resources r
                JOIN witsml_dev_grants g ON g.rig_id=r.rig_id
                JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                WHERE g.username=:user AND r.object_uuid=CAST(:id AS uuid) AND r.deleted_at IS NULL'''),
                {'user': client, 'id': match.group(1)}).mappings().first()
            if row is None:
                errors[key] = {'code': 11, 'message': 'Well not found'}
                continue
            status = 'active' if row['status'] == 'active' else 'inactive'
            log_channels = channels.authorized_channels(conn, client, log_uuid=str(row['object_uuid'])) if log and allow_channel else []
            node = (objects.log(row['object_uuid'], row['name'], 'Drillbit Twin', row['created_at'], status,
                                row['parent_uuid'], row['parent_name'],
                                channel_sets=(channels.channel_set_node(log_channels),) if log_channels else ()) if log else
                    objects.wellbore(row['object_uuid'], row['name'], 'Drillbit Twin', row['created_at'], status,
                                     row['parent_uuid'], row['parent_name']) if bore else
                    objects.well(row['object_uuid'], row['name'], 'Drillbit Twin', row['created_at'], status))
            xml = objects.validated_xml(node, SCHEMA)
            if len(xml) + total_bytes > 48000:
                errors[key] = {'code':17,'message':'Experimental response size exceeded'}
                continue
            total_bytes += len(xml)
            result[key] = {'resource': resource(row, 'Log' if log else 'Wellbore' if bore else 'Well'), 'format': 'xml', 'blobId': None, 'data': xml}
    return result, errors


def discover_wells(client, body, allow_bore=False, allow_log=False, allow_channel=False):
    context = body['context']
    log_parent = LOG_URI.fullmatch(context['uri']) if allow_channel else None
    set_parent = SET_URI.fullmatch(context['uri']) if allow_channel else None
    if log_parent or set_parent:
        if (body['scope'] != 'targets' or context['depth'] != 1 or context['navigableEdges'] not in ('Primary', 'Both')
                or body['includeEdges'] or body['countObjects'] or context['includeSecondarySources']
                or context['includeSecondaryTargets']):
            raise ValueError('Channel discovery supports targets, depth 1, primary edges and no expansions')
        with engine.connect() as conn:
            rows = channels.authorized_channels(conn, client,
                log_uuid=log_parent.group(1) if log_parent else None,
                set_uuid=set_parent.group(1) if set_parent else None)
            if not rows and log_parent:
                allowed = conn.execute(text('''SELECT 1 FROM witsml21_dev_log_resources l
                    JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.bore_uid
                    JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                    JOIN witsml_dev_grants g ON g.rig_id=w.rig_id JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                    WHERE g.username=:user AND l.object_uuid=CAST(:id AS uuid)
                    AND l.deleted_at IS NULL AND b.deleted_at IS NULL AND w.deleted_at IS NULL'''),
                    {'user':client,'id':log_parent.group(1)}).first()
                if not allowed:
                    raise LookupError('Log not found')
            elif not rows:
                raise LookupError('ChannelSet not found')
        kinds = context['dataObjectTypes']
        if log_parent:
            if not rows or (kinds and not any(t in ('witsml21.ChannelSet','witsml21.*') for t in kinds)):
                return []
            first = rows[0]
            result_rows = [dict(first, object_uuid=first['set_uuid'], name=first['log_name']+' channels',
                                status='active' if any(r['publication_status']=='active' for r in rows) else 'inactive',
                                created_at=first['set_created'], changed_at=first['set_changed'])]
            kind = 'ChannelSet'
        else:
            if kinds and not any(t in ('witsml21.Channel','witsml21.*') for t in kinds):
                return []
            result_rows = [dict(row,name=row['mnemonic'],status=row['publication_status']) for row in rows]
            kind = 'Channel'
        return [resource(row,kind) for row in result_rows
                if (not body['activeStatusFilter'] or body['activeStatusFilter'] == ('Active' if row['status'] == 'active' else 'Inactive'))
                and (body['storeLastWriteFilter'] is None or int(row['changed_at'].timestamp()*1000000) > body['storeLastWriteFilter'])]
    bore_parent = BORE_URI.fullmatch(context['uri']) if allow_log else None
    if bore_parent:
        if (body['scope'] != 'sources' or context['depth'] != 1 or context['navigableEdges'] not in ('Primary', 'Both')
                or body['includeEdges'] or body['countObjects'] or context['includeSecondarySources']
                or context['includeSecondaryTargets']):
            raise ValueError('Log discovery supports sources, depth 1, primary edges and no expansions')
        params = {'user':client,'id':bore_parent.group(1)}
        with engine.connect() as conn:
            allowed = conn.execute(text('''SELECT 1 FROM witsml21_dev_bore_resources b
                JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                JOIN witsml_dev_grants g ON g.rig_id=w.rig_id JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                WHERE g.username=:user AND b.object_uuid=CAST(:id AS uuid) AND b.deleted_at IS NULL AND w.deleted_at IS NULL'''), params).first()
            if not allowed:
                raise LookupError('Wellbore not found')
            rows = conn.execute(text('''SELECT l.*,w.status FROM witsml21_dev_log_resources l
                JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.bore_uid
                JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                JOIN witsml_dev_grants g ON g.rig_id=w.rig_id JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                WHERE g.username=:user AND b.object_uuid=CAST(:id AS uuid) AND l.deleted_at IS NULL
                AND b.deleted_at IS NULL AND w.deleted_at IS NULL ORDER BY l.object_uuid LIMIT 101'''), params).mappings().all()
        if len(rows) > 100:
            raise OverflowError('Discovery result exceeds experimental limit')
        types = context['dataObjectTypes']
        return [resource(row, 'Log') for row in rows
                if (not types or any(t in ('witsml21.Log','witsml21.*') for t in types))
                and (not body['activeStatusFilter'] or body['activeStatusFilter'] == ('Active' if row['status'] == 'active' else 'Inactive'))
                and (body['storeLastWriteFilter'] is None or int(row['changed_at'].timestamp()*1000000) > body['storeLastWriteFilter'])]
    parent = WELL_URI.fullmatch(context['uri']) if allow_bore else None
    if parent:
        if (body['scope'] != 'sources' or context['depth'] != 1 or context['navigableEdges'] not in ('Primary', 'Both')
                or body['includeEdges'] or body['countObjects'] or context['includeSecondarySources']
                or context['includeSecondaryTargets']):
            raise ValueError('Wellbore discovery supports sources, depth 1, primary edges and no expansions')
        with engine.connect() as conn:
            allowed = conn.execute(text('''SELECT 1 FROM witsml21_dev_well_resources w
                JOIN witsml_dev_grants g ON g.rig_id=w.rig_id JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                WHERE g.username=:user AND w.object_uuid=CAST(:id AS uuid) AND w.deleted_at IS NULL'''),
                {'user': client, 'id': parent.group(1)}).first()
            if not allowed:
                raise LookupError('Well not found')
            rows = conn.execute(text('''SELECT b.*,w.status FROM witsml21_dev_bore_resources b
                JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
                JOIN witsml_dev_grants g ON g.rig_id=w.rig_id JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
                WHERE g.username=:user AND w.object_uuid=CAST(:id AS uuid) AND w.deleted_at IS NULL
                AND b.deleted_at IS NULL ORDER BY b.object_uuid LIMIT 101'''),
                {'user': client, 'id': parent.group(1)}).mappings().all()
        if len(rows) > 100:
            raise OverflowError('Discovery result exceeds experimental limit')
        types = context['dataObjectTypes']
        return [resource(row, 'Wellbore') for row in rows
                if (not types or any(t in ('witsml21.Wellbore','witsml21.*') for t in types))
                and (not body['activeStatusFilter'] or body['activeStatusFilter'] == ('Active' if row['status'] == 'active' else 'Inactive'))
                and (body['storeLastWriteFilter'] is None or int(row['changed_at'].timestamp()*1000000) > body['storeLastWriteFilter'])]
    if (context['uri'] != 'eml:///' or body['includeEdges'] or body['countObjects'] or
            context['includeSecondarySources'] or context['includeSecondaryTargets']):
        raise ValueError('Only default-dataspace Well discovery without edges or counts is supported')
    types = context['dataObjectTypes']
    if types and not any(t in ('witsml21.Well', 'witsml21.*') for t in types):
        return []
    with engine.connect() as conn:
        rows = conn.execute(text('''SELECT r.* FROM witsml21_dev_well_resources r
            JOIN witsml_dev_grants g ON g.rig_id=r.rig_id
            JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
            WHERE g.username=:user AND r.deleted_at IS NULL ORDER BY r.object_uuid LIMIT 101'''),
            {'user': client}).mappings().all()
    if len(rows) > 100:
        raise OverflowError('Discovery result exceeds experimental limit')
    resources = []
    for row in rows:
        active = 'Active' if row['status'] == 'active' else 'Inactive'
        changed = int(row['changed_at'].timestamp() * 1000000)
        created = int(row['created_at'].timestamp() * 1000000)
        if body['activeStatusFilter'] and body['activeStatusFilter'] != active:
            continue
        if body['storeLastWriteFilter'] is not None and changed <= body['storeLastWriteFilter']:
            continue
        resources.append(resource(row))
    return resources


@app.get('/internal/health')
def health(request: Request):
    expected = os.getenv('WITSML_DEV_ETP_HEALTH_TOKEN', '')
    supplied = request.headers.get('x-witsml-health', '')
    if not expected or not hmac.compare_digest(expected, supplied):
        return Response(status_code=404)
    return {'service': 'etp12-core-experiment', 'ready': True}


@app.websocket('/etp12')
async def etp(websocket: WebSocket):
    # This experiment is only safe on loopback behind TLS; no data protocols are exposed.
    if websocket.client.host not in ('127.0.0.1', '::1') or websocket.url.scheme != 'wss':
        await websocket.close(code=1008)
        return
    authorization = websocket.headers.get('authorization', '')
    client = authenticate(engine, authorization)
    if not client or not active_rig_grants(engine, client) or codec.SUBPROTOCOL not in websocket.scope.get('subprotocols', []):
        await websocket.close(code=1008)
        return
    credential_stamp = active_credential_stamp(engine, client)
    if credential_stamp is None:
        await websocket.close(code=1008)
        return
    await websocket.accept(subprotocol=codec.SUBPROTOCOL)
    next_id = 2
    session_open = False
    discovery_negotiated = False
    store_negotiated = False
    bore_negotiated = False
    log_negotiated = False
    channel_negotiated = False
    channel_data_negotiated = False
    channel_ids = {}
    range_limit = RANGE_ITEM_LIMIT
    pending_events = deque()
    subscribe_negotiated = False
    subscriptions = {}          # subscription key -> channel, cursor, remembered values for corrections
    annotations = {}            # channel id -> change annotations this session observed
    receiver = None

    async def deliver_updates():
        """Poll once for new samples and corrections and send them. False means the session must end."""
        nonlocal next_id
        if not subscriptions:
            return True
        # A subscriber can stay silent for hours, so access is re-checked on every poll and not only
        # when a message arrives; revocation must stop the data, not wait for the client to speak.
        stamp = active_credential_stamp(engine, client)
        if (stamp is None or not hmac.compare_digest(stamp, credential_stamp)
                or not active_rig_grants(engine, client)):
            stopped = {key: sub['id'] for key, sub in subscriptions.items()}
            subscriptions.clear()
            await websocket.send_bytes(codec.encode(21, 'SubscriptionsStopped',
                {'reason': 'Client access revoked', 'channelIds': stopped}, next_id, 0))
            next_id += 2
            await websocket.close(code=1008, reason='Client access revoked')
            return False
        now = datetime.now(timezone.utc)
        wanted = [(key, sub['uuid'], sub['id'], sub['cursor'], sub['changes'], dict(sub['remembered']))
                  for key, sub in subscriptions.items()]
        try:
            appended, corrections = await asyncio.to_thread(read_subscription_updates, client, wanted, now)
        except (SQLAlchemyError, ValueError, LookupError, OverflowError, TimeoutError):
            stopped = {key: sub['id'] for key, sub in subscriptions.items()}
            subscriptions.clear()
            await websocket.send_bytes(codec.encode(21, 'SubscriptionsStopped',
                {'reason': 'Subscription read failed', 'channelIds': stopped}, next_id, 0))
            next_id += 2
            return True
        horizon = epoch_microseconds(now) - CORRECTION_WINDOW_SECONDS * 1_000_000
        for key, items in appended.items():
            sub = subscriptions.get(key)
            if sub is None or not items:
                continue
            await websocket.send_bytes(codec.encode(21, 'ChannelData', {'data': items},
                next_id, sub['correlation']))
            next_id += 2
            sub['cursor'] = items[-1]['indexes'][0]['item']
            if sub['changes']:
                for item in items:
                    sub['remembered'][item['indexes'][0]['item']] = item['value']['item']
                for old in [stamp_us for stamp_us in sub['remembered'] if stamp_us < horizon]:
                    del sub['remembered'][old]
        for key, items in corrections.items():
            sub = subscriptions.get(key)
            if sub is None or not items:
                continue
            first, last = items[0]['indexes'][0]['item'], items[-1]['indexes'][0]['item']
            change_time = epoch_microseconds(now)
            await websocket.send_bytes(codec.encode(21, 'RangeReplaced',
                {'changeTime': change_time, 'channelIds': [sub['id']],
                 'changedInterval': index_interval(first, last), 'data': items},
                next_id, sub['correlation']))
            next_id += 2
            for item in items:
                sub['remembered'][item['indexes'][0]['item']] = item['value']['item']
            record = annotations.setdefault(sub['id'], [])
            record.append({'changeTime': change_time, 'interval': index_interval(first, last)})
            del record[:-ANNOTATION_LIMIT]
        return True
    try:
        while True:
            if pending_events:
                event = pending_events.popleft()
            else:
                if receiver is None:
                    receiver = asyncio.create_task(websocket.receive())
                ready, _ = await asyncio.wait(
                    {receiver}, timeout=SUBSCRIPTION_POLL_SECONDS if subscriptions else IDLE_SECONDS)
                if not ready:
                    if subscriptions:
                        # Being served data is not being idle: poll instead of closing the session.
                        if not await deliver_updates():
                            return
                        continue
                    await websocket.close(code=1008, reason='Idle timeout')
                    return
                event = receiver.result()
                receiver = None
            if event['type'] == 'websocket.disconnect':
                return
            payload = event.get('bytes')
            if payload is None:
                await websocket.close(code=1003, reason='Binary ETP messages required')
                return
            if len(payload) > 65536:
                await websocket.close(code=1009)
                return
            current_stamp = active_credential_stamp(engine, client)
            if (current_stamp is None or not hmac.compare_digest(current_stamp, credential_stamp)
                    or not active_rig_grants(engine, client)):
                await websocket.close(code=1008, reason='Client access revoked')
                return
            try:
                message = codec.decode(payload)
            except Exception:
                await websocket.close(code=1007, reason='Malformed ETP message')
                return
            header, name = message['header'], message['name']
            if name == 'RequestSession' and not session_open and header['protocol'] == 0:
                protocols = message['body']['requestedProtocols']
                bore_negotiated = BORE_ENABLED and any(
                    o['qualifiedType'] in ('witsml21.Wellbore', 'witsml21.*')
                    for o in message['body']['supportedDataObjects'])
                log_negotiated = LOG_ENABLED and bore_negotiated and any(
                    o['qualifiedType'] in ('witsml21.Log', 'witsml21.*')
                    for o in message['body']['supportedDataObjects'])
                requested_types = {o['qualifiedType'] for o in message['body']['supportedDataObjects']}
                channel_negotiated = CHANNEL_ENABLED and log_negotiated and (
                    'witsml21.*' in requested_types or {'witsml21.ChannelSet','witsml21.Channel'} <= requested_types)
                channel_data_negotiated = CHANNEL_DATA_ENABLED and channel_negotiated and any(
                    p['protocol'] == 21 and p['protocolVersion']['major'] == 1 and p['protocolVersion']['minor'] == 2
                    and p['role'] == 'customer' for p in protocols)
                if channel_data_negotiated:
                    data_protocol = next(p for p in protocols if p['protocol'] == 21 and p['role'] == 'customer'
                                         and p['protocolVersion']['major'] == 1 and p['protocolVersion']['minor'] == 2)
                    requested_limit = data_protocol['protocolCapabilities'].get('MaxRangeDataItemCount', {}).get('item')
                    if requested_limit is not None:
                        if (isinstance(requested_limit, bool) or not isinstance(requested_limit, int)
                                or requested_limit < RANGE_ITEM_LIMIT):
                            channel_data_negotiated = False
                        else:
                            range_limit = min(RANGE_ITEM_LIMIT, requested_limit)
                subscribe_negotiated = SUBSCRIBE_ENABLED and channel_data_negotiated
                if not any(p['protocol'] == 0 and p['protocolVersion']['major'] == 1 and p['protocolVersion']['minor'] == 2 for p in protocols):
                    await websocket.close(code=1008)
                    return
                discovery_negotiated = DISCOVERY_ENABLED and any(
                    p['protocol'] == 3 and p['protocolVersion']['major'] == 1 and p['protocolVersion']['minor'] == 2
                    and p['role'] == 'customer' for p in protocols) and any(
                    o['qualifiedType'] in ('witsml21.Well', 'witsml21.*') for o in message['body']['supportedDataObjects'])
                store_negotiated = STORE_ENABLED and any(
                    p['protocol'] == 4 and p['protocolVersion']['major'] == 1 and p['protocolVersion']['minor'] == 2
                    and p['role'] == 'customer' for p in protocols) and any(
                    o['qualifiedType'] in ('witsml21.Well', 'witsml21.*') for o in message['body']['supportedDataObjects'])
                supported = [{'protocol': 0, 'protocolVersion': {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0}, 'role': 'server', 'protocolCapabilities': {}}]
                if discovery_negotiated:
                    supported.append({'protocol': 3, 'protocolVersion': {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0}, 'role': 'store', 'protocolCapabilities': {}})
                if store_negotiated:
                    supported.append({'protocol': 4, 'protocolVersion': {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0}, 'role': 'store', 'protocolCapabilities': {}})
                if channel_data_negotiated:
                    capabilities = {'MaxRangeDataItemCount':{'item':RANGE_ITEM_LIMIT},
                                    'MaxRangeChannelCount':{'item':20}}
                    if subscribe_negotiated:
                        # How often the historian is read, and therefore the real limit of how
                        # quickly any change can be noticed. It is not a delivery guarantee.
                        capabilities['ChangeDetectionPeriod'] = {'item': int(SUBSCRIPTION_POLL_SECONDS)}
                        capabilities['MaxSubscriptionCount'] = {'item': SUBSCRIPTION_LIMIT}
                    supported.append({'protocol':21, 'protocolVersion':{'major':1,'minor':2,'revision':0,'patch':0},
                                      'role':'store','protocolCapabilities':capabilities})
                body = {'applicationName': 'Drillbit Twin isolated transport experiment', 'applicationVersion': 'dev',
                        'serverInstanceId': uuid.uuid4().bytes,
                        'supportedProtocols': supported,
                        'supportedDataObjects': (([{'qualifiedType': 'witsml21.Well', 'dataObjectCapabilities': {}}] +
                            ([{'qualifiedType': 'witsml21.Wellbore', 'dataObjectCapabilities': {}}] if bore_negotiated else []) +
                            ([{'qualifiedType': 'witsml21.Log', 'dataObjectCapabilities': {}}] if log_negotiated else []) +
                            ([{'qualifiedType': t, 'dataObjectCapabilities': {}} for t in ('witsml21.ChannelSet','witsml21.Channel')] if channel_negotiated else []))
                            if discovery_negotiated or store_negotiated or channel_data_negotiated else []), 'supportedCompression': '', 'supportedFormats': ['xml'] if store_negotiated else [],
                        'currentDateTime': int(time.time()*1000000), 'earliestRetainedChangeTime': 0,
                        'sessionId': uuid.uuid4().bytes, 'endpointCapabilities': {}}
                await websocket.send_bytes(codec.encode(0, 'OpenSession', body, next_id, header['messageId']))
                next_id += 2
                session_open = True
            elif name == 'GetDataObjects' and session_open and store_negotiated and header['protocol'] == 4:
                try:
                    data, errors = get_well_objects(client, message['body'], bore_negotiated, log_negotiated, channel_negotiated)
                    if data or not errors:
                        await websocket.send_bytes(codec.encode(4, 'GetDataObjectsResponse', {'dataObjects': data}, next_id,
                            header['messageId'], flags=1 if errors else 2))
                        next_id += 2
                    if errors:
                        await websocket.send_bytes(codec.encode(4, 'ProtocolException', {'error': None, 'errors': errors},
                            next_id, header['messageId'], flags=3 if data else 2))
                        next_id += 2
                except (ValueError, OverflowError) as exc:
                    await websocket.send_bytes(codec.encode(4, 'ProtocolException',
                        {'error': {'code': 12 if isinstance(exc, OverflowError) else 7, 'message': str(exc)}, 'errors': {}}, next_id, header['messageId']))
                    next_id += 2
            elif name == 'GetChannelMetadata' and session_open and channel_data_negotiated and header['protocol'] == 21:
                try:
                    metadata, errors = channel_metadata(client,message['body']['uris'],channel_ids)
                    if metadata or not errors:
                        await websocket.send_bytes(codec.encode(21,'GetChannelMetadataResponse',{'metadata':metadata},
                            next_id,header['messageId'],flags=1 if errors else 2))
                        next_id += 2
                    if errors:
                        await websocket.send_bytes(codec.encode(21,'ProtocolException',{'error':None,'errors':errors},
                            next_id,header['messageId'],flags=3 if metadata else 2))
                        next_id += 2
                except (ValueError,OverflowError,SQLAlchemyError) as exc:
                    code = 12 if isinstance(exc,OverflowError) else 6 if isinstance(exc,SQLAlchemyError) else 5
                    await websocket.send_bytes(codec.encode(21,'ProtocolException',
                        {'error':{'code':code,'message':'Channel metadata request failed'},'errors':{}},next_id,header['messageId']))
                    next_id += 2
            elif name == 'GetRanges' and session_open and channel_data_negotiated and header['protocol'] == 21:
                try:
                    requests = parse_channel_ranges(message['body'], channel_ids)
                    request_uuid = message['body']['requestUuid']
                    output = Queue(maxsize=2)
                    cancelled = threading.Event()
                    worker = threading.Thread(target=produce_range_pages,
                        args=(client, requests, cancelled, output, range_limit), daemon=True)
                    worker.start()
                    receiver = asyncio.create_task(websocket.receive())
                    item_task = asyncio.create_task(asyncio.to_thread(output.get, True, 0.1))
                    last_page = None
                    async def send_range_response(name, body, flags=2):
                        payload = codec.encode(21, name, body, next_id, header['messageId'], flags=flags)
                        await asyncio.wait_for(websocket.send_bytes(payload), timeout=10)
                    try:
                        while True:
                            ready, _ = await asyncio.wait((item_task, receiver),
                                timeout=RANGE_TIMEOUT_SECONDS + 5,
                                return_when=asyncio.FIRST_COMPLETED)
                            if not ready:
                                raise TimeoutError('Range response timed out')
                            if receiver in ready:
                                incoming = receiver.result()
                                if incoming['type'] == 'websocket.disconnect':
                                    return
                                incoming_payload = incoming.get('bytes')
                                try:
                                    incoming_message = codec.decode(incoming_payload) if incoming_payload else None
                                except Exception:
                                    incoming_message = None
                                if (incoming_message and incoming_message['name'] == 'CancelGetRanges'
                                        and incoming_message['header']['protocol'] == 21
                                        and incoming_message['body']['requestUuid'] == request_uuid):
                                    cancelled.set()
                                    await send_range_response('GetRangesResponse', {'data':last_page or []})
                                    next_id += 2
                                    break
                                if len(pending_events) >= 10:
                                    raise OverflowError('Too many pending requests during range read')
                                pending_events.append(incoming)
                                receiver = asyncio.create_task(websocket.receive())
                            if item_task in ready:
                                try:
                                    kind, value = item_task.result()
                                except Empty:
                                    item_task = asyncio.create_task(asyncio.to_thread(output.get, True, 0.1))
                                    continue
                                if kind == 'page':
                                    if last_page is not None:
                                        await send_range_response('GetRangesResponse', {'data':last_page}, flags=1)
                                        next_id += 2
                                    last_page = value
                                elif kind == 'done':
                                    await send_range_response('GetRangesResponse', {'data':last_page or []})
                                    next_id += 2
                                    break
                                elif kind in ('limit','error'):
                                    if last_page is not None:
                                        await send_range_response('GetRangesResponse', {'data':last_page}, flags=1)
                                        next_id += 2
                                    code = (30 if kind == 'limit' else 12 if isinstance(value, OverflowError) else
                                            1002 if isinstance(value, LookupError) else 6 if isinstance(value, (SQLAlchemyError, TimeoutError)) else 5)
                                    await send_range_response('ProtocolException',
                                        {'error':{'code':code,'message':'Range limit exceeded' if kind == 'limit' else 'Channel range request failed'},
                                         'errors':{}}, flags=3 if last_page is not None else 2)
                                    next_id += 2
                                    break
                                item_task = asyncio.create_task(asyncio.to_thread(output.get, True, 0.1))
                    finally:
                        cancelled.set()
                        receiver.cancel()
                        item_task.cancel()
                        await asyncio.gather(receiver,item_task,return_exceptions=True)
                        receiver = None
                        await asyncio.to_thread(worker.join, 6)
                except (ValueError,OverflowError,LookupError,NotImplementedError,SQLAlchemyError,TimeoutError) as exc:
                    if isinstance(exc, TimeoutError):
                        await websocket.close(code=1011, reason='Range response timed out')
                        return
                    code = (7 if isinstance(exc,NotImplementedError) else 12 if isinstance(exc,OverflowError) else
                            1002 if isinstance(exc,LookupError) else 6 if isinstance(exc,(SQLAlchemyError,TimeoutError)) else 5)
                    await websocket.send_bytes(codec.encode(21,'ProtocolException',
                        {'error':{'code':code,'message':'Channel range request failed'},'errors':{}},next_id,header['messageId']))
                    next_id += 2
            elif name == 'CancelGetRanges' and session_open and channel_data_negotiated and header['protocol'] == 21:
                await websocket.send_bytes(codec.encode(21,'ProtocolException',
                    {'error':{'code':8,'message':'Range request is not active'},'errors':{}},
                    next_id,header['messageId']))
                next_id += 2
            elif name in ('PutDataObjects', 'DeleteDataObjects') and session_open and store_negotiated and header['protocol'] == 4:
                await websocket.send_bytes(codec.encode(4, 'ProtocolException',
                    {'error': {'code': 6, 'message': 'Read-only service'}, 'errors': {}}, next_id, header['messageId']))
                next_id += 2
            elif name == 'GetResources' and session_open and discovery_negotiated and header['protocol'] == 3:
                try:
                    resources = discover_wells(client, message['body'], bore_negotiated, log_negotiated, channel_negotiated)
                    await websocket.send_bytes(codec.encode(3, 'GetResourcesResponse', {'resources': resources}, next_id, header['messageId']))
                except (ValueError, OverflowError, LookupError) as exc:
                    await websocket.send_bytes(codec.encode(3, 'ProtocolException',
                        {'error': {'code': 12 if isinstance(exc, OverflowError) else 11 if isinstance(exc, LookupError) else 7, 'message': str(exc)}, 'errors': {}}, next_id, header['messageId']))
                next_id += 2
            elif name == 'SubscribeChannels' and session_open and subscribe_negotiated and header['protocol'] == 21:
                by_id = {value: key for key, value in channel_ids.items()}
                success, errors = {}, {}
                now_microseconds = epoch_microseconds(datetime.now(timezone.utc))
                for key, info in message['body']['channels'].items():
                    if key in subscriptions:
                        errors[key] = {'code': 8, 'message': 'Subscription already active'}
                    elif len(subscriptions) >= SUBSCRIPTION_LIMIT:
                        errors[key] = {'code': 30, 'message': 'Subscription limit reached'}
                    elif info['channelId'] not in by_id:
                        errors[key] = {'code': 11, 'message': 'Channel ID not found in this session'}
                    elif info['requestLatestIndexCount'] is not None:
                        # Reading backwards from the end is not implemented; saying so is better than
                        # returning an approximate count and calling it the latest readings.
                        errors[key] = {'code': 7, 'message': 'requestLatestIndexCount is not supported'}
                    elif (isinstance(info['startIndex']['item'], bool)
                          or not isinstance(info['startIndex']['item'], (int, type(None)))):
                        errors[key] = {'code': 9, 'message': 'Only a timestamp-microsecond start index is supported'}
                    else:
                        start = info['startIndex']['item']
                        subscriptions[key] = {'uuid': by_id[info['channelId']], 'id': info['channelId'],
                            'cursor': now_microseconds if start is None else start - 1,
                            'changes': bool(info['dataChanges']), 'remembered': {},
                            'correlation': header['messageId']}
                        success[key] = ''
                await websocket.send_bytes(codec.encode(21, 'SubscribeChannelsResponse', {'success': success},
                    next_id, header['messageId'], flags=1 if errors else 2))
                next_id += 2
                if errors:
                    await websocket.send_bytes(codec.encode(21, 'ProtocolException', {'error': None, 'errors': errors},
                        next_id, header['messageId'], flags=3 if success else 2))
                    next_id += 2
                if success and not await deliver_updates():
                    return
            elif name == 'UnsubscribeChannels' and session_open and subscribe_negotiated and header['protocol'] == 21:
                stopped = {}
                for key, channel_id in message['body']['channelIds'].items():
                    for active in [k for k, v in subscriptions.items() if v['id'] == channel_id]:
                        subscriptions.pop(active)
                        stopped[key] = channel_id
                await websocket.send_bytes(codec.encode(21, 'SubscriptionsStopped',
                    {'reason': 'Unsubscribed by client', 'channelIds': stopped}, next_id, header['messageId']))
                next_id += 2
            elif name == 'GetChangeAnnotations' and session_open and subscribe_negotiated and header['protocol'] == 21:
                # Only changes this server actually observed while running are reported. A correction
                # older than the detection window was never seen and is not invented here.
                now_microseconds = epoch_microseconds(datetime.now(timezone.utc))
                retained = now_microseconds - ANNOTATION_RETENTION_SECONDS * 1_000_000
                for channel_id in list(annotations):
                    annotations[channel_id] = [a for a in annotations[channel_id] if a['changeTime'] >= retained]
                changes = {}
                for key, request in message['body']['channels'].items():
                    per_channel = {}
                    for channel_id in request['channelIds']:
                        found = [a for a in annotations.get(channel_id, []) if a['changeTime'] >= request['sinceChangeTime']]
                        per_channel[str(channel_id)] = found[-1:] if message['body']['latestOnly'] else found
                    changes[key] = {'responseTimestamp': now_microseconds, 'changes': per_channel}
                await websocket.send_bytes(codec.encode(21, 'GetChangeAnnotationsResponse', {'changes': changes},
                    next_id, header['messageId']))
                next_id += 2
            elif name == 'Ping' and session_open and header['protocol'] == 0:
                await websocket.send_bytes(codec.encode(0, 'Pong', {'currentDateTime': int(time.time()*1000000)}, next_id, header['messageId']))
                next_id += 2
            elif name == 'CloseSession' and session_open:
                await websocket.close(code=1000)
                return
            elif session_open:
                code = 4 if header['protocol'] != 0 else 7
                reason = 'Protocol not negotiated' if code == 4 else 'Operation not supported'
                await websocket.send_bytes(codec.encode(header['protocol'], 'ProtocolException',
                    {'error': {'code': code, 'message': reason}, 'errors': {}},
                    next_id, header['messageId']))
                next_id += 2
            else:
                await websocket.close(code=1008)
                return
    except (WebSocketDisconnect, ValueError, KeyError, EOFError):
        return
    finally:
        if receiver is not None:
            receiver.cancel()
