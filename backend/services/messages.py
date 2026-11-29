import asyncio
import json
import os
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.router import get_current_user, require_operator_or_admin
from database import get_db
from db_models import RigMessage, SystemPreference, User
from services.websocket_server import ws_manager

router = APIRouter(prefix="/messages", tags=["messages"])
ingest_router = APIRouter(tags=["messages"])


class MessageCreate(BaseModel):
    message_type: str = Field(default="general", max_length=40)
    priority: str = Field(default="normal", max_length=20)
    subject: Optional[str] = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=2000)


class MessageReply(BaseModel):
    reply_text: str = Field(min_length=1, max_length=2000)


class IncomingMessagePayload(BaseModel):
    message_type: Optional[str] = None
    priority: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None
    message: Optional[str] = None
    title: Optional[str] = None
    sender: Optional[str] = None
    sender_username: Optional[str] = None
    sender_name: Optional[str] = None
    source: Optional[str] = None
    rig: Optional[str] = None
    reply_text: Optional[str] = None
    created_at: Optional[str] = None


def _serialize_message(message: RigMessage):
    return {
        "id": message.id,
        "messageType": message.message_type,
        "priority": message.priority,
        "subject": message.subject or "",
        "body": message.body,
        "status": message.status,
        "senderUsername": message.sender_username,
        "acknowledgedBy": message.acknowledged_by,
        "replyText": message.reply_text or "",
        "repliedBy": message.replied_by,
        "createdAt": message.created_at.isoformat() if message.created_at else None,
        "acknowledgedAt": message.acknowledged_at.isoformat() if message.acknowledged_at else None,
        "repliedAt": message.replied_at.isoformat() if message.replied_at else None,
        "updatedAt": message.updated_at.isoformat() if message.updated_at else None,
    }


def _normalize_message_type(value: str) -> str:
    normalized = (value or "general").strip().lower()
    allowed = {
        "general",
        "instruction",
        "warning",
        "safety",
        "maintenance",
        "network",
        "etp",
    }
    return normalized if normalized in allowed else "general"


def _normalize_priority(value: str) -> str:
    normalized = (value or "normal").strip().lower()
    allowed = {"low", "normal", "high", "critical"}
    return normalized if normalized in allowed else "normal"


def _load_json_pref(db: Session, key: str, default: Dict[str, Any]) -> Dict[str, Any]:
    pref = db.query(SystemPreference).filter(SystemPreference.key == key).first()
    if not pref or not pref.value:
        return dict(default)
    try:
        parsed = json.loads(pref.value)
        if isinstance(parsed, dict):
            merged = dict(default)
            merged.update(parsed)
            return merged
    except json.JSONDecodeError:
        pass
    return dict(default)


def _allowed_ingest_tokens(db: Session) -> set[str]:
    tokens = set()
    sync_config = _load_json_pref(db, "sync_config", {})
    etp_config = _load_json_pref(db, "etp_config", {})
    for token in (
        sync_config.get("deviceToken"),
        etp_config.get("token"),
        os.getenv("CENTRAL_MESSAGE_TOKEN"),
    ):
        if token and str(token).strip():
            tokens.add(str(token).strip())
    return tokens


def _extract_bearer(authorization: Optional[str]) -> str:
    raw = (authorization or "").strip()
    if raw.lower().startswith("bearer "):
        return raw[7:].strip()
    return raw


def _resolve_sender(payload: IncomingMessagePayload) -> str:
    sender = (
        payload.sender_username
        or payload.sender_name
        or payload.sender
        or payload.source
        or "central_server"
    )
    return str(sender).strip() or "central_server"


def _resolve_subject(payload: IncomingMessagePayload) -> str:
    subject = payload.subject or payload.title or ""
    return str(subject).strip()


def _resolve_body(payload: IncomingMessagePayload) -> str:
    body = payload.body or payload.message or ""
    return str(body).strip()


async def _broadcast_new_message(message: RigMessage):
    await ws_manager.broadcast_event(
        {
            "_type": "central_message",
            "event": "received",
            "message": _serialize_message(message),
        }
    )


def _store_incoming_message(db: Session, payload: IncomingMessagePayload) -> RigMessage:
    body = _resolve_body(payload)
    if not body:
        raise HTTPException(status_code=400, detail="Message body is required")

    message = RigMessage(
        message_type=_normalize_message_type(payload.message_type or "general"),
        priority=_normalize_priority(payload.priority or "normal"),
        subject=_resolve_subject(payload),
        body=body,
        status="sent",
        sender_username=_resolve_sender(payload),
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


@router.get("")
@router.get("/")
def list_messages(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    messages = (
        db.query(RigMessage)
        .order_by(RigMessage.created_at.desc(), RigMessage.id.desc())
        .limit(limit)
        .all()
    )
    return [_serialize_message(message) for message in messages]


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED)
def create_message(
    payload: MessageCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
):
    message = RigMessage(
        message_type=_normalize_message_type(payload.message_type),
        priority=_normalize_priority(payload.priority),
        subject=(payload.subject or "").strip(),
        body=payload.body.strip(),
        status="sent",
        sender_username=current_user.username,
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return _serialize_message(message)


@router.post("/{message_id}/ack")
def acknowledge_message(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
):
    message = db.query(RigMessage).filter(RigMessage.id == message_id).first()
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    message.status = "acknowledged"
    message.acknowledged_by = current_user.username
    message.acknowledged_at = datetime.utcnow()
    db.commit()
    db.refresh(message)
    return _serialize_message(message)


@router.post("/{message_id}/reply")
def reply_message(
    message_id: int,
    payload: MessageReply,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
):
    message = db.query(RigMessage).filter(RigMessage.id == message_id).first()
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    message.reply_text = payload.reply_text.strip()
    message.replied_by = current_user.username
    message.replied_at = datetime.utcnow()
    message.status = "replied"
    db.commit()
    db.refresh(message)
    return _serialize_message(message)


@ingest_router.post("/messages/incoming", status_code=status.HTTP_201_CREATED)
@ingest_router.post("/messages/receive", status_code=status.HTTP_201_CREATED)
@ingest_router.post("/central-messages", status_code=status.HTTP_201_CREATED)
@ingest_router.post("/central-messages/incoming", status_code=status.HTTP_201_CREATED)
async def receive_central_message(
    payload: IncomingMessagePayload,
    request: Request,
    db: Session = Depends(get_db),
    authorization: Optional[str] = Header(default=None),
    x_device_token: Optional[str] = Header(default=None, alias="X-Device-Token"),
):
    allowed_tokens = _allowed_ingest_tokens(db)
    provided_token = _extract_bearer(authorization) or (x_device_token or "").strip()

    if allowed_tokens:
        if not provided_token or provided_token not in allowed_tokens:
            raise HTTPException(status_code=401, detail="Invalid central message token")

    message = _store_incoming_message(db, payload)
    await _broadcast_new_message(message)
    return {
        "success": True,
        "receivedAt": datetime.utcnow().isoformat(),
        "path": str(request.url.path),
        "message": _serialize_message(message),
    }
