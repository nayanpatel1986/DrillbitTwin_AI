"""Check wellbore overlap is rejected without changing the test database."""
import os
from database import SessionLocal
from services.witsml_assignments import AssignmentRequest, create_assignment
from services.witsml_dev_access import DEV_DB

if os.getenv('DATABASE_URL') != DEV_DB:
    raise SystemExit('Development database required')
with SessionLocal() as db:
    try:
        create_assignment(db, AssignmentRequest(device_name='different-synthetic-device', well_id=5,
            wellbore_uid='synthetic-bore', starts_at='2026-01-01T00:00:00Z', ends_at='2026-01-01T00:00:01Z'))
    except ValueError as exc:
        assert 'overlaps' in str(exc)
        print('Overlapping assignment from a different device rejected')
    else:
        raise AssertionError('Overlapping wellbore assignment accepted')
    finally:
        db.rollback()
