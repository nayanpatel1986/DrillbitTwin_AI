import os
import json
import socket
import threading
from urllib.error import HTTPError
from urllib.request import urlopen, Request
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

from fastapi import FastAPI, HTTPException
import uvicorn
from auth.router import get_current_user
from services.specialized import router


class Client:
    def __init__(self, app, cleanup):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(5)
            sock.close()

        cleanup(stop)

    def get(self, path):
        return self.request(path)

    def post(self, path, json=None):
        return self.request(path, json, "POST")

    def request(self, path, body=None, method="GET"):
        req = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type":"application/json"}, method=method)
        try:
            reply = urlopen(req, timeout=5)
        except HTTPError as error:
            reply = error
        with reply:
            text = reply.read().decode()
            return SimpleNamespace(status_code=reply.code, text=text, json=lambda: json.loads(text))


class SpecializedWorkflow(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, {"SPECIALIZED_DB_PATH": str(Path(temp.name) / "jobs.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        self.role = "admin"
        app = FastAPI()
        app.include_router(router)

        def authenticated():
            if self.role is None:
                raise HTTPException(401)
            return SimpleNamespace(role=self.role)

        app.dependency_overrides[get_current_user] = authenticated
        self.client = Client(app, self.addCleanup)

    def make(self, kind="cementing", **kwargs):
        return self.client.post("/specialized/jobs", json=dict(
            {"kind":kind,"rig":"TEST RIG","well":"W1","wellbore":"B1","provider":"Test","device":"Unit",
             "name":"Test job"}, **kwargs))

    def import_csv(self, job, data):
        return self.client.post(f"/specialized/imports/{job}", json={"csv_text":data})

    def test_roles(self):
        self.role = None
        self.assertEqual(self.client.get("/specialized/jobs?kind=cementing").status_code, 401)
        self.role = "viewer"
        self.assertEqual(self.client.get("/specialized/jobs?kind=cementing").status_code, 200)
        self.assertEqual(self.make().status_code, 403)
        self.role = "operator"
        self.assertEqual(self.make().status_code, 200)

    def test_cementing_persistence_export_and_rollback(self):
        job = self.make().json()["id"]
        path = f"/specialized/jobs/{job}"
        csv = "time,quality,pressure_psi\n2025-01-01T00:00:00Z,good,0\n2025-01-01T00:00:01Z,bad,200\n"
        self.assertEqual(self.import_csv(job,csv).status_code,409)
        self.assertEqual(self.client.post(path + "/start").status_code,200)
        self.assertEqual(self.import_csv(job,csv).json(),{"added":2})
        self.assertEqual(self.import_csv(job,csv).json(),{"added":0})
        conflict = "time,quality,pressure_psi\n2025-01-01T00:00:02Z,good,50\n2025-01-01T00:00:00Z,good,20\n"
        self.assertEqual(self.import_csv(job,conflict).status_code,409)
        self.assertEqual(self.client.post(f"/specialized/annotations/{job}",json={"time":"2025-01-01T00:00:00Z","stage":"Pre-flush"}).status_code,200)
        self.assertEqual(self.client.post(path + "/complete").status_code,200)
        detail=self.client.get(path).json()
        self.assertEqual(detail["count"],2)
        self.assertEqual(detail["summary"]["pressure_psi"]["average"],0)
        self.assertIsNone(detail["samples"][1]["pressure_psi"])
        self.assertEqual(detail["notes"][0]["stage"],"Pre-flush")
        self.assertIn("bad,200.0",self.client.get(f"/specialized/exports/{job}.csv").text)

    def test_separate_wireline_passes_and_strict_timestamps(self):
        a=self.make("wireline",pass_number=1).json()["id"]
        b=self.make("wireline",pass_number=2).json()["id"]
        for job in (a,b):
            self.assertEqual(self.client.post(f"/specialized/jobs/{job}/start").status_code,200)
        self.assertEqual(self.import_csv(a,"time,quality,depth_m\n2025-01-01T00:00:00,good,4\n").status_code,422)
        self.assertEqual(self.import_csv(a,"time,quality,depth_m\n2025-01-01T00:00:00Z,good,4\n").status_code,200)
        self.assertEqual(self.client.get(f"/specialized/jobs/{b}").json()["samples"],[])
