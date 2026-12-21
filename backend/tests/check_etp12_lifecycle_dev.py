"""Simultaneous managed SOAP and Core-only ETP lifecycle with test TLS."""
import datetime as dt
import os
import tempfile
import time
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from services.isolated_app_mode import configure

configure()
from services.witsml_dev_lifecycle import lifecycle, etp_lifecycle

now=dt.datetime.now(dt.timezone.utc); ca_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable lifecycle CA')])
ca=(x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(ca_key,hashes.SHA256()))
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
cert=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])).issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),critical=False).sign(ca_key,hashes.SHA256()))

with tempfile.TemporaryDirectory(prefix='etp-lifecycle-') as directory:
    root=Path(directory); (root/'ca.pem').write_bytes(ca.public_bytes(serialization.Encoding.PEM)); (root/'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM)); (root/'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    try:
        for variable in ('WITSML_DEV_ETP_CA','WITSML_DEV_ETP_CERT','WITSML_DEV_ETP_KEY'):
            os.environ.pop(variable,None)
        assert etp_lifecycle.start()['state']=='failed'
        os.environ.update(WITSML_DEV_ETP_CA=str(root/'ca.pem'),WITSML_DEV_ETP_CERT=str(root/'cert.pem'),WITSML_DEV_ETP_KEY=str(root/'key.pem'))
        os.environ.update(WITSML_DEV_ETP_WELL_STORE='1',WITSML_DEV_ETP_CHANNEL_DATA='1',
                          WITSML21_SCHEMA_ROOT=str(root/'missing-schema'))
        assert lifecycle.start()['state'] in ('starting','healthy')
        assert etp_lifecycle.start()['state'] in ('starting','healthy')
        for _ in range(100):
            soap,etp=lifecycle.status(),etp_lifecycle.status()
            if soap['state']==etp['state']=='healthy':
                break
            assert soap['state'] in ('starting','healthy') and etp['state'] in ('starting','healthy'), (soap,etp)
            time.sleep(.1)
        else:
            raise AssertionError((soap,etp))
        assert etp['data_service_available'] is False and etp['endpoint']=='wss://localhost:18444/etp12'
        assert etp_lifecycle.stop()['state']=='stopped' and lifecycle.status()['state']=='healthy'
        assert etp_lifecycle.start()['state'] in ('starting','healthy')
        for _ in range(100):
            if etp_lifecycle.status()['state']=='healthy': break
            time.sleep(.1)
        else: raise AssertionError('ETP restart failed')
        print('Managed SOAP and ETP Core ran simultaneously; verified TLS probe, independent stop/restart, 2.1 data unavailable')
    finally:
        etp_lifecycle.stop(); lifecycle.stop()
