"""Outbound ETP v1.2 binary Avro publisher for Edge Sync."""

import asyncio
import base64
import math
import threading
import time
import uuid
from datetime import datetime, timezone

import websockets

from services import etp12_codec as codec
from services.central_trust import ssl_context


DEFAULT_ETP_CONFIG = {
    "enabled": False, "url": "wss://localhost:6000/etp", "deviceId": "E-1400-7", "token": "",
    "streamSeconds": 5, "mode": "store", "authScheme": "basic", "backfillHours": 24,
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _config(value):
    result = {**DEFAULT_ETP_CONFIG, **(value or {})}
    result["enabled"] = bool(result.get("enabled"))
    result["url"] = str(result.get("url") or "").strip()
    result["deviceId"] = str(result.get("deviceId") or DEFAULT_ETP_CONFIG["deviceId"]).strip()
    result["token"] = str(result.get("token") or "")
    result["mode"] = result.get("mode") if result.get("mode") in {"store", "producer"} else "store"
    result["authScheme"] = result.get("authScheme") if result.get("authScheme") in {"basic", "bearer"} else "basic"
    try:
        result["streamSeconds"] = max(1, int(result.get("streamSeconds") or 5))
        result["backfillHours"] = max(0, min(720, int(result.get("backfillHours", 24))))
    except (TypeError, ValueError):
        result["streamSeconds"], result["backfillHours"] = 5, 24
    return result


class EtpAgent:
    def __init__(self):
        self.lock = threading.RLock()
        self.running = False
        self.thread = self.loop = self.ws = None
        self.msg_id = 0
        self.config = dict(DEFAULT_ETP_CONFIG)
        self.latest_snapshot = {}
        self.channel_ids = {}
        self.announced = set()
        self.streaming = False
        self.state = {
            "connected": False, "sessionEstablished": False, "sessionId": None, "channels": 0,
            "objectsPut": 0, "framesSent": 0, "dataPointsSent": 0, "lastSentAt": None,
            "lastDataTime": None, "lastError": None, "subprotocol": codec.SUBPROTOCOL, "backfilling": False,
        }

    def start(self):
        with self.lock:
            if self.running:
                return
            self.running = True
            self.thread = threading.Thread(target=self._run_loop, daemon=True, name="etp-agent")
            self.thread.start()

    def stop(self):
        with self.lock:
            self.running = False
            loop = self.loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._disconnect(), loop)
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)

    def update_config(self, value):
        with self.lock:
            incoming = dict(value or {})
            if "token" not in incoming and self.config.get("token"):
                incoming["token"] = self.config["token"]
            self.config = _config(incoming)
            loop = self.loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._disconnect(), loop)

    def update_snapshot(self, snapshot):
        if isinstance(snapshot, dict):
            with self.lock:
                self.latest_snapshot = dict(snapshot)

    def get_status(self):
        with self.lock:
            return {
                **self.state, "enabled": self.config["enabled"], "url": self.config["url"],
                "deviceId": self.config["deviceId"], "tokenSet": bool(self.config.get("token")),
                "streamSeconds": self.config["streamSeconds"], "mode": self.config["mode"],
                "authScheme": self.config["authScheme"], "backfillHours": self.config["backfillHours"],
            }

    def _state(self, **patch):
        with self.lock:
            self.state.update(patch)

    def _id(self):
        self.msg_id += 2
        return self.msg_id

    async def _send(self, protocol, name, body, correlation_id=0):
        if self.ws:
            await self.ws.send(codec.encode(protocol, name, body, self._id(), correlation_id))

    async def _request_session(self):
        protocols = []
        if self.config["mode"] == "producer":
            protocols.append((1, "consumer"))
        else:
            protocols.extend(((4, "store"), (22, "store")))
        requested = [{"protocol": number, "protocolVersion": {"major": 1, "minor": 2, "revision": 0, "patch": 0},
                      "role": role, "protocolCapabilities": {}} for number, role in protocols]
        object_types = ["witsml21.Well", "witsml21.Wellbore", "witsml21.Rig", "witsml21.RigUtilization", "witsml21.Channel"]
        await self._send(0, "RequestSession", {
            "applicationName": "Drillbit Twin Edge", "applicationVersion": "1.0",
            "clientInstanceId": uuid.uuid5(uuid.NAMESPACE_DNS, f"drillbit:{self.config['deviceId']}").bytes,
            "requestedProtocols": requested,
            "supportedDataObjects": [{"qualifiedType": item, "dataObjectCapabilities": {}} for item in object_types],
            "supportedCompression": [], "supportedFormats": ["xml"],
            "currentDateTime": int(time.time() * 1_000_000), "earliestRetainedChangeTime": 0,
            "serverAuthorizationRequired": False, "endpointCapabilities": {},
        })

    def _metadata(self, key, channel_id):
        channel_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, f"{self.config['deviceId']}:{key}")
        empty = {"item": None}
        return {
            "uri": f"eml:///witsml21.Channel({channel_uuid})", "id": channel_id,
            "indexes": [{"indexKind": "DateTime", "interval": {"startIndex": empty, "endIndex": empty, "uom": "us", "depthDatum": ""},
                         "direction": "Increasing", "name": "TIME", "uom": "us", "depthDatum": "", "indexPropertyKindUri": "", "filterable": True}],
            "channelName": key[:64], "dataKind": "typeDouble", "uom": "Euc", "depthDatum": "",
            "channelClassUri": "", "status": "Active", "source": f"Drillbit Twin {self.config['deviceId']}: {key}"[:256],
            "axisVectorLengths": [], "attributeMetadata": [], "customData": {},
        }

    async def _stream_once(self):
        if not self.ws or not self.streaming:
            return
        with self.lock:
            snapshot = dict(self.latest_snapshot)
        numeric = [(str(k), float(v)) for k, v in snapshot.items()
                   if not str(k).startswith("_") and not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v))]
        if not numeric:
            return
        metadata = []
        for key, _ in numeric:
            self.channel_ids.setdefault(key, len(self.channel_ids) + 1)
            if key not in self.announced:
                metadata.append(self._metadata(key, self.channel_ids[key]))
                self.announced.add(key)
        if metadata:
            await self._send(1, "ChannelMetadata", {"channels": metadata})
        now_us = int(time.time() * 1_000_000)
        items = [{"channelId": self.channel_ids[key], "indexes": [{"item": now_us}],
                  "value": {"item": value}, "valueAttributes": []} for key, value in numeric]
        await self._send(1, "ChannelData", {"data": items})
        stamp = _now()
        self._state(channels=len(self.channel_ids), framesSent=self.state["framesSent"] + 1,
                    dataPointsSent=self.state["dataPointsSent"] + len(items), lastSentAt=stamp, lastDataTime=stamp)

    async def _reader(self):
        async for raw in self.ws:
            if isinstance(raw, str):
                self._state(lastError="ETP server sent text; binary Avro is required")
                continue
            msg = codec.decode(bytes(raw))
            if msg["protocol"] == 0 and msg["name"] == "OpenSession":
                body = msg["body"]
                session_id = str(uuid.UUID(bytes=bytes(body["sessionId"])))
                accepted = {int(item["protocol"]) for item in body.get("supportedProtocols", [])}
                required = {1} if self.config["mode"] == "producer" else {4, 22}
                error = None if required.issubset(accepted) else f"Central server did not accept ETP protocols {sorted(required)}"
                if self.config["mode"] == "store" and error is None:
                    error = "Store session established; durable telemetry backfill is provided by HTTPS Sync"
                self._state(sessionEstablished=True, sessionId=session_id, lastError=error)
            elif msg["protocol"] == 1 and msg["name"] == "StartStreaming":
                self.streaming = True
                self.announced.clear()
            elif msg["protocol"] == 1 and msg["name"] == "StopStreaming":
                self.streaming = False
            elif msg["protocol"] == 0 and msg["name"] == "Ping":
                await self._send(0, "Pong", {"currentDateTime": int(time.time() * 1_000_000)}, int(msg["header"]["messageId"]))
            elif msg["protocol"] == 0 and msg["name"] == "CloseSession":
                break

    async def _streamer(self):
        while self.running and self.ws:
            await asyncio.sleep(self.config["streamSeconds"])
            await self._stream_once()

    async def _disconnect(self):
        ws, self.ws = self.ws, None
        self.streaming = False
        if ws:
            try:
                await ws.close()
            except Exception:
                pass
        self._state(connected=False, sessionEstablished=False, sessionId=None)

    async def _connect(self):
        if not self.config["enabled"]:
            self._state(connected=False, sessionEstablished=False, lastError=None)
            await asyncio.sleep(1)
            return
        if not self.config["url"]:
            self._state(lastError="ETP URL not configured")
            await asyncio.sleep(2)
            return
        lowered = self.config["url"].lower()
        if not lowered.startswith("wss://") and not lowered.startswith(("ws://localhost", "ws://127.0.0.1")):
            self._state(lastError="ETP URL refused: WSS is required outside localhost")
            await asyncio.sleep(2)
            return
        headers = {"etp-encoding": "binary", "X-Device-Id": self.config["deviceId"]}
        token = self.config.get("token")
        if token:
            if self.config["authScheme"] == "basic":
                value = base64.b64encode(f"{self.config['deviceId']}:{token}".encode()).decode()
                headers["Authorization"] = f"Basic {value}"
            else:
                headers["Authorization"] = f"Bearer {token}"
        try:
            ws_options = {"ssl": ssl_context()} if self.config["url"].lower().startswith("wss://") else {}
            self.ws = await websockets.connect(self.config["url"], subprotocols=[codec.SUBPROTOCOL],
                                               additional_headers=headers, open_timeout=10, compression=None,
                                               **ws_options)
            self._state(connected=True, subprotocol=self.ws.subprotocol or codec.SUBPROTOCOL, lastError=None)
            await self._request_session()
            tasks = {asyncio.create_task(self._reader()), asyncio.create_task(self._streamer())}
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                task.result()
        except Exception as exc:
            self._state(lastError=str(exc))
        finally:
            await self._disconnect()

    async def _main(self):
        while self.running:
            await self._connect()
            if self.running:
                await asyncio.sleep(8)

    def _run_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        finally:
            self.loop.close()


etp_agent = EtpAgent()
