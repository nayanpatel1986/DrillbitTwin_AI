"""Explicit channel publication in the disposable WITSML development database.

This registry alone does not enable any ETP protocol or poll a device.
"""
from uuid import uuid4
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import text

from services.witsml_dev_access import require_dev
from services import witsml21_dev_objects as objects
from services.witsml_history import read_assigned_page
from services.witsml_publishing import ChannelMapping, PublishedLog

RANGE_PAGE_SIZE = 256
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def install_channel_registry(engine):
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_channel_sets (
            well_id integer NOT NULL, bore_uid text NOT NULL, log_uid text NOT NULL,
            object_uuid uuid NOT NULL UNIQUE, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), deleted_at timestamptz,
            PRIMARY KEY(well_id,bore_uid,log_uid))'''))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_channels (
            id bigserial PRIMARY KEY, well_id integer NOT NULL, bore_uid text NOT NULL,
            log_uid text NOT NULL, mnemonic text NOT NULL, object_uuid uuid NOT NULL UNIQUE,
            publication_status text CHECK (publication_status IN ('active','inactive')),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), deleted_at timestamptz)'''))
        conn.execute(text("ALTER TABLE witsml21_dev_channels ADD COLUMN IF NOT EXISTS publication_status text CHECK (publication_status IN ('active','inactive'))"))
        conn.execute(text('''CREATE UNIQUE INDEX IF NOT EXISTS witsml21_dev_one_active_channel
            ON witsml21_dev_channels(well_id,bore_uid,log_uid,mnemonic) WHERE deleted_at IS NULL'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_invalidate_channel() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF TG_OP='DELETE' OR NEW IS DISTINCT FROM OLD THEN
                UPDATE witsml21_dev_channels SET deleted_at=clock_timestamp(),changed_at=clock_timestamp()
                WHERE well_id=OLD.well_id AND bore_uid=OLD.wellbore_uid AND log_uid=OLD.log_uid
                  AND mnemonic=OLD.mnemonic AND deleted_at IS NULL;
                IF FOUND THEN
                    UPDATE witsml21_dev_log_resources SET changed_at=clock_timestamp(),revision=revision+1
                      WHERE well_id=OLD.well_id AND bore_uid=OLD.wellbore_uid AND log_uid=OLD.log_uid AND deleted_at IS NULL;
                END IF;
            END IF;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$'''))
        for table in ('witsml_dev_curves', 'witsml21_dev_channel_references'):
            conn.execute(text(f'DROP TRIGGER IF EXISTS witsml21_dev_invalidate_channel ON {table}'))
            conn.execute(text(f'''CREATE TRIGGER witsml21_dev_invalidate_channel AFTER UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION witsml21_dev_invalidate_channel()'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_channel_parent() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF NEW.changed_at IS DISTINCT FROM OLD.changed_at OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
                UPDATE witsml21_dev_channel_sets SET changed_at=clock_timestamp(),
                    deleted_at=CASE WHEN NEW.deleted_at IS NOT NULL THEN clock_timestamp() ELSE deleted_at END
                    WHERE well_id=NEW.well_id AND bore_uid=NEW.bore_uid AND log_uid=NEW.log_uid AND deleted_at IS NULL;
                UPDATE witsml21_dev_channels SET changed_at=clock_timestamp(),
                    deleted_at=CASE WHEN NEW.deleted_at IS NOT NULL THEN clock_timestamp() ELSE deleted_at END
                    WHERE well_id=NEW.well_id AND bore_uid=NEW.bore_uid AND log_uid=NEW.log_uid AND deleted_at IS NULL;
            END IF;
            RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_channel_parent ON witsml21_dev_log_resources'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_channel_parent AFTER UPDATE ON witsml21_dev_log_resources
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_channel_parent()'''))


