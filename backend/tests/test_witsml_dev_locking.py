"""Explicit opt-in lock behavior test against the disposable dev database."""
import os
import unittest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL') == DEV_DB, 'Dedicated dev DB required')
class LockingTests(unittest.TestCase):
    def test_timeout_rollback_and_retry_does_not_persist_change(self):
        engine = create_engine(DEV_DB)
        with engine.connect() as reader, engine.connect() as writer:
            rtx = reader.begin()
            row = reader.execute(text("SELECT a.id,a.ends_at FROM witsml_well_assignments a JOIN wells w ON w.id=a.well_id "
                                      "WHERE w.api_number='witsml-synthetic-1' ORDER BY a.id LIMIT 1 FOR SHARE OF a,w")).first()
            self.assertIsNotNone(row)
            wtx = writer.begin()
            writer.execute(text("SET LOCAL lock_timeout='250ms'"))
            with self.assertRaises(OperationalError):
                writer.execute(text("UPDATE witsml_well_assignments SET ends_at=ends_at + interval '1 second' WHERE id=:id"), {'id': row.id})
            wtx.rollback()
            rtx.rollback()
            retry = writer.begin()
            writer.execute(text("SET LOCAL lock_timeout='250ms'"))
            updated = writer.execute(text("UPDATE witsml_well_assignments SET ends_at=ends_at + interval '1 second' WHERE id=:id RETURNING ends_at"), {'id': row.id}).scalar_one()
            self.assertNotEqual(updated, row.ends_at)
            retry.rollback()
            self.assertEqual(writer.execute(text('SELECT ends_at FROM witsml_well_assignments WHERE id=:id'), {'id': row.id}).scalar_one(), row.ends_at)
        engine.dispose()

    def test_share_lock_blocks_changeover_but_not_unrelated_insert(self):
        engine = create_engine(DEV_DB)
        with engine.connect() as reader, engine.connect() as writer, engine.connect() as acquisition:
            rtx = reader.begin(); wtx = writer.begin(); atx = acquisition.begin()
            try:
                row = reader.execute(text("SELECT a.id FROM witsml_well_assignments a JOIN wells w ON w.id=a.well_id "
                                          "WHERE w.api_number='witsml-synthetic-1' FOR SHARE OF a,w")).first()
                self.assertIsNotNone(row)
                writer.execute(text("SET LOCAL lock_timeout='250ms'"))
                with self.assertRaises(OperationalError):
                    writer.execute(text('UPDATE witsml_well_assignments SET ends_at=ends_at WHERE id=:id'), {'id': row.id})
                acquisition.execute(text("SET LOCAL lock_timeout='250ms'"))
                acquisition.execute(text("INSERT INTO telemetry.modbus(time,tags,fields) "
                                         "VALUES (now(), '{\"device_name\":\"lock-test\"}', '{}')"))
            finally:
                atx.rollback(); wtx.rollback(); rtx.rollback()
        engine.dispose()
