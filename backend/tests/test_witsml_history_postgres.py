"""Explicit opt-in PostgreSQL integration test; synthetic rows are rolled back."""
import os
import unittest
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine, text

from services.witsml_history import read_assigned_page, read_raw_page
from services.witsml_publishing import ChannelMapping, PublishedLog


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL'), 'Explicit test database URL required')
class HistorianPostgresTests(unittest.TestCase):
    def test_late_arrival_requires_replay_not_timestamp_only_cursor(self):
        engine = create_engine(os.environ['WITSML_TEST_DATABASE_URL'])
        device = 'witsml-late-' + uuid.uuid4().hex
        start = datetime(2001, 1, 1, tzinfo=timezone.utc)
        log = PublishedLog('test-well', 'test-bore', 'test-log', (
            ChannelMapping('WOH', 'HKLD', 'ton', True),
        ))
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                import json
                insert = text('INSERT INTO telemetry.modbus (time, tags, fields) '
                              'VALUES (:time, CAST(:tags AS jsonb), CAST(:fields AS jsonb))')
                def add(seconds, value):
                    conn.execute(insert, {'time': start + timedelta(seconds=seconds),
                                          'tags': json.dumps({'device_name': device}),
                                          'fields': json.dumps({'WOH': value})})
                class BoundEngine:
                    def connect(self):
                        return nullcontext(conn)
                add(10, 10)
                first = read_raw_page(BoundEngine(), device, log, start, start + timedelta(seconds=20))
                cursor = first['rows'][-1][0]
                add(5, 5)  # A later insert can carry an older acquisition timestamp.
                incremental = read_raw_page(BoundEngine(), device, log, start, start + timedelta(seconds=20), after=cursor)
                replay = read_raw_page(BoundEngine(), device, log, start, start + timedelta(seconds=20))
                self.assertEqual(incremental['rows'], [])
                self.assertEqual([row[1]['HKLD'] for row in replay['rows']], [5.0, 10.0])
            finally:
                transaction.rollback()
        engine.dispose()

    def test_raw_pages_and_device_scope(self):
        engine = create_engine(os.environ['WITSML_TEST_DATABASE_URL'])
        device = 'witsml-test-' + uuid.uuid4().hex
        other = device + '-other'
        start = datetime(2001, 1, 1, tzinfo=timezone.utc)
        log = PublishedLog('test-well', 'test-bore', 'test-log', (
            ChannelMapping('WOH', 'HKLD', 'ton', True),
            ChannelMapping('RPM', 'RPM', 'rpm', True),
        ))
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                insert = text('INSERT INTO telemetry.modbus (time, tags, fields) '
                              'VALUES (:time, CAST(:tags AS jsonb), CAST(:fields AS jsonb))')
                import json
                def add(dev, seconds, fields):
                    conn.execute(insert, {'time': start + timedelta(seconds=seconds),
                                          'tags': json.dumps({'device_name': dev}),
                                          'fields': json.dumps(fields)})
                add(device, 0, {'WOH': 0})
                add(device, 0, {'RPM': 10})
                add(other, 0, {'WOH': 999})
                add(device, 2, {'WOH': 2})
                add(device, 4, {'WOH': 4})
                class BoundEngine:
                    def connect(self):
                        return nullcontext(conn)
                bound = BoundEngine()
                end = start + timedelta(seconds=5)
                first = read_raw_page(bound, device, log, start, end, limit=2)
                self.assertEqual([row[0] for row in first['rows']],
                                 [start, start + timedelta(seconds=2)])
                self.assertEqual(first['rows'][0][1], {'HKLD': 0.0, 'RPM': 10.0})
                self.assertEqual(first['rows'][1][1], {'HKLD': 2.0, 'RPM': None})
                second = read_raw_page(bound, device, log, start, end, limit=2, after=first['next_after'])
                self.assertEqual([row[0] for row in second['rows']], [start + timedelta(seconds=4)])
                self.assertIsNone(second['next_after'])
                boundary = start + timedelta(seconds=2)
                a = SimpleNamespace(device_name=device, well_id=1, wellbore_uid='a', starts_at=start, ends_at=boundary)
                b = SimpleNamespace(device_name=device, well_id=2, wellbore_uid='b', starts_at=boundary, ends_at=end)
                rows_a = read_assigned_page(bound, a, 1, 'a', log, start, boundary)['rows']
                rows_b = read_assigned_page(bound, b, 2, 'b', log, boundary, end)['rows']
                self.assertEqual([r[0] for r in rows_a], [start])
                self.assertEqual([r[0] for r in rows_b], [boundary, start + timedelta(seconds=4)])
                ongoing = SimpleNamespace(device_name=device, well_id=2, wellbore_uid='b', starts_at=boundary, ends_at=None)
                live_rows = read_assigned_page(bound, ongoing, 2, 'b', log, boundary, end)['rows']
                self.assertEqual([r[0] for r in live_rows], [boundary, start + timedelta(seconds=4)])
                self.assertEqual(live_rows[0][1], {'HKLD': 2.0, 'RPM': None})
                with self.assertRaises(ValueError):
                    read_assigned_page(bound, a, 2, 'b', log, start, boundary)
                with self.assertRaises(ValueError):
                    read_assigned_page(bound, a, 1, 'a', log, start, end)
                add(device, 4, {'WOH': 5})
                with self.assertRaises(ValueError):
                    read_raw_page(bound, device, log, start, end, limit=5)
            finally:
                transaction.rollback()
        engine.dispose()


if __name__ == '__main__':
    unittest.main()