def publish_channel(engine, well_id, bore_uid, log_uid, mnemonic, publication_status):
    """Publish only reviewed mappings with matching historian/output units."""
    require_dev(engine)
    if publication_status not in ('active', 'inactive'):
        raise ValueError('Explicit Channel publication status is required')
    args = {'well': well_id, 'bore': bore_uid, 'log': log_uid, 'mnemonic': mnemonic}
    with engine.begin() as conn:
        row = conn.execute(text('''SELECT c.source FROM witsml_dev_curves c
            JOIN witsml21_dev_channel_references r ON r.well_id=c.well_id AND r.wellbore_uid=c.wellbore_uid
              AND r.log_uid=c.log_uid AND r.mnemonic=c.mnemonic
            JOIN witsml21_dev_log_resources l ON l.well_id=c.well_id AND l.bore_uid=c.wellbore_uid
              AND l.log_uid=c.log_uid AND l.deleted_at IS NULL
            JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.bore_uid AND b.deleted_at IS NULL
            JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id AND w.deleted_at IS NULL
            WHERE c.well_id=:well AND c.wellbore_uid=:bore AND c.log_uid=:log AND c.mnemonic=:mnemonic
              AND c.enabled AND c.verified AND r.verified AND length(trim(c.evidence))>0
              AND length(trim(r.evidence))>0 AND c.historian_unit=c.output_unit
            FOR SHARE OF c,r,b,w FOR UPDATE OF l'''), args).first()
        if row is None:
            raise ValueError('Published Log, enabled verified mapping and verified references required')
        params = dict(args, set_uuid=str(uuid4()), channel_uuid=str(uuid4()), status=publication_status)
        conn.execute(text('''INSERT INTO witsml21_dev_channel_sets(well_id,bore_uid,log_uid,object_uuid)
            VALUES (:well,:bore,:log,CAST(:set_uuid AS uuid)) ON CONFLICT(well_id,bore_uid,log_uid) DO NOTHING'''), params)
        parent = conn.execute(text('''SELECT object_uuid,deleted_at FROM witsml21_dev_channel_sets
            WHERE well_id=:well AND bore_uid=:bore AND log_uid=:log FOR UPDATE'''), params).first()
        if parent.deleted_at is not None:
            raise ValueError('Deleted ChannelSet cannot be silently republished')
        added = conn.execute(text('''INSERT INTO witsml21_dev_channels(well_id,bore_uid,log_uid,mnemonic,object_uuid,publication_status)
            VALUES (:well,:bore,:log,:mnemonic,CAST(:channel_uuid AS uuid),:status)
            ON CONFLICT(well_id,bore_uid,log_uid,mnemonic) WHERE deleted_at IS NULL DO NOTHING'''), params).rowcount
        if added:
            conn.execute(text('''UPDATE witsml21_dev_log_resources SET changed_at=clock_timestamp(),revision=revision+1
                WHERE well_id=:well AND bore_uid=:bore AND log_uid=:log AND deleted_at IS NULL'''), params)
        child = conn.execute(text('''SELECT object_uuid,publication_status FROM witsml21_dev_channels
            WHERE well_id=:well AND bore_uid=:bore AND log_uid=:log AND mnemonic=:mnemonic AND deleted_at IS NULL'''), params).first()
        if child.publication_status != publication_status:
            raise ValueError('Existing Channel has a different publication status; review before republishing')
        return str(parent.object_uuid), str(child.object_uuid)


def authorized_channels(conn, username, *, log_uuid=None, set_uuid=None, channel_uuid=None, lock=False):
    """Resolve only currently authorized, reviewed channel configurations."""
    query = '''SELECT ch.*,c.source,c.historian_unit,c.output_unit,
        r.global_mnemonic,r.property_uuid,r.property_type,r.property_title,
        r.company_uuid,r.company_type,r.company_title,
        s.object_uuid AS set_uuid,s.created_at AS set_created,s.changed_at AS set_changed,
        l.object_uuid AS log_uuid,l.name AS log_name,b.object_uuid AS bore_uuid,b.name AS bore_name,w.status
        FROM witsml21_dev_channels ch
        JOIN witsml21_dev_channel_sets s ON s.well_id=ch.well_id AND s.bore_uid=ch.bore_uid AND s.log_uid=ch.log_uid
        JOIN witsml_dev_curves c ON c.well_id=ch.well_id AND c.wellbore_uid=ch.bore_uid AND c.log_uid=ch.log_uid AND c.mnemonic=ch.mnemonic
        JOIN witsml21_dev_channel_references r ON r.well_id=c.well_id AND r.wellbore_uid=c.wellbore_uid AND r.log_uid=c.log_uid AND r.mnemonic=c.mnemonic
        JOIN witsml21_dev_log_resources l ON l.well_id=ch.well_id AND l.bore_uid=ch.bore_uid AND l.log_uid=ch.log_uid
        JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.bore_uid
        JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id
        JOIN witsml_dev_grants g ON g.rig_id=w.rig_id
        JOIN witsml_dev_clients client ON client.username=g.username AND client.active=true
        WHERE g.username=:user AND ch.deleted_at IS NULL AND s.deleted_at IS NULL
          AND ch.publication_status IN ('active','inactive')
          AND l.deleted_at IS NULL AND b.deleted_at IS NULL AND w.deleted_at IS NULL
          AND c.enabled AND c.verified AND r.verified AND length(trim(c.evidence))>0
          AND length(trim(r.evidence))>0 AND c.historian_unit=c.output_unit
          AND (CAST(:log AS uuid) IS NULL OR l.object_uuid=CAST(:log AS uuid))
          AND (CAST(:set AS uuid) IS NULL OR s.object_uuid=CAST(:set AS uuid))
          AND (CAST(:channel AS uuid) IS NULL OR ch.object_uuid=CAST(:channel AS uuid))
        ORDER BY ch.object_uuid LIMIT 101'''
    if lock:
        query += ' FOR SHARE OF ch,s,c,r,l,b,w,g,client'
    rows = conn.execute(text(query),
        {'user': username, 'log':log_uuid, 'set':set_uuid, 'channel':channel_uuid}).mappings().all()
    if len(rows) > 100:
        raise OverflowError('Channel result exceeds experimental limit')
    return rows


