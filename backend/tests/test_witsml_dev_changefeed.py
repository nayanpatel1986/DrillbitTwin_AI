import json
import os
import threading
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy import create_engine, text
from services.witsml_dev_changefeed import DEV_DB, fetch_changes, install_dev_changefeed


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL') == DEV_DB, 'Dedicated dev DB required')
class ChangefeedTests(unittest.TestCase):
    def test_late_correction_equal_timestamps_paging_and_reconnect(self):
        engine = create_engine(DEV_DB)
        install_dev_changefeed(engine)
        device = 'cdc-' + uuid.uuid4().hex
        stamp = datetime(2001, 1, 1, tzinfo=timezone.utc)
        tags = json.dumps({'device_name': device})
        insert = text('INSERT INTO telemetry.modbus(time,tags,fields) '
                      'VALUES (:t,CAST(:tags AS jsonb),CAST(:fields AS jsonb))')
        with engine.connect() as conn:
            baseline = conn.execute(text('SELECT COALESCE(max(id),0) FROM telemetry.witsml_dev_changes')).scalar_one()
            conn.rollback()
        def write(t, value):
            with engine.begin() as conn:
                conn.execute(insert, {'t': t, 'tags': tags, 'fields': json.dumps({'WOH': value})})
        write(stamp + timedelta(seconds=10), 10)
        write(stamp, 1)
        write(stamp, 2)
        with engine.begin() as conn:
            conn.execute(text("UPDATE telemetry.modbus SET fields=CAST(:f AS jsonb) "
                              "WHERE tags->>'device_name'=:d AND fields->>'WOH'='1'"),
                         {'d': device, 'f': json.dumps({'WOH': 3})})
        first = fetch_changes(engine, baseline, 2)
        self.assertEqual([e['operation'] for e in first], ['INSERT', 'INSERT'])
        engine.dispose()
        engine = create_engine(DEV_DB)
        second = fetch_changes(engine, first[-1]['id'], 2)
        self.assertEqual([e['operation'] for e in second], ['INSERT', 'UPDATE'])
        self.assertEqual(second[-1]['before_row']['fields']['WOH'], 1)
        self.assertEqual(second[-1]['after_row']['fields']['WOH'], 3)
        self.assertEqual(first[1]['after_row']['time'], second[0]['after_row']['time'])
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name'=:d"), {'d': device})
        engine.dispose()

    def test_commit_order_is_serialized_and_rollback_not_visible(self):
        engine = create_engine(DEV_DB)
        install_dev_changefeed(engine)
        device = 'cdc-order-' + uuid.uuid4().hex
        with engine.connect() as conn:
            baseline = conn.execute(text('SELECT COALESCE(max(id),0) FROM telemetry.witsml_dev_changes')).scalar_one()
            conn.rollback()
        insert = text("INSERT INTO telemetry.modbus(time,tags,fields) VALUES "
                      "(now(),jsonb_build_object('device_name',:d),jsonb_build_object('v',:v))")
        entered = threading.Event(); done = threading.Event(); errors = []
        def second():
            try:
                with engine.begin() as conn:
                    entered.set()
                    conn.execute(insert, {'d': device, 'v': 2})
            except Exception as exc:
                errors.append(exc)
            finally:
                done.set()
        with engine.connect() as first:
            tx = first.begin()
            first.execute(insert, {'d': device, 'v': 1})
            thread = threading.Thread(target=second); thread.start()
            self.assertTrue(entered.wait(5))
            self.assertFalse(done.wait(0.2))
            tx.commit()
            self.assertTrue(done.wait(5)); thread.join()
        self.assertFalse(errors)
        changes = fetch_changes(engine, baseline, 10)
        self.assertEqual([c['after_row']['fields']['v'] for c in changes], [1, 2])
        with engine.connect() as conn:
            tx = conn.begin(); conn.execute(insert, {'d': device, 'v': 3}); tx.rollback()
        self.assertEqual(fetch_changes(engine, changes[-1]['id'], 10), [])
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name'=:d"), {'d': device})
        engine.dispose()
