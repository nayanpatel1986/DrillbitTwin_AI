"""Bounded raw historian reads for future read-only WITSML interfaces.

No protocol endpoint or PLC access is provided here. Queries are scoped to an
explicit device and a closed time window; clients must use the returned cursor
exclusively for the next page. Concurrent late-arriving samples require overlap
and reconciliation by the eventual protocol implementation.
"""

import json
from typing import Mapping

from services.witsml_publishing import PublishedLog, prepare_sample, utc_timestamp

MAX_TIMESTAMPS = 1000


def validate_window(device, start, stop, limit, after=None):
    if not isinstance(device, str) or not device.strip() or device != device.strip():
        raise ValueError('An explicit device is required')
    start, stop = utc_timestamp(start), utc_timestamp(stop)
    if stop < start:
        raise ValueError('Stop must not precede start')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_TIMESTAMPS:
        raise ValueError('Invalid timestamp limit')
    cursor = utc_timestamp(after) if after is not None else None
    if cursor is not None and not start <= cursor <= stop:
        raise ValueError('Cursor must fall within the requested window')
    return start, stop, cursor


def merge_timestamp_rows(records, published_log):
    """Merge complementary rows at a timestamp; reject conflicting values."""
    if not isinstance(published_log, PublishedLog):
        raise ValueError('A validated published log is required')
    grouped = {}
    for record in records:
        timestamp = utc_timestamp(record['time'])
        fields = record['fields']
        if isinstance(fields, str):
            fields = json.loads(fields)
        if not isinstance(fields, Mapping):
            raise ValueError('Invalid historian fields')
        _, values = prepare_sample({**fields, 'time': timestamp}, published_log.channels)
        existing = grouped.setdefault(timestamp, {})
        for key, value in values.items():
            if value is None:
                existing.setdefault(key, None)
            elif existing.get(key) is not None and existing[key] != value:
                raise ValueError('Conflicting historian values at the same timestamp')
            else:
                existing[key] = value
    return [(timestamp, grouped[timestamp]) for timestamp in sorted(grouped)]


def read_raw_page(engine, device, published_log, start, stop, limit=500, after=None, *, end_exclusive=None):
    """Read complete timestamp groups, without aggregation or fabricated rows."""
    from sqlalchemy import text

    start, stop, cursor = validate_window(device, start, stop, limit, after)
    if not isinstance(published_log, PublishedLog):
        raise ValueError('A validated published log is required')
    boundary = utc_timestamp(end_exclusive) if end_exclusive is not None else None
    statement = text('''
        WITH selected_times AS (
            SELECT DISTINCT time FROM telemetry.modbus
            WHERE tags->>'device_name' = :device AND time >= :start AND time <= :stop
              AND (CAST(:cursor AS timestamptz) IS NULL OR time > CAST(:cursor AS timestamptz))
              AND (CAST(:boundary AS timestamptz) IS NULL OR time < CAST(:boundary AS timestamptz))
            ORDER BY time LIMIT :limit
        )
        SELECT t.time, t.fields FROM telemetry.modbus t
        JOIN selected_times s ON t.time = s.time
        WHERE t.tags->>'device_name' = :device ORDER BY t.time
    ''')
    with engine.connect() as connection:
        records = connection.execute(statement, {
            'device': device, 'start': start, 'stop': stop,
            'cursor': cursor, 'boundary': boundary, 'limit': limit + 1,
        }).mappings().all()
    rows = merge_timestamp_rows(records, published_log)
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {'rows': rows, 'next_after': rows[-1][0] if has_more else None}


def read_assigned_page(engine, assignment, well_id, wellbore_uid, published_log,
                       start, stop, limit=500, after=None):
    """Read within an assignment; callers must hold its lock during changeovers."""
    start, stop, cursor = validate_window(assignment.device_name, start, stop, limit, after)
    if assignment.well_id != well_id or assignment.wellbore_uid != wellbore_uid:
        raise ValueError('Assignment does not match the requested well and wellbore')
    assignment_start = utc_timestamp(assignment.starts_at)
    assignment_end = utc_timestamp(assignment.ends_at) if assignment.ends_at is not None else None
    if start < assignment_start or (assignment_end is not None and stop > assignment_end):
        raise ValueError('Requested window exceeds the assigned well interval')
    return read_raw_page(engine, assignment.device_name, published_log, start, stop,
                         limit, cursor, end_exclusive=assignment_end)
