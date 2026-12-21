"""Managed HTTPS SOAP child; independent of collection and central sync."""
import os
import secrets
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

import requests
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from sqlalchemy import text

from services.witsml_prod_access import database_url, engine_for_service


class SoapLifecycle:
    def __init__(self):
        self.lock = threading.RLock()
        self.child = None
        self.token = None
        self.started = 0
        self.failure = None
        self.log_stream = None

    def preflight(self):
        database_url()
        endpoint = os.getenv('WITSML_SERVER_PUBLIC_ENDPOINT', '')
        parsed = urlsplit(endpoint)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.path != '/witsml'
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not parsed.port):
            raise ValueError('Configure an exact HTTPS /witsml URL with an explicit port')
        if (os.getenv('WITSML_SERVICE_CONTEXT') == 'production'
                and parsed.hostname in ('127.0.0.1', 'localhost', '::1')):
            raise ValueError('A production WITSML endpoint must be reachable by external clients')
        for key in ('WITSML_SERVER_WSDL', 'WITSML_SERVER_CERT', 'WITSML_SERVER_KEY', 'WITSML_SERVER_CA'):
            if not os.getenv(key) or not Path(os.environ[key]).is_file():
                raise ValueError(f'{key} is not configured as an existing file')
        certificate = x509.load_pem_x509_certificate(Path(os.environ['WITSML_SERVER_CERT']).read_bytes())
        now = datetime.now(timezone.utc)
        if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
            raise ValueError('WITSML HTTPS certificate is not currently valid')
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        try:
            address = ip_address(parsed.hostname)
        except ValueError:
            matched = parsed.hostname in names.get_values_for_type(x509.DNSName)
        else:
            matched = address in names.get_values_for_type(x509.IPAddress)
        if not matched:
            raise ValueError('WITSML endpoint is absent from certificate SAN')
        private_key = serialization.load_pem_private_key(
            Path(os.environ['WITSML_SERVER_KEY']).read_bytes(), password=None)
        public_format = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if certificate.public_key().public_bytes(*public_format) != private_key.public_key().public_bytes(*public_format):
            raise ValueError('WITSML certificate and private key do not match')
        ssl.create_default_context(cafile=os.environ['WITSML_SERVER_CA'])
        return parsed

    def enabled(self):
        engine = engine_for_service()
        try:
            with engine.connect() as conn:
                return bool(conn.execute(text('SELECT enabled FROM witsml_service_config WHERE singleton=true')).scalar_one())
        finally:
            engine.dispose()

    def start(self):
        with self.lock:
            if self.child and self.child.poll() is None:
                return self.status()
            if not self.enabled():
                self.failure = None
                return self.status()
            try:
                parsed = self.preflight()
                self.token = secrets.token_urlsafe(32)
                env = dict(os.environ, WITSML_SERVER_HEALTH_TOKEN=self.token)
                env.pop('WITSML_DEV_TEST_READ_DELAY_MS', None)
                root = Path(__file__).resolve().parents[2]
                log = root / 'logs' / 'witsml-soap.log'
                log.parent.mkdir(parents=True, exist_ok=True)
                self.log_stream = log.open('ab')
                host = '127.0.0.1' if os.getenv('WITSML_SERVICE_CONTEXT') == 'disposable-test' else '0.0.0.0'
                self.child = subprocess.Popen([
                    sys.executable, '-m', 'uvicorn', 'services.witsml_prod_soap:app',
                    '--host', host, '--port', str(parsed.port), '--no-proxy-headers',
                    '--ssl-certfile', os.environ['WITSML_SERVER_CERT'],
                    '--ssl-keyfile', os.environ['WITSML_SERVER_KEY'],
                ], cwd=str(root / 'backend'), env=env, stdin=subprocess.DEVNULL,
                    stdout=self.log_stream, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.started = time.monotonic()
                self.failure = None
            except (OSError, ValueError, RuntimeError) as exc:
                self.failure = str(exc)
            return self.status()

    def status(self):
        with self.lock:
            if self.child:
                code = self.child.poll()
                if code is not None:
                    state, detail = 'failed', f'SOAP process exited with code {code}'
                else:
                    endpoint = os.environ['WITSML_SERVER_PUBLIC_ENDPOINT']
                    try:
                        response = requests.get(endpoint.rsplit('/witsml', 1)[0] + '/internal/health',
                            headers={'X-Witsml-Health': self.token},
                            verify=os.environ['WITSML_SERVER_CA'], timeout=1)
                        healthy = response.status_code == 200 and response.json() == {
                            'service': 'witsml-soap', 'ready': True}
                    except (requests.RequestException, ValueError):
                        healthy = False
                    if healthy:
                        state, detail = 'healthy', 'Authenticated HTTPS health probe succeeded'
                    elif time.monotonic() - self.started < 10:
                        state, detail = 'starting', 'Waiting for HTTPS health probe'
                    else:
                        state, detail = 'failed', 'HTTPS health probe failed'
            elif self.failure:
                state, detail = 'failed', self.failure
            else:
                state, detail = 'stopped', 'No managed SOAP process'
            return {'version': '1.4.1.1', 'state': state, 'detail': detail,
                    'endpoint': os.getenv('WITSML_SERVER_PUBLIC_ENDPOINT') if state == 'healthy' else None,
                    'scope': 'managed HTTPS process', 'experimental': True}

    def stop(self):
        with self.lock:
            if self.child and self.child.poll() is None:
                self.child.terminate()
                try:
                    self.child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait(timeout=5)
            self.child = None
            self.token = None
            self.failure = None
            if self.log_stream:
                self.log_stream.close()
                self.log_stream = None
            return self.status()


lifecycle = SoapLifecycle()
