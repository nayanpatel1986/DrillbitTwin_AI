"""Controlled endpoint/broadcast checks. No PLC, database, sync or historian writes."""
import unittest
from copy import deepcopy
from unittest.mock import patch
from types import SimpleNamespace
import asyncio
import json
from urllib.parse import urlencode
import main
import services.analytics as broadcast
import services.export as exports
import pandas as pd

class TestClient:
    """Minimal ASGI GET harness; intentionally does not run app startup/seed hooks."""
    def __init__(self, app): self.app = app
    def close(self): pass
    def get(self, path, params=None):
        async def request():
            messages = []
            sent = False
            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {'type':'http.request', 'body':b'', 'more_body':False}
                await asyncio.Event().wait()
            async def send(message): messages.append(message)
            await self.app({'type':'http', 'asgi':{'version':'3.0'}, 'http_version':'1.1',
                'method':'GET', 'scheme':'http', 'path':path, 'raw_path':path.encode(),
                'query_string':urlencode(params or {}).encode(), 'root_path':'', 'headers':[],
                'server':('testserver',80), 'client':('testclient',1234)}, receive, send)
            status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
            body = b''.join(m.get('body',b'') for m in messages if m['type'] == 'http.response.body')
            return SimpleNamespace(status_code=status, text=body.decode(), json=lambda:json.loads(body))
        return asyncio.run(request())

RAW = {'ROP': 100.0, 'BH': 20.0, 'RPM': 100.0, 'WOH': 10.0,
       'TORQUE': 5.0, 'TONG_TRQ': .495, 'time': '2026-09-06T10:00:00+00:00'}

class FakeInflux:
    requests = []
    def query_sensors_latest(self, *args): return deepcopy(RAW)
    def query_range(self, *args, **kw): return [deepcopy(RAW)]
    def query_custom_range(self, start, stop, *args, **kw):
        self.requests.append((start, stop))
        return [deepcopy(RAW)]

class APIParityTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.old_overrides = dict(main.app.dependency_overrides)
        main.app.dependency_overrides[main.get_current_user] = lambda: SimpleNamespace(role='admin')
        main.app.dependency_overrides[main.get_db] = lambda: None

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(self.old_overrides)

    def path(self, suffix):
        return next(path for path in main.app.openapi()['paths'] if path.endswith(suffix))

    def test_latest_history_edr_report_range_and_registry(self):
        with patch('services.timescale.TimescaleWrapper', FakeInflux), patch.object(main, 'get_daq10_dashboard_mappings', return_value=({'WOH':'HookLoad'}, {})):
            latest = self.client.get(self.path('/rig/latest'))
            self.assertEqual(latest.status_code, 200, latest.text)
            self.assertEqual(latest.json()['ROP'], 30.48)
            self.assertEqual(latest.json()['BlockPosition'], 20)
            for suffix, params in [('/rig/history', {'range':'-2h', 'metrics':'ROP,BH'}),
                                   ('/rig/history-range', {'start':'2026-09-06T10:00:00Z', 'stop':'2026-09-06T12:00:00Z'})]:
                result = self.client.get(self.path(suffix), params=params)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()[0]['ROP'], 30.48)
            self.assertEqual(FakeInflux.requests[-1], ('2026-09-06T10:00:00Z','2026-09-06T12:00:00Z'))
            registry = self.client.get(self.path('/rig/field-registry')).json()
            self.assertEqual(registry['fields']['ROP']['api_unit'], 'm/hr')

    def test_export_dataframe_uses_same_units(self):
        result = exports.normalize_export_frame(pd.DataFrame([RAW])).to_dict(orient='records')[0]
        self.assertEqual(result['ROP'], 30.48)
        self.assertEqual(result['BlockPosition'], 20)
        self.assertEqual(result['TongTorque'], 990)
        self.assertEqual(result['Torque'], 5)

    def test_actual_websocket_loop_uses_same_boundary(self):
        frames = []
        class Manager:
            def broadcast_from_thread(self, frame): frames.append(deepcopy(frame))
        with patch.object(broadcast, 'TimescaleWrapper', FakeInflux):
            engine = broadcast.AnalyticsEngine()
        engine.running = True
        engine.ws_manager = Manager()
        with patch.object(broadcast, 'SessionLocal', return_value=SimpleNamespace(close=lambda: None)), \
             patch.object(broadcast, 'get_daq10_dashboard_mappings', return_value=({'WOH':'HookLoad'}, {})), \
             patch.object(broadcast.sync_agent, 'enqueue_telemetry'), \
             patch.object(broadcast.etp_agent, 'update_snapshot'), \
             patch.object(broadcast.time, 'sleep', side_effect=lambda _: setattr(engine, 'running', False)):
            engine._run_loop()
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]['ROP'], 30.48)
        self.assertEqual(frames[0]['BlockPosition'], 20)
        self.assertEqual(frames[0]['TongTorque'], 990)
        self.assertEqual(frames[0]['Torque'], 5)

if __name__ == '__main__':
    unittest.main()
