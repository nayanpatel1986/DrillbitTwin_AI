"""Explicit historian ownership intervals; no assignment is inferred."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, or_, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from datetime import datetime, timezone
import os

from auth.router import require_admin
from database import get_db
from db_models import User, Well, WitsmlWellAssignment
from services.witsml_publishing import utc_timestamp

router = APIRouter(prefix='/witsml-server/assignments', tags=['witsml-server'])


class AssignmentRequest(BaseModel):
    device_name: str
    well_id: int
    wellbore_uid: str
    starts_at: str
    ends_at: str | None = None


def validate_interval(device, wellbore, starts_at, ends_at):
    for value in (device, wellbore):
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError('Explicit device and wellbore identifiers are required')
    start = utc_timestamp(starts_at)
    end = utc_timestamp(ends_at) if ends_at is not None else None
    if end is not None and end <= start:
        raise ValueError('End must be later than start')
    return start, end


def create_assignment(db, payload):
    start, end = validate_interval(payload.device_name, payload.wellbore_uid, payload.starts_at, payload.ends_at)
    if db.bind.dialect.name != 'postgresql':
        raise ValueError('Assignments require PostgreSQL transaction locking')
    # Well then device is the shared lock order with well completion.
    well = db.query(Well).filter(Well.id == payload.well_id).with_for_update().first()
    if not well:
        raise ValueError('Well does not exist')
    if end is None and well.status != 'active':
        raise ValueError('An open assignment requires an active well')
    if end is None and start > datetime.now(timezone.utc):
        raise ValueError('An open assignment cannot start in the future')
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:device, 0))'), {'device': payload.device_name})
    query = db.query(WitsmlWellAssignment).filter(
        or_(WitsmlWellAssignment.device_name == payload.device_name,
            and_(WitsmlWellAssignment.well_id == payload.well_id,
                 WitsmlWellAssignment.wellbore_uid == payload.wellbore_uid)),
        or_(WitsmlWellAssignment.ends_at.is_(None), WitsmlWellAssignment.ends_at > start),
    )
    if end is not None:
        query = query.filter(WitsmlWellAssignment.starts_at < end)
    conflict = query.first()
    if conflict:
        raise ValueError('Assignment overlaps an existing interval for this device or wellbore')
    row = WitsmlWellAssignment(device_name=payload.device_name, well_id=payload.well_id,
                               wellbore_uid=payload.wellbore_uid, starts_at=start, ends_at=end)
    db.add(row)
    db.flush()
    return row


def close_well_assignments(db, well_id, ended_at):
    """Caller must hold the well row lock; closes open intervals atomically."""
    end = utc_timestamp(ended_at)
    rows = db.query(WitsmlWellAssignment).filter(
        WitsmlWellAssignment.well_id == well_id,
        WitsmlWellAssignment.ends_at.is_(None),
    ).order_by(WitsmlWellAssignment.device_name).all()
    for device in sorted({row.device_name for row in rows}):
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:device, 0))'), {'device': device})
    for row in rows:
        db.refresh(row)
        if row.ends_at is None:
            if end <= utc_timestamp(row.starts_at):
                raise ValueError('Well completion must be later than assignment start')
            row.ends_at = end


def as_dict(row):
    return {'id': row.id, 'device_name': row.device_name, 'well_id': row.well_id,
            'wellbore_uid': row.wellbore_uid, 'starts_at': row.starts_at.isoformat(),
            'ends_at': row.ends_at.isoformat() if row.ends_at else None, 'interval': '[start,end)'}


class CloseAssignmentRequest(BaseModel):
    ends_at: str


class ChangeoverRequest(BaseModel):
    next_well_id: int
    next_wellbore_uid: str
    boundary: str


def changeover(db, assignment_id, payload):
    initial = db.query(WitsmlWellAssignment).filter(WitsmlWellAssignment.id == assignment_id).first()
    if not initial:
        raise ValueError('Assignment not found')
    old_well_id, device = initial.well_id, initial.device_name
    boundary, _ = validate_interval(device, payload.next_wellbore_uid, payload.boundary, None)
    if boundary > datetime.now(timezone.utc):
        raise ValueError('Open assignment changeover cannot be in the future')
    wells = db.query(Well).filter(Well.id.in_(sorted({old_well_id, payload.next_well_id}))).order_by(Well.id).with_for_update().all()
    target = next((well for well in wells if well.id == payload.next_well_id), None)
    if not target or target.status != 'active':
        raise ValueError('Next well must exist and be active')
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:device, 0))'), {'device': device})
    current = db.query(WitsmlWellAssignment).filter(WitsmlWellAssignment.id == assignment_id).with_for_update().populate_existing().first()
    if not current or current.well_id != old_well_id or current.device_name != device or current.ends_at is not None:
        raise ValueError('Current assignment is no longer open')
    if boundary <= utc_timestamp(current.starts_at):
        raise ValueError('Changeover must be after the current assignment start')
    bore = db.execute(text('SELECT 1 FROM witsml_dev_wellbores WHERE well_id=:well AND uid=:bore'),
                      {'well': payload.next_well_id, 'bore': payload.next_wellbore_uid}).first()
    if not bore:
        raise ValueError('Next wellbore must be configured for publication')
    conflict = db.query(WitsmlWellAssignment).filter(
        WitsmlWellAssignment.id != assignment_id,
        or_(WitsmlWellAssignment.device_name == device,
            and_(WitsmlWellAssignment.well_id == payload.next_well_id,
                 WitsmlWellAssignment.wellbore_uid == payload.next_wellbore_uid)),
        or_(WitsmlWellAssignment.ends_at.is_(None), WitsmlWellAssignment.ends_at > boundary),
    ).first()
    if conflict:
        raise ValueError('Next assignment overlaps an existing interval for this device or wellbore')
    current.ends_at = boundary
    following = WitsmlWellAssignment(device_name=device, well_id=payload.next_well_id,
                                      wellbore_uid=payload.next_wellbore_uid, starts_at=boundary, ends_at=None)
    db.add(following)
    db.flush()
    return current, following


@router.post('/{assignment_id}/changeover')
def atomic_changeover(assignment_id: int, payload: ChangeoverRequest,
                      db: Session = Depends(get_db), _: User = Depends(require_admin)):
    timeout = os.getenv('WITSML_DEV_TEST_LOCK_TIMEOUT_MS')
    if timeout:
        if (os.getenv('DRILLBIT_ISOLATED_TEST') != '1' or
                db.get_bind().url.render_as_string(hide_password=False) != 'postgresql://witsmltest@127.0.0.1:25432/postgres' or
                not timeout.isdigit() or not 1 <= int(timeout) <= 2000):
            raise HTTPException(status_code=503, detail='Invalid isolated lock timeout')
        db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {'timeout': timeout + 'ms'})
    try:
        current, following = changeover(db, assignment_id, payload)
        result = {'closed': as_dict(current), 'opened': as_dict(following)}
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OperationalError as exc:
        db.rollback()
        if getattr(exc.orig, 'pgcode', None) == '55P03' or getattr(exc.orig, 'sqlstate', None) == '55P03':
            raise HTTPException(status_code=503, detail='Assignment is busy; retry the changeover', headers={'Retry-After': '1'}) from exc
        raise


@router.post('/{assignment_id}/close')
def close_assignment(assignment_id: int, payload: CloseAssignmentRequest,
                     db: Session = Depends(get_db), _: User = Depends(require_admin)):
    timeout = os.getenv('WITSML_DEV_TEST_LOCK_TIMEOUT_MS')
    if timeout:
        if (os.getenv('DRILLBIT_ISOLATED_TEST') != '1' or
                db.get_bind().url.render_as_string(hide_password=False) != 'postgresql://witsmltest@127.0.0.1:25432/postgres' or
                not timeout.isdigit() or not 1 <= int(timeout) <= 2000):
            raise HTTPException(status_code=503, detail='Invalid isolated lock timeout')
        db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {'timeout': timeout + 'ms'})
    try:
        row = db.query(WitsmlWellAssignment).filter(WitsmlWellAssignment.id == assignment_id).first()
        if not row:
            raise HTTPException(status_code=404, detail='Assignment not found')
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:device, 0))'), {'device': row.device_name})
        db.refresh(row)
        end = utc_timestamp(payload.ends_at)
        if row.ends_at is not None or end <= utc_timestamp(row.starts_at):
            raise ValueError('Only an open assignment can be closed after its start')
        row.ends_at = end
        db.commit()
        return as_dict(row)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OperationalError as exc:
        db.rollback()
        if getattr(exc.orig, 'pgcode', None) == '55P03' or getattr(exc.orig, 'sqlstate', None) == '55P03':
            raise HTTPException(status_code=503, detail='Assignment is busy; retry the changeover', headers={'Retry-After': '1'}) from exc
        raise


@router.get('')
def list_assignments(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return [as_dict(row) for row in db.query(WitsmlWellAssignment).order_by(
        WitsmlWellAssignment.device_name, WitsmlWellAssignment.starts_at).all()]


@router.post('', status_code=201)
def add_assignment(payload: AssignmentRequest, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    try:
        row = create_assignment(db, payload)
        result = as_dict(row)
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
