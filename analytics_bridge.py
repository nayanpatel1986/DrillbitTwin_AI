"""Update without restart: serve the UPDATED Rig Analytics + operational alerts next to the running DrillBit Twin.

Why: a running Python program cannot load changed Python files. Instead of restarting DrillBit Twin, this starts a small,
separate analytics process (port 18002) with the new files, and points only the web server's /api/analytics/ path at it
(graceful nginx reload: no connection is dropped). Everything else - PLC collector, database, live data, login, cameras,
Edge-to-Central sync - keeps running untouched in the original program.

Safety:
* Read-only to the PLC: this process only loads the Rig Analytics router (historian reads); it never starts the collector,
  Modbus, MQTT or any sync agent.
* If the analytics process is not answering, nginx falls back to the original backend (old analytics) automatically.
* The next time DrillBit Twin restarts for any reason, it rewrites the web-server configuration (bridge gone) and its own
  backend loads the updated files; this process sees the restart and exits by itself.

Usage (from INSTALL_UPDATE.bat, with the application's own Python):
    runtime\\python\\python.exe analytics_bridge.py install     start/replace the analytics process and switch nginx to it
    runtime\\python\\python.exe analytics_bridge.py remove      switch nginx back to the original backend and stop the process
    runtime\\python\\python.exe analytics_bridge.py serve       (internal) the analytics process itself
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
LOGS = ROOT / 'logs'
PORT = 18002
PIDFILE = DATA / 'analytics_bridge.pid'
NGINX = ROOT / 'runtime' / 'nginx'
CONF = NGINX / 'conf' / 'nginx.conf'
MARK = '# analytics_bridge'
UPSTREAM = ('    upstream analytics_bridge {  ' + MARK + ' (temporary: removed when DrillBit Twin restarts)\n'
            f'        server 127.0.0.1:{PORT} max_fails=1 fail_timeout=10s;\n'
            '        server 127.0.0.1:18000 backup;\n'
            '    }\n')
LOCATION = ('        location /api/analytics/ {  ' + MARK + '\n'
            '            proxy_pass http://analytics_bridge/analytics/;\n'
            '            proxy_next_upstream error timeout http_502 http_503;\n'
            '            proxy_set_header Host $host;\n'
            '            proxy_read_timeout 120s;\n'
            '            add_header Cache-Control "no-store" always;\n'
            '        }\n')


def launcher_pid():
    try:
        return json.loads((DATA / 'launcher.json').read_text()).get('pid')
    except Exception:
        return None


def patch_conf(text: str) -> str:
    """nginx.conf with the bridge (idempotent). Raises if the expected blocks are not found."""
    if MARK in text:
        return text
    if 'http {' not in text or '        location /api/ {' not in text:
        raise RuntimeError('nginx.conf has an unexpected layout - not changed')
    text = text.replace('http {\n', 'http {\n' + UPSTREAM, 1)
    return text.replace('        location /api/ {', LOCATION + '        location /api/ {', 1)


def unpatch_conf(text: str) -> str:
    return text.replace(UPSTREAM, '').replace(LOCATION, '')


def nginx(*args):
    return subprocess.run([str(NGINX / 'nginx.exe'), *args], cwd=NGINX, capture_output=True, text=True, timeout=30)


def health(timeout=2.0):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/health', timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def stop_process():
    try:
        pid = int(PIDFILE.read_text().strip())
    except Exception:
        return
    subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
    for _ in range(20):
        if not health(0.5):
            break
        time.sleep(0.5)
    PIDFILE.unlink(missing_ok=True)


def install():
    if not launcher_pid():
        print('DrillBit Twin is not running: nothing to bridge (the new files are used at the next start).')
        return 2
    original = CONF.read_text()
    stop_process()                                   # an analytics process from an earlier update runs old code: replace it
    LOGS.mkdir(exist_ok=True)
    log = (LOGS / 'analytics_bridge.log').open('ab')
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    proc = subprocess.Popen([sys.executable, str(Path(__file__)), 'serve'], cwd=ROOT / 'backend', stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, creationflags=flags)
    PIDFILE.write_text(str(proc.pid))
    for _ in range(90):
        if health():
            break
        if proc.poll() is not None:
            print('The analytics process stopped while starting - see logs\\analytics_bridge.log. Nothing else was changed.')
            PIDFILE.unlink(missing_ok=True)
            return 1
        time.sleep(1)
    else:
        print('The analytics process did not answer within 90 s - see logs\\analytics_bridge.log. Nothing else was changed.')
        stop_process()
        return 1
    try:
        CONF.write_text(patch_conf(original))
        t = nginx('-t')
        if t.returncode != 0:
            raise RuntimeError('nginx -t failed: ' + (t.stderr or t.stdout)[-300:])
        r = nginx('-s', 'reload')
        if r.returncode != 0:
            raise RuntimeError('nginx reload failed: ' + (r.stderr or r.stdout)[-300:])
    except Exception as exc:
        CONF.write_text(original)
        nginx('-s', 'reload')
        stop_process()
        print(f'Web-server switch failed ({exc}). Restored the previous configuration; nothing else changed.')
        return 1
    print('BRIDGE ON: Rig Analytics and the operational alerts now run the updated files (port 18002). '
          'Nothing was stopped. The bridge ends by itself when DrillBit Twin restarts.')
    return 0


def remove():
    if CONF.exists():
        text = CONF.read_text()
        if MARK in text:
            CONF.write_text(unpatch_conf(text))
            nginx('-s', 'reload')
    stop_process()
    print('Bridge removed: /api/analytics/ is served by the original backend again.')
    return 0


def serve():
    sys.path.insert(0, str(ROOT))
    import launcher                                   # environment only (database, JWT) - nothing is started
    launcher.environment()
    sys.path.insert(0, str(ROOT / 'backend'))
    os.chdir(ROOT / 'backend')
    pid0 = launcher_pid()
    import threading

    def watch():                                      # DrillBit Twin restarted or stopped -> this bridge is no longer needed
        while True:
            time.sleep(20)
            if launcher_pid() != pid0:
                os._exit(0)
    threading.Thread(target=watch, daemon=True).start()
    import uvicorn
    from fastapi import FastAPI
    from services.drilling_analytics_api import router
    app = FastAPI(title='DrillBit Twin - Rig Analytics update bridge')
    app.include_router(router)

    @app.get('/health')
    def _health():
        return {'status': 'ok', 'bridge': True}
    uvicorn.run(app, host='127.0.0.1', port=PORT, log_level='warning')
    return 0


if __name__ == '__main__':
    action = sys.argv[1] if len(sys.argv) > 1 else ''
    sys.exit({'install': install, 'remove': remove, 'serve': serve}.get(action, lambda: (print(__doc__), 1)[1])())
