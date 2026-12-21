"""Operational alert events (Drilling Overview). One row per event; history is kept permanently.

`open_key` = "<scope>:<rule>" while an event is open and NULL once cleared, under a UNIQUE index: the database itself
prevents a second open event for the same rule (polling, reconnects, restarts). Demo and real events never mix (scope).
Nothing here touches telemetry tables, PLCs or Modbus."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, Column, Float, Integer, String, Text

from database import Base, SessionLocal, engine

COLS = ("scope", "rule_id", "state", "severity", "title", "kind", "operation", "value", "unit", "ref", "instruction", "data_t", "raised_t",
        "abnormal_since", "notify", "peak", "ack_t", "ack_by", "ack_comment", "cleared_t", "clear_reason", "unresolved_since", "unresolved_reason",
        "escalated", "updated_t")


class AlertEvent(Base):
    __tablename__ = "analytics_alert_events"
    id = Column(Integer, primary_key=True, index=True)
    scope = Column(String, index=True, nullable=False)
    rule_id = Column(String, index=True, nullable=False)
    open_key = Column(String, unique=True, nullable=True)
    state = Column(String, index=True, nullable=False)          # active | acknowledged | cleared
    severity = Column(String, nullable=False)
    title = Column(String, nullable=False)
    kind = Column(String, nullable=True)
    operation = Column(String, nullable=True)
    value = Column(Float, nullable=True)
    unit = Column(String, nullable=True)
    ref = Column(Text, nullable=True)
    instruction = Column(Text, nullable=True)
    data_t = Column(Float, nullable=True)
    raised_t = Column(Float, index=True, nullable=False)
    abnormal_since = Column(Float, nullable=True)
    notify = Column(Boolean, nullable=True)
    peak = Column(Float, nullable=True)
    ack_t = Column(Float, nullable=True)
    ack_by = Column(String, nullable=True)
    ack_comment = Column(Text, nullable=True)
    cleared_t = Column(Float, nullable=True)
    clear_reason = Column(Text, nullable=True)
    unresolved_since = Column(Float, nullable=True)
    unresolved_reason = Column(Text, nullable=True)
    escalated = Column(String, nullable=True)
    grp = Column(String, nullable=True)
    sensor = Column(String, nullable=True)
    updated_t = Column(Float, nullable=True)
    evidence = Column(Text, nullable=True)


def ensure_table() -> None:
    AlertEvent.__table__.create(bind=engine, checkfirst=True)


def to_dict(r: AlertEvent) -> Dict[str, Any]:
    d = {c: getattr(r, c) for c in COLS}
    d.update(id=r.id, group=r.grp, sensor=r.sensor)
    try:
        d["evidence"] = json.loads(r.evidence or "{}")
    except json.JSONDecodeError:
        d["evidence"] = {}
    return d


class DbStore:
    """Same methods as alerts.MemoryStore, on the application database."""

    def open_events(self, scope: str) -> Dict[str, Dict[str, Any]]:
        with SessionLocal() as s:
            rows = s.query(AlertEvent).filter(AlertEvent.scope == scope, AlertEvent.state != "cleared").all()
            return {r.rule_id: to_dict(r) for r in rows}

    def last_cleared(self, scope: str, rule_id: str) -> Optional[float]:
        with SessionLocal() as s:
            r = (s.query(AlertEvent).filter(AlertEvent.scope == scope, AlertEvent.rule_id == rule_id, AlertEvent.state == "cleared")
                 .order_by(AlertEvent.cleared_t.desc()).first())
            return r.cleared_t if r else None

    def insert(self, evt: Dict[str, Any]) -> int:
        with SessionLocal() as s:
            row = AlertEvent(**{c: evt.get(c) for c in COLS}, grp=evt.get("group"), sensor=evt.get("sensor"),
                             open_key=f"{evt['scope']}:{evt['rule_id']}", evidence=json.dumps(evt.get("evidence") or {}, default=str))
            s.add(row)
            s.commit()           # a second open event for the same rule fails here (unique open_key)
            return row.id

    def update(self, eid: int, fields: Dict[str, Any]) -> None:
        with SessionLocal() as s:
            row = s.get(AlertEvent, eid)
            if row is None:
                return
            for k, v in fields.items():
                if k == "evidence":
                    row.evidence = json.dumps(v or {}, default=str)
                elif k == "group":
                    row.grp = v
                elif hasattr(row, k):
                    setattr(row, k, v)
            if fields.get("state") == "cleared":
                row.open_key = None
            s.commit()

    def get(self, eid: int) -> Optional[Dict[str, Any]]:
        with SessionLocal() as s:
            row = s.get(AlertEvent, eid)
            return to_dict(row) if row else None

    def history(self, scope: str, since: float, limit: int = 500, rule_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with SessionLocal() as s:
            q = s.query(AlertEvent).filter(AlertEvent.scope == scope, AlertEvent.raised_t >= since)
            if rule_id:
                q = q.filter(AlertEvent.rule_id == rule_id)
            return [to_dict(r) for r in q.order_by(AlertEvent.raised_t.desc()).limit(limit).all()]

    def acknowledge(self, eid: int, user: str, comment: Optional[str], now: float) -> Optional[Dict[str, Any]]:
        with SessionLocal() as s:
            row = s.get(AlertEvent, eid)
            if row is None or row.state == "cleared":
                return to_dict(row) if row else None
            ev = json.loads(row.evidence or "{}")
            ev["steps"] = list(ev.get("steps") or []) + [{"t": now, "what": f"acknowledged by {user}" + (f": {comment}" if comment else "")}]
            row.state, row.ack_t, row.ack_by, row.ack_comment, row.evidence, row.updated_t = "acknowledged", now, user, (comment or None), json.dumps(ev, default=str), now
            s.commit()
            return to_dict(row)
