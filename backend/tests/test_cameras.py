"""Unit tests for services/cameras.py (no database, local fake camera on loopback)."""
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("JWT_SECRET", "test-secret")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import HTTPException  # noqa: E402
from services import cameras as cam  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200 + b"\xff\xd9"
HITS = {"n": 0, "auth": []}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS["n"] += 1
        HITS["auth"].append(self.headers.get("Authorization"))
        if self.path.startswith("/snap"):
            self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.end_headers(); self.wfile.write(JPEG)
        else:
            self.send_response(404); self.end_headers()

    def do_PUT(self):  # cameras must never receive writes
        raise AssertionError("PUT sent to camera")


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]


def raises(fn, text):
    try:
        fn()
    except HTTPException as e:
        assert text.lower() in str(e.detail).lower(), e.detail
        return
    raise AssertionError("expected HTTPException: " + text)


def test_validation_and_password_handling():
    c = cam.validate([{"name": "Rig floor", "kind": "snapshot", "url": f"http://127.0.0.1:{PORT}/snap", "username": "admin", "password": "pw1", "fps": 2}], [])
    assert c[0]["password_enc"] and "pw1" not in c[0]["password_enc"]
    assert cam._dec(c[0]["password_enc"]) == "pw1"
    pub = cam._public(c[0])
    assert "password_enc" not in pub and "password" not in pub and pub["has_password"] is True
    # blank password keeps the stored one; clear_password removes it
    again = cam.validate([{**pub, "password": ""}], c)
    assert again[0]["id"] == c[0]["id"] and cam._dec(again[0]["password_enc"]) == "pw1"
    cleared = cam.validate([{**pub, "clear_password": True}], c)
    assert cleared[0]["password_enc"] == ""
    raises(lambda: cam.validate([{"name": "A", "kind": "rtsp", "url": "http://1.2.3.4/x"}], []), "rtsp://")
    raises(lambda: cam.validate([{"name": "A", "kind": "snapshot", "url": "http://admin:pw@1.2.3.4/x"}], []), "own boxes")
    raises(lambda: cam.validate([{"name": "", "kind": "snapshot", "url": "http://1.2.3.4/x"}], []), "name")
    raises(lambda: cam.validate([{"name": "A", "kind": "snapshot", "url": "http://1.2.3.4/x", "fps": 30}], []), "0.2 to 5")
    raises(lambda: cam.validate([{"name": "A", "kind": "x", "url": "http://1.2.3.4/x"}], []), "type")
    raises(lambda: cam.validate([{"name": "A", "kind": "snapshot", "url": "http://1.2.3.4/a"}, {"name": "a", "kind": "snapshot", "url": "http://1.2.3.4/b"}], []), "twice")
    print("  ✓ validation, encrypted password, never returned, keep/clear")


def test_tickets():
    t = cam.make_ticket("abc", "u")
    assert cam.check_ticket(t, "abc")
    assert not cam.check_ticket(t, "other")
    assert not cam.check_ticket(t[:-1] + ("0" if t[-1] != "0" else "1"), "abc")
    assert not cam.check_ticket(cam.make_ticket("abc", "u", now=time.time() - 3600), "abc")
    assert not cam.check_ticket("", "abc") and not cam.check_ticket("garbage", "abc")
    print("  ✓ stream tickets: camera-bound, signed, expire")


def test_snapshot_stream_and_rtsp_src():
    c = cam.validate([{"name": "Cam", "kind": "snapshot", "url": f"http://127.0.0.1:{PORT}/snap", "username": "admin", "password": "p@ss:1", "fps": 5}], [])[0]
    HITS["n"] = 0
    parts = []
    for p in cam._snapshot_stream(c, max_s=0.9):
        parts.append(p)
    assert len(parts) >= 3, len(parts)
    assert parts[0].startswith(b"--" + cam.BOUNDARY.encode()) and JPEG in parts[0]
    assert all(a and a.startswith("Basic ") for a in HITS["auth"][-3:])
    bad = dict(c, url=f"http://127.0.0.1:{PORT}/missing")
    assert list(cam._snapshot_stream(bad, max_s=5)) == []          # ends after repeated failures (page retries)
    r = cam.validate([{"name": "R", "kind": "rtsp", "url": "rtsp://10.0.0.5:554/Streaming/Channels/102", "username": "ad min", "password": "p@ss:1"}], [])[0]
    assert cam._rtsp_src(r) == "rtsp://ad%20min:p%40ss%3A1@10.0.0.5:554/Streaming/Channels/102"
    print("  ✓ snapshot → MJPEG frames with camera login; unreachable camera ends stream; RTSP source built with encoded login")


def test_read_only():
    src = open(cam.__file__, encoding="utf-8").read()
    calls = [m for m in ("requests.post(", "requests.delete(", "requests.patch(") if m in src]
    assert not calls, calls
    assert src.count("requests.put(") == 1 and "GO2RTC + \"/api/streams\"" in src  # only to the loopback converter
    print("  ✓ cameras are only read (GET); the single PUT goes to the loopback converter")


if __name__ == "__main__":
    test_validation_and_password_handling()
    test_tickets()
    test_snapshot_stream_and_rtsp_src()
    test_read_only()
    print("CAMERA TESTS OK")
