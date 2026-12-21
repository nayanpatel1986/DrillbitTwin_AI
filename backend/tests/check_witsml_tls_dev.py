"""Verify isolated HTTPS using a disposable CA, without disabling verification."""
import datetime
import ipaddress
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

if os.getenv('WITSML_DEV_DATABASE_URL') != 'postgresql://witsmltest@127.0.0.1:25432/postgres':
    raise SystemExit('Disposable development database required')
now = datetime.datetime.now(datetime.timezone.utc)
ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Disposable WITSML test CA')])
ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
      .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
      .not_valid_after(now + datetime.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
      .sign(ca_key, hashes.SHA256()))
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([
            x509.DNSName('localhost'), x509.IPAddress(ipaddress.ip_address('172.20.10.3'))]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True).sign(ca_key, hashes.SHA256()))
with tempfile.TemporaryDirectory(prefix='witsml-tls-') as directory:
    root = Path(directory)
    (root / 'ca.pem').write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (root / 'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root / 'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    subprocess.run([sys.executable, str(Path(__file__).with_name('check_witsml_trial_certificate.py')),
                    '--ip', '172.20.10.3', '--cert', str(root / 'cert.pem'),
                    '--key', str(root / 'key.pem'), '--ca', str(root / 'ca.pem')], check=True, timeout=10)
    env = dict(os.environ, WITSML_DEV_PUBLIC_ENDPOINT='https://localhost:18443/witsml')
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'services.witsml_dev_soap:app', '--host', '127.0.0.1', '--port', '18443', '--ssl-keyfile', str(root / 'key.pem'), '--ssl-certfile', str(root / 'cert.pem'), '--log-level', 'error', '--no-proxy-headers'], env=env)
    try:
        for _ in range(60):
            try:
                response = requests.get('https://localhost:18443/witsml?wsdl', verify=str(root / 'ca.pem'), auth=('client-a', 'isolated-development-only'), timeout=2)
                break
            except requests.ConnectionError:
                time.sleep(.1)
        else:
            raise RuntimeError('HTTPS service did not start')
        assert response.status_code == 200
        try:
            requests.get('https://127.0.0.1:18443/witsml?wsdl', verify=str(root / 'ca.pem'), timeout=2)
        except requests.exceptions.SSLError:
            pass
        else:
            raise AssertionError('Wrong hostname was accepted')
        response = requests.get('https://localhost:18443/witsml?wsdl', headers={'Forwarded': 'host=evil.invalid;proto=http', 'X-Forwarded-Host': 'evil.invalid', 'X-Forwarded-Proto': 'http'}, verify=str(root / 'ca.pem'), auth=('client-a', 'isolated-development-only'), timeout=5)
        assert b'https://localhost:18443/witsml' in response.content and b'evil.invalid' not in response.content
        client_code = '''import requests,sys
from zeep import Client
from zeep.transports import Transport
s=requests.Session(); s.verify=sys.argv[1]; s.auth=('client-a','isolated-development-only')
c=Client('https://localhost:18443/witsml?wsdl',transport=Transport(session=s,timeout=5))
assert c.service._binding_options['address']=='https://localhost:18443/witsml'
assert c.service.WMLS_GetVersion()=='1.4.1.1'
print('Separate Zeep client used verified advertised HTTPS address')'''
        subprocess.run([sys.executable, '-c', client_code, str(root / 'ca.pem')], check=True, timeout=15)
        print('Trusted CA and hostname verification passed; wrong hostname and spoofed forwarded headers rejected')
    finally:
        server.terminate()
        server.wait(timeout=10)