def read_channel_history(conn, username, channel_uuid, start, stop, limit=100):
    """Read under caller-held transaction; locks are retained until it ends."""
    if not 1 <= limit <= 100:
        raise ValueError('Experimental range limit is 100 timestamp groups')
    rows = authorized_channels(conn, username, channel_uuid=channel_uuid, lock=True)
    if not rows:
        raise LookupError('Channel not found')
    channel = rows[0]
    assignments = conn.execute(text('''SELECT device_name,well_id,wellbore_uid,starts_at,ends_at
                FROM witsml_well_assignments WHERE well_id=:well AND wellbore_uid=:bore
                ORDER BY starts_at FOR SHARE'''), {'well':channel['well_id'],'bore':channel['bore_uid']}).mappings().all()
    published = PublishedLog('well', channel['bore_uid'], channel['log_uid'],
        (ChannelMapping(channel['source'], channel['mnemonic'], channel['output_unit'], True),))
    class BoundEngine:
        def connect(self):
            return nullcontext(conn)
    result = []
    more = False
    previous_end = None
    seen = False
    for item in assignments:
        lower, upper = item['starts_at'], item['ends_at']
        if upper is None and channel['status'] != 'active':
            raise ValueError('Open assignment belongs to a non-active Well')
        if seen and previous_end is not None and lower < previous_end:
            raise ValueError('Overlapping assignments')
        if seen and previous_end is None:
            raise ValueError('Open assignment cannot precede another interval')
        previous_end = upper
        seen = True
        lo = max(start, lower)
        hi = min(stop, upper) if upper is not None else stop
        if hi < lo or (upper is not None and lo >= upper):
            continue
        page = read_assigned_page(BoundEngine(), SimpleNamespace(**item), channel['well_id'],
            channel['bore_uid'], published, lo, hi, limit=max(1, limit-len(result)))
        if len(result) == limit and page['rows']:
            more = True
            break
        result.extend(page['rows'])
        if page['next_after'] is not None:
            more = True
            break
    return channel, result, more


