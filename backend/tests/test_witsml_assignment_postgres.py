import os
import unittest
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from db_models import Well, WitsmlWellAssignment
from services.witsml_assignments import AssignmentRequest, create_assignment


@unittest.skipUnless(os.getenv('WITSML_TEST_DATABASE_URL'), 'Explicit test database URL required')
class AssignmentPostgresTests(unittest.TestCase):
    def test_two_wells_and_boundaries(self):
        engine = create_engine(os.environ['WITSML_TEST_DATABASE_URL'])
        device = 'witsml-test-' + uuid.uuid4().hex
        with engine.connect() as conn:
            tx = conn.begin()
            session = Session(bind=conn)
            try:
                WitsmlWellAssignment.__table__.create(conn, checkfirst=True)
                first = Well(name=device + '-1', api_number=device + '-1', status='planned')
                second = Well(name=device + '-2', api_number=device + '-2', status='planned')
                session.add_all([first, second]); session.flush()
                def payload(well_id, start, end):
                    return AssignmentRequest(device_name=device, well_id=well_id, wellbore_uid='bore',
                                             starts_at=start, ends_at=end)
                a = create_assignment(session, payload(first.id, '2001-01-01T00:00:00Z', '2001-01-01T01:00:00Z'))
                b = create_assignment(session, payload(second.id, '2001-01-01T01:00:00Z', '2001-01-01T02:00:00Z'))
                self.assertEqual(a.ends_at, b.starts_at)
                with self.assertRaises(ValueError):
                    create_assignment(session, payload(second.id, '2001-01-01T00:59:59Z', '2001-01-01T01:30:00Z'))
                with self.assertRaises(ValueError):
                    create_assignment(session, payload(second.id, '2001-01-01T01:00:00', '2001-01-01T02:00:00'))
                with self.assertRaises(ValueError):
                    create_assignment(session, AssignmentRequest(device_name=device, well_id=first.id,
                        wellbore_uid='bore', starts_at='2001-01-01T02:00:00Z'))
                second.status = 'active'; session.flush()
                live = create_assignment(session, AssignmentRequest(device_name=device, well_id=second.id,
                    wellbore_uid='bore', starts_at='2001-01-01T02:00:00Z'))
                self.assertIsNone(live.ends_at)
                with self.assertRaises(ValueError):
                    create_assignment(session, payload(first.id, '2001-01-01T03:00:00Z', '2001-01-01T04:00:00Z'))
            finally:
                session.close()
                tx.rollback()
        engine.dispose()


if __name__ == '__main__':
    unittest.main()
