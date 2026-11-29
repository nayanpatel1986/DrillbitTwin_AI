"""Rig Analytics storage: data-source mode, configuration revisions, well programmes and
manual records (equipment, mud checks, surveys, events).

Everything lives in one application table (analytics_records) with a `scope` column:
  scope = "real"  -> configuration and records for the real rig/wells
  scope = "demo"  -> demo-mode configuration and records (never read in real mode)
Nothing here touches telemetry tables, alarms, PLCs or Modbus.
Revisions are append-only: activating a revision supersedes the previous one and keeps it.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Column, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Session

from database import Base, engine
from db_models import SystemPreference

MODE_KEY = "analytics_data_mode"
KINDS = {"rig", "config", "programme", "equipment", "mud_check", "survey", "event", "offset", "calibration", "ppfg", "fit", "psd", "wellbore", "casing", "rig_equipment", "benchmark"}
ENTRY_KINDS = {"equipment", "mud_check", "survey", "event", "calibration", "ppfg", "fit", "psd", "wellbore", "casing", "rig_equipment", "benchmark"}


class AnalyticsRecord(Base):
    __tablename__ = "analytics_records"
    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String, index=True, nullable=False)
    scope = Column(String, index=True, nullable=False, default="real")
    well_ref = Column(String, index=True, nullable=True)
    revision = Column(Integer, nullable=True)
    status = Column(String, index=True, nullable=False, default="entry")  # draft|active|superseded|entry|void
    effective_from = Column(Float, nullable=True, index=True)  # epoch seconds
    effective_to = Column(Float, nullable=True)
    event_time = Column(Float, nullable=True, index=True)      # for entries
    md = Column(Float, nullable=True)
    source = Column(String, nullable=True)                     # manual|gto_import|demo|system
    payload = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    created_by = Column(String, nullable=True)
    approved_by = Column(String, nullable=True)
    approved_at = Column(DateTime, nullable=True)


def ensure_table() -> None:
    AnalyticsRecord.__table__.create(bind=engine, checkfirst=True)


def to_dict(rec: AnalyticsRecord) -> Dict[str, Any]:
    try:
        payload = json.loads(rec.payload or "{}")
    except json.JSONDecodeError:
        payload = {}
    return {"id": rec.id, "kind": rec.kind, "scope": rec.scope, "well_ref": rec.well_ref, "revision": rec.revision,
            "status": rec.status, "effective_from": rec.effective_from, "effective_to": rec.effective_to,
            "event_time": rec.event_time, "md": rec.md, "source": rec.source, "payload": payload,
            "created_at": rec.created_at.isoformat() if rec.created_at else None, "created_by": rec.created_by,
            "approved_by": rec.approved_by, "approved_at": rec.approved_at.isoformat() if rec.approved_at else None}


# ------------------------------------------------------------------ data-source mode

def get_mode(db: Session) -> Dict[str, Any]:
    """Persisted mode. When nothing has been saved yet the module starts in DEMO mode
    (requested for review); it never switches to live on its own."""
    pref = db.query(SystemPreference).filter(SystemPreference.key == MODE_KEY).first()
    value = None
    if pref and pref.value:
        try:
            value = json.loads(pref.value)
        except json.JSONDecodeError:
            value = None
    if not isinstance(value, dict) or value.get("mode") not in ("demo", "real"):
        now = time.time()
        value = {"mode": "demo", "since": now, "demo_epoch": now - 3 * 86400, "by": "default", "persisted": False}
        _save_mode(db, value)
    value.setdefault("demo_epoch", (value.get("since") or time.time()) - 3 * 86400)
    return value


def _save_mode(db: Session, value: Dict[str, Any]) -> None:
    stored = dict(value, persisted=True)
    pref = db.query(SystemPreference).filter(SystemPreference.key == MODE_KEY).first()
    if pref:
        pref.value = json.dumps(stored)
    else:
        db.add(SystemPreference(key=MODE_KEY, value=json.dumps(stored)))
    db.commit()


def set_mode(db: Session, mode: str, user: str) -> Dict[str, Any]:
    current = get_mode(db)
    if mode == current["mode"]:
        return current
    now = time.time()
    value = {"mode": mode, "since": now, "by": user, "previous": current["mode"],
             # the demo timeline is kept across switches so simulated history never changes underneath a review
             "demo_epoch": current.get("demo_epoch") or now - 3 * 86400}
    _save_mode(db, value)
    return value


def scope_for(mode: Dict[str, Any]) -> str:
    return "demo" if mode.get("mode") == "demo" else "real"


# ------------------------------------------------------------------ revisions (config / programme)

def _next_revision(db: Session, kind: str, scope: str, well_ref: Optional[str]) -> int:
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.kind == kind, AnalyticsRecord.scope == scope)
    q = q.filter(AnalyticsRecord.well_ref == well_ref) if well_ref else q.filter(AnalyticsRecord.well_ref.is_(None))
    revs = [r.revision or 0 for r in q.all()]
    return (max(revs) if revs else 0) + 1


def create_revision(db: Session, kind: str, scope: str, payload: Dict[str, Any], user: str, well_ref: Optional[str] = None,
                    source: str = "manual", status: str = "draft") -> AnalyticsRecord:
    rec = AnalyticsRecord(kind=kind, scope=scope, well_ref=well_ref, revision=_next_revision(db, kind, scope, well_ref),
                          status=status, source=source, payload=json.dumps(payload), created_by=user)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def activate_revision(db: Session, rec: AnalyticsRecord, user: str, effective_from: Optional[float] = None) -> AnalyticsRecord:
    if rec.status not in ("draft", "superseded"):
        if rec.status == "active":
            return rec
        raise ValueError(f"Cannot activate a {rec.status} record")
    eff = effective_from or time.time()
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.kind == rec.kind, AnalyticsRecord.scope == rec.scope,
                                         AnalyticsRecord.status == "active")
    q = q.filter(AnalyticsRecord.well_ref == rec.well_ref) if rec.well_ref else q.filter(AnalyticsRecord.well_ref.is_(None))
    for old in q.all():
        old.status = "superseded"
        old.effective_to = eff
    if rec.status == "superseded":  # re-activating an older revision creates a new revision (history stays intact)
        rec = AnalyticsRecord(kind=rec.kind, scope=rec.scope, well_ref=rec.well_ref,
                              revision=_next_revision(db, rec.kind, rec.scope, rec.well_ref), source=rec.source,
                              payload=rec.payload, created_by=user)
        db.add(rec)
    rec.status = "active"
    rec.effective_from = eff
    rec.effective_to = None
    rec.approved_by = user
    rec.approved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(rec)
    return rec


def revision_at(db: Session, kind: str, scope: str, at: float, well_ref: Optional[str] = None) -> Optional[AnalyticsRecord]:
    """The revision that was in force at time `at` (reproducible historical analytics)."""
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.kind == kind, AnalyticsRecord.scope == scope,
                                         AnalyticsRecord.status.in_(["active", "superseded"]),
                                         AnalyticsRecord.effective_from.isnot(None), AnalyticsRecord.effective_from <= at)
    q = q.filter(AnalyticsRecord.well_ref == well_ref) if well_ref else q.filter(AnalyticsRecord.well_ref.is_(None))
    for rec in q.order_by(AnalyticsRecord.effective_from.desc()).all():
        if rec.effective_to is None or rec.effective_to > at:
            return rec
    return None


def list_revisions(db: Session, kind: str, scope: str, well_ref: Optional[str] = None) -> List[Dict[str, Any]]:
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.kind == kind, AnalyticsRecord.scope == scope)
    q = q.filter(AnalyticsRecord.well_ref == well_ref) if well_ref else q.filter(AnalyticsRecord.well_ref.is_(None))
    return [to_dict(r) for r in q.order_by(AnalyticsRecord.revision.desc()).all()]


# ------------------------------------------------------------------ entries

def add_entry(db: Session, kind: str, scope: str, well_ref: str, payload: Dict[str, Any], user: str,
              event_time: Optional[float], md: Optional[float], source: str = "manual") -> AnalyticsRecord:
    if kind not in ENTRY_KINDS and kind != "offset":
        raise ValueError("Unknown record type")
    rec = AnalyticsRecord(kind=kind, scope=scope, well_ref=well_ref, status="entry", event_time=event_time, md=md,
                          source=source, payload=json.dumps(payload), created_by=user)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def void_entry(db: Session, rec: AnalyticsRecord, user: str, reason: str) -> AnalyticsRecord:
    payload = json.loads(rec.payload or "{}")
    payload["_voided"] = {"by": user, "reason": reason, "at": time.time()}
    rec.payload = json.dumps(payload)
    rec.status = "void"
    db.commit()
    return rec


def list_entries(db: Session, scope: str, well_ref: Optional[str], kinds: Optional[List[str]] = None,
                 start: Optional[float] = None, stop: Optional[float] = None, include_void: bool = False) -> List[Dict[str, Any]]:
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.scope == scope, AnalyticsRecord.kind.in_(kinds or list(ENTRY_KINDS)))
    if well_ref:
        q = q.filter(AnalyticsRecord.well_ref == well_ref)
    if not include_void:
        q = q.filter(AnalyticsRecord.status != "void")
    if start is not None:
        q = q.filter(AnalyticsRecord.event_time >= start)
    if stop is not None:
        q = q.filter(AnalyticsRecord.event_time <= stop)
    return [to_dict(r) for r in q.order_by(AnalyticsRecord.event_time.desc()).limit(2000).all()]


def get_record(db: Session, rec_id: int) -> Optional[AnalyticsRecord]:
    return db.query(AnalyticsRecord).filter(AnalyticsRecord.id == rec_id).first()


def list_revisions_any(db: Session, kind: str, scope: str) -> List[Dict[str, Any]]:
    q = db.query(AnalyticsRecord).filter(AnalyticsRecord.kind == kind, AnalyticsRecord.scope == scope)
    return [to_dict(r) for r in q.order_by(AnalyticsRecord.revision.desc()).all()]
