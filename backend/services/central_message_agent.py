import asyncio
import logging
import os
from typing import Optional, Tuple

import aiohttp
import socketio

from database import SessionLocal
from services.messages import (
    IncomingMessagePayload,
    _broadcast_new_message,
    _load_json_pref,
    _store_incoming_message,
)
from services.central_trust import ssl_context

logger = logging.getLogger(__name__)


def _load_edge_credentials() -> Tuple[str, str, str]:
    db = SessionLocal()
    try:
        sync_config = _load_json_pref(db, "sync_config", {})
        etp_config = _load_json_pref(db, "etp_config", {})
    finally:
        db.close()

    central_url = (
        str(sync_config.get("centralUrl") or os.getenv("CENTRAL_URL") or "").strip().rstrip("/")
    )
    device_id = (
        str(
            sync_config.get("deviceId")
            or etp_config.get("deviceId")
            or os.getenv("DEVICE_ID")
            or ""
        ).strip()
    )
    token = (
        str(
            sync_config.get("deviceToken")
            or etp_config.get("token")
            or os.getenv("CENTRAL_MESSAGE_TOKEN")
            or ""
        ).strip()
    )
    if central_url.endswith("/api"):
        central_url = central_url[:-4]
    return central_url, device_id, token


def _store_socket_message(payload: IncomingMessagePayload):
    db = SessionLocal()
    try:
        return _store_incoming_message(db, payload)
    finally:
        db.close()


class CentralMessageAgent:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._disconnect_event = asyncio.Event()
        self._sio: Optional[socketio.AsyncClient] = None

    def start(self):
        if self._task and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._disconnect_event = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop_event.set()
        if self._sio is not None:
            try:
                await self._sio.disconnect()
            except Exception:
                logger.exception("Failed to disconnect central message socket cleanly")
        if self._task:
            try:
                await self._task
            except Exception:
                logger.exception("Central message agent stopped with an error")

    async def _handle_row(self, row):
        if not isinstance(row, dict):
            return

        payload = IncomingMessagePayload(
            message_type=row.get("messageType"),
            priority="normal",
            subject=row.get("messageType") or "Central Message",
            body=row.get("messageText") or "",
            sender=row.get("senderDisplay") or row.get("senderUsername") or "central_server",
            created_at=row.get("sentAt"),
        )

        if not (payload.body or "").strip():
            return

        message = await asyncio.to_thread(_store_socket_message, payload)
        await _broadcast_new_message(message)

        message_id = row.get("messageId")
        if self._sio is not None and self._sio.connected and message_id:
            try:
                await self._sio.call(
                    "edge_message_delivered",
                    {"messageId": message_id},
                    timeout=10,
                )
            except Exception:
                logger.warning("Failed to acknowledge central message delivery for %s", message_id)

    async def _run(self):
        while not self._stop_event.is_set():
            central_url, device_id, token = _load_edge_credentials()
            if not central_url or not device_id or not token:
                await asyncio.sleep(10)
                continue

            self._disconnect_event = asyncio.Event()
            http_session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=ssl_context())
            )
            sio = socketio.AsyncClient(
                reconnection=True,
                reconnection_attempts=0,
                reconnection_delay=5,
                logger=False,
                engineio_logger=False,
                http_session=http_session,
            )
            self._sio = sio

            @sio.event
            async def connect():
                logger.info("Connected to central message server as edge rig %s", device_id)

            @sio.event
            async def disconnect():
                logger.warning("Disconnected from central message server")
                self._disconnect_event.set()

            @sio.on("central_message")
            async def on_central_message(row):
                await self._handle_row(row)

            @sio.on("central_messages:batch")
            async def on_central_messages_batch(rows):
                if not isinstance(rows, list):
                    return
                for row in rows:
                    await self._handle_row(row)

            try:
                await sio.connect(
                    central_url,
                    auth={"edge": True, "deviceId": device_id, "token": token},
                    wait_timeout=10,
                )
                stop_wait = asyncio.create_task(self._stop_event.wait())
                disconnect_wait = asyncio.create_task(self._disconnect_event.wait())
                done, pending = await asyncio.wait(
                    {stop_wait, disconnect_wait},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
            except Exception as exc:
                logger.warning("Central message socket connection failed: %s", exc)
            finally:
                try:
                    if sio.connected:
                        await sio.disconnect()
                except Exception:
                    logger.exception("Failed during central message socket disconnect")
                if not http_session.closed:
                    await http_session.close()
                self._sio = None

            if not self._stop_event.is_set():
                await asyncio.sleep(5)


central_message_agent = CentralMessageAgent()
