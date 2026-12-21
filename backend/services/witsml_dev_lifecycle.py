"""Lifecycle for the explicitly isolated, locally managed SOAP child only."""
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
URL = 'http://127.0.0.1:18081'


class DevLifecycle:
    def __init__(self):
        self.lock = threading.RLock()
        self.child = None
        self.token = None
        self.started = 0
        self.last_failure = None

    def _require_isolation(self):
        if os.getenv('DRILLBIT_ISOLATED_TEST') != '1' or os.getenv('DATABASE_URL') != DB:
            raise ValueError('Managed WITSML service requires the isolated development environment')

    def start(self):
        self._require_isolation()
        with self.lock:
            if self.child and self.child.poll() is None:
                return self.status()
            wsdl = os.getenv('WITSML_DEV_WSDL', '')
            if not wsdl or not Path(wsdl).is_file():
                self.last_failure = 'Official development WSDL is not configured or unavailable'
                return self.status()
            self.token = secrets.token_urlsafe(32)
            public_endpoint = os.getenv('WITSML_DEV_PUBLIC_ENDPOINT', URL + '/witsml')
            env = dict(os.environ, WITSML_DEV_DATABASE_URL=DB, WITSML_DEV_HEALTH_TOKEN=self.token,
                       WITSML_DEV_PUBLIC_ENDPOINT=public_endpoint)
            env.pop('WITSML_DEV_TEST_READ_DELAY_MS', None)
            self.last_failure = None
            try:
                self.child = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'services.witsml_dev_soap:app',
                                               '--host', '127.0.0.1', '--port', '18081', '--no-proxy-headers'],
                                              cwd=str(Path(__file__).resolve().parents[1]), env=env,
                                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.started = time.monotonic()
            except OSError:
                self.child = None
                self.last_failure = 'Could not start the isolated SOAP process'
            return self.status()

    def status(self):
        self._require_isolation()
        with self.lock:
            state, detail = 'stopped', 'No managed SOAP process'
            if self.child:
                code = self.child.poll()
                if code is not None:
                    state, detail = 'failed', f'Managed SOAP process exited (code {code})'
                else:
                    try:
                        response = requests.get(URL + '/internal/health', headers={'X-Witsml-Health': self.token}, timeout=0.5)
                        ok = response.status_code == 200 and response.json() == {'service': 'witsml-dev-soap', 'ready': True}
                    except (requests.RequestException, ValueError):
                        ok = False
                    if ok:
                        state, detail = 'healthy', 'Managed SOAP process responded to its private health probe'
                    elif time.monotonic() - self.started < 10:
                        state, detail = 'starting', 'Waiting for the managed SOAP health probe'
                    else:
                        state, detail = 'failed', 'Managed SOAP process did not respond to its health probe'
            elif self.last_failure:
                state, detail = 'failed', self.last_failure
            return {'version': '1.4.1.1', 'state': state, 'detail': detail,
                    'endpoint': os.getenv('WITSML_DEV_PUBLIC_ENDPOINT', URL + '/witsml') if state == 'healthy' else None,
                    'scope': 'isolated managed process', 'experimental': True}

    def stop(self):
        self._require_isolation()
        with self.lock:
            if self.child and self.child.poll() is None:
                self.child.terminate()
                try:
                    self.child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait(timeout=5)
            self.child = None
            self.token = None
            self.last_failure = None
            return self.status()


lifecycle = DevLifecycle()


class DevEtpLifecycle(DevLifecycle):
    """Managed Core-only WSS experiment, explicitly not a WITSML data server."""
    def start(self):
        self._require_isolation()
        with self.lock:
            if self.child and self.child.poll() is None:
                return self.status()
            cert, key, ca = (os.getenv(name, '') for name in ('WITSML_DEV_ETP_CERT', 'WITSML_DEV_ETP_KEY', 'WITSML_DEV_ETP_CA'))
            if not all(value and Path(value).is_file() for value in (cert, key, ca)):
                self.last_failure = 'Development TLS certificate, key and CA are required'
                return self.status()
            self.token = secrets.token_urlsafe(32)
            env = dict(os.environ, WITSML_DEV_DATABASE_URL=DB, WITSML_DEV_ETP_HEALTH_TOKEN=self.token)
            # The managed UI control is Core-only; explicit channel experiments
            # must not be enabled accidentally through the parent environment.
            for name in ('WITSML_DEV_ETP_WELL_DISCOVERY', 'WITSML_DEV_ETP_WELL_STORE',
                         'WITSML_DEV_ETP_WELLBORE', 'WITSML_DEV_ETP_LOG',
                         'WITSML_DEV_ETP_CHANNEL_METADATA', 'WITSML_DEV_ETP_CHANNEL_DATA'):
                env.pop(name, None)
            self.last_failure = None
            try:
                self.child = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'services.witsml_dev_etp12:app',
                    '--host', '127.0.0.1', '--port', '18444', '--no-proxy-headers', '--ssl-certfile', cert, '--ssl-keyfile', key],
                    cwd=str(Path(__file__).resolve().parents[1]), env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.started = time.monotonic()
            except OSError:
                self.child = None
                self.last_failure = 'Could not start the isolated ETP Core process'
            return self.status()

    def status(self):
        self._require_isolation()
        with self.lock:
            state, detail = 'stopped', 'No managed ETP Core process'
            if self.child:
                code = self.child.poll()
                if code is not None:
                    state, detail = 'failed', f'Managed ETP Core process exited (code {code})'
                else:
                    try:
                        with requests.Session() as session:
                            session.trust_env = False
                            response = session.get('https://localhost:18444/internal/health',
                                headers={'X-Witsml-Health': self.token}, verify=os.environ['WITSML_DEV_ETP_CA'], timeout=0.5)
                        ok = response.status_code == 200 and response.json() == {'service': 'etp12-core-experiment', 'ready': True}
                    except (requests.RequestException, ValueError, KeyError):
                        ok = False
                    if ok:
                        state, detail = 'healthy', 'Core-only process responded to verified TLS health probe; no data protocols'
                    elif time.monotonic() - self.started < 10:
                        state, detail = 'starting', 'Waiting for verified TLS health probe'
                    else:
                        state, detail = 'failed', 'ETP Core process or verified TLS health probe failed'
            elif self.last_failure:
                state, detail = 'failed', self.last_failure
            return {'state': state, 'detail': detail, 'endpoint': 'wss://localhost:18444/etp12' if state == 'healthy' else None,
                    'scope': 'isolated managed Core-only experiment', 'data_service_available': False}


etp_lifecycle = DevEtpLifecycle()