def iter_channel_range_pages(conn, username, requests, cancelled, page_size=RANGE_PAGE_SIZE):
    """Yield bounded ETP DataItem pages from one caller-held read-only snapshot.

    All Channel grants, mappings and assignment intervals are validated before
    the first page. The caller must use REPEATABLE READ to keep this view stable
    without blocking a simultaneous well changeover.
    """
    if not 1 <= page_size <= 1000:
        raise ValueError('Invalid historian page size')
    prepared = []
    for channel_uuid, channel_id, start, stop in requests:
        rows = authorized_channels(conn, username, channel_uuid=channel_uuid)
        if not rows:
            raise LookupError('Channel not found')
        channel = rows[0]
        assignments = conn.execute(text('''SELECT device_name,well_id,wellbore_uid,starts_at,ends_at
            FROM witsml_well_assignments WHERE well_id=:well AND wellbore_uid=:bore
            ORDER BY starts_at'''), {'well':channel['well_id'],'bore':channel['bore_uid']}).mappings().all()
        previous_end = None
        for index, assignment in enumerate(assignments):
            if assignment['ends_at'] is None and channel['status'] != 'active':
                raise ValueError('Open assignment belongs to a non-active Well')
            if index and (previous_end is None or assignment['starts_at'] < previous_end):
                raise ValueError('Overlapping assignments')
            previous_end = assignment['ends_at']
        published = PublishedLog('well', channel['bore_uid'], channel['log_uid'],
            (ChannelMapping(channel['source'], channel['mnemonic'], channel['output_unit'], True),))
        prepared.append((channel, channel_id, start, stop, assignments, published))

    class BoundEngine:
        def connect(self):
            return nullcontext(conn)

    batch = []
    for channel, channel_id, start, stop, assignments, published in prepared:
        for assignment in assignments:
            if cancelled.is_set():
                return
            lower = max(start, assignment['starts_at'])
            upper = min(stop, assignment['ends_at']) if assignment['ends_at'] is not None else stop
            if upper < lower or (assignment['ends_at'] is not None and lower >= assignment['ends_at']):
                continue
            cursor = None
            while not cancelled.is_set():
                page = read_assigned_page(BoundEngine(), SimpleNamespace(**assignment),
                    channel['well_id'], channel['bore_uid'], published, lower, upper,
                    limit=page_size, after=cursor)
                for timestamp, values in page['rows']:
                    batch.append({'channelId': channel_id,
                        'indexes': [{'item': (timestamp - EPOCH) // timedelta(microseconds=1)}],
                        'value': {'item': values[channel['mnemonic']]}, 'valueAttributes': []})
                    if len(batch) == page_size:
                        yield batch
                        batch = []
                cursor = page['next_after']
                if cursor is None:
                    break
    if batch:
        yield batch


def channel_index_bounds(conn, username, channel_uuid):
    """Return actual stored timestamp bounds under the same assignment locks."""
    rows = authorized_channels(conn, username, channel_uuid=channel_uuid, lock=True)
    if not rows:
        raise LookupError('Channel not found')
    channel = rows[0]
    assignments = conn.execute(text('''SELECT device_name,starts_at,ends_at
        FROM witsml_well_assignments WHERE well_id=:well AND wellbore_uid=:bore
        ORDER BY starts_at FOR SHARE'''), {'well':channel['well_id'],'bore':channel['bore_uid']}).mappings().all()
    first = last = previous_end = None
    seen = False
    for assignment in assignments:
        if assignment['ends_at'] is None and channel['status'] != 'active':
            raise ValueError('Open assignment belongs to a non-active Well')
        if seen and (previous_end is None or assignment['starts_at'] < previous_end):
            raise ValueError('Overlapping assignments')
        seen, previous_end = True, assignment['ends_at']
        bounds = conn.execute(text('''SELECT min(time),max(time) FROM telemetry.modbus
            WHERE tags->>'device_name'=:device AND time>=:start
              AND fields ? :source AND fields->>:source IS NOT NULL
              AND (CAST(:stop AS timestamptz) IS NULL OR time<CAST(:stop AS timestamptz))'''),
            {'device':assignment['device_name'],'source':channel['source'],
             'start':assignment['starts_at'],'stop':assignment['ends_at']}).first()
        if bounds[0] is not None:
            first = bounds[0] if first is None else min(first,bounds[0])
            last = bounds[1] if last is None else max(last,bounds[1])
    return channel, first, last


def channel_node(row):
    """Build one Channel from explicit, already converted verified metadata."""
    return objects.channel(row['object_uuid'], row['mnemonic'], 'Drillbit Twin', row['created_at'],
        row['publication_status'], row['mnemonic'], row['global_mnemonic'],
        'double', row['output_unit'],
        {'uuid':row['property_uuid'], 'qualified_type':row['property_type'], 'title':row['property_title']},
        {'uuid':row['company_uuid'], 'qualified_type':row['company_type'], 'title':row['company_title']},
        {'kind':'date time', 'unit':'s', 'direction':'increasing', 'mnemonic':'TIME'},
        bore_uid=row['bore_uuid'], bore_title=row['bore_name'])


def channel_set_node(rows):
    if not rows:
        raise ValueError('ChannelSet has no authorized verified channels')
    first = rows[0]
    return objects.channel_set(first['set_uuid'], first['log_name'] + ' channels', 'Drillbit Twin',
        first['set_created'], 'active' if any(row['publication_status'] == 'active' for row in rows) else 'inactive',
        first['bore_uuid'], first['bore_name'], channels=tuple(channel_node(row) for row in rows))
