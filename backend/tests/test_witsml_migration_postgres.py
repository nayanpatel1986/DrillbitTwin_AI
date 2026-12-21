import os
import unittest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from services.witsml_assignment_migration import allow_open_assignments, rollback_open_assignments


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL'), 'Explicit test database URL required')
class MigrationTests(unittest.TestCase):
    def test_open_and_rollback_on_temporary_table(self):
        engine = create_engine(os.environ['WITSML_TEST_DATABASE_URL'])
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                conn.execute(text('CREATE TEMP TABLE witsml_well_assignments '
                                  '(id integer primary key, ends_at timestamptz NOT NULL) ON COMMIT DROP'))
                conn.execute(text("INSERT INTO pg_temp.witsml_well_assignments VALUES (1, '2001-01-01T01:00:00Z')"))
                allow_open_assignments(conn, temporary=True)
                conn.execute(text('INSERT INTO pg_temp.witsml_well_assignments VALUES (2, NULL)'))
                with conn.begin_nested() as savepoint:
                    try:
                        rollback_open_assignments(conn, temporary=True)
                    except IntegrityError:
                        savepoint.rollback()
                    else:
                        self.fail('Rollback must reject an open assignment')
                conn.execute(text("UPDATE pg_temp.witsml_well_assignments SET ends_at='2001-01-01T02:00:00Z' WHERE id=2"))
                rollback_open_assignments(conn, temporary=True)
                self.assertEqual(conn.execute(text('SELECT count(*) FROM pg_temp.witsml_well_assignments')).scalar_one(), 2)
            finally:
                tx.rollback()
        engine.dispose()
