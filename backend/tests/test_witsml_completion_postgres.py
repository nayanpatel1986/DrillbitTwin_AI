import os
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from services.wells import complete_well


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL'), 'Explicit test database URL required')
class CompletionTests(unittest.TestCase):
    def test_completion_closes_only_target_open_assignments(self):
        engine = create_engine(os.environ['WITSML_TEST_DATABASE_URL'])
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                conn.execute(text('CREATE TEMP TABLE wells (LIKE public.wells INCLUDING DEFAULTS) ON COMMIT DROP'))
                conn.execute(text('CREATE TEMP TABLE witsml_well_assignments ('
                                  'id integer primary key, device_name varchar not null, well_id integer not null, '
                                  'wellbore_uid varchar not null, starts_at timestamptz not null, '
                                  'ends_at timestamptz) ON COMMIT DROP'))
                conn.execute(text("INSERT INTO pg_temp.wells (id,name,api_number,status) VALUES "
                                  "(1,'test-1','test-1','active'),(2,'test-2','test-2','active')"))
                start = datetime.now(timezone.utc) - timedelta(minutes=1)
                conn.execute(text("INSERT INTO pg_temp.witsml_well_assignments VALUES "
                                  "(1,'dev1',1,'bore',:start,NULL), (2,'dev2',2,'bore',:start,NULL)"),
                             {'start': start})
                session = Session(bind=conn, join_transaction_mode='create_savepoint')
                try:
                    result = complete_well(1, db=session, _=None)
                    self.assertEqual(result['status'], 'completed')
                    rows = conn.execute(text('SELECT id,ends_at FROM pg_temp.witsml_well_assignments ORDER BY id')).all()
                    self.assertIsNotNone(rows[0].ends_at)
                    self.assertIsNone(rows[1].ends_at)
                finally:
                    session.close()
            finally:
                tx.rollback()
        engine.dispose()
