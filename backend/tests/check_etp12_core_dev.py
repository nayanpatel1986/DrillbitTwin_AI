"""Separate-process Avro/WebSocket transport check; not ETP interoperability."""
import asyncio
import base64
import datetime as dt
import io
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import avro.io
import avro.schema
import websockets
from sqlalchemy import create_engine, text
from services.witsml_dev_access import set_client
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

DB='postgresql://witsmltest@127.0.0.1:25432/postgres'
if os.getenv('WITSML_DEV_DATABASE_URL') != DB:
    raise SystemExit('Dedicated development database required')
bundle=json.loads(Path('services/etp12_schemas.json').read_text())
schemas={m['name']:avro.schema.parse(json.dumps(m['schema'])) for m in bundle['messages'] if m['name'] in ('MessageHeader','RequestSession','OpenSession','PutDataObjects','GetResources','CloseSession','ProtocolException','Ping','Pong')}

async def check(ca):
    context=ssl.create_default_context(cafile=ca)
    auth='Basic '+base64.b64encode(b'client-a:isolated-development-only').decode()
    async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':auth},proxy=None) as ws:
        assert ws.subprotocol=='etp12.energistics.org'
        version={'major':1,'minor':2,'revision':0,'patch':0}
        body={'applicationName':'isolated test','applicationVersion':'1','clientInstanceId':uuid.uuid4().bytes,
              'requestedProtocols':[{'protocol':0,'protocolVersion':version,'role':'client','protocolCapabilities':{}}],
              'supportedDataObjects':[],'supportedCompression':[],'supportedFormats':[],'currentDateTime':0,
              'earliestRetainedChangeTime':0,'serverAuthorizationRequired':False,'endpointCapabilities':{}}
        stream=io.BytesIO(); encoder=avro.io.BinaryEncoder(stream)
        avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':0,'messageType':1,'correlationId':0,'messageId':1,'messageFlags':2},encoder)
        avro.io.DatumWriter(schemas['RequestSession']).write(body,encoder)
        session_request=stream.getvalue()
        await ws.send(session_request)
        decoder=avro.io.BinaryDecoder(io.BytesIO(await ws.recv()))
        header=avro.io.DatumReader(schemas['MessageHeader']).read(decoder)
        reply=avro.io.DatumReader(schemas['OpenSession']).read(decoder)
        assert header['protocol']==0 and header['messageType']==2 and header['correlationId']==1
        assert not reply['supportedDataObjects'] and {p['protocol'] for p in reply['supportedProtocols']}=={0}
        stream=io.BytesIO(); encoder=avro.io.BinaryEncoder(stream)
        avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':4,'messageType':2,'correlationId':0,'messageId':3,'messageFlags':2},encoder)
        avro.io.DatumWriter(schemas['PutDataObjects']).write({'dataObjects':{},'pruneContainedObjects':False},encoder)
        await ws.send(stream.getvalue())
        decoder=avro.io.BinaryDecoder(io.BytesIO(await ws.recv()))
        header=avro.io.DatumReader(schemas['MessageHeader']).read(decoder)
        error=avro.io.DatumReader(schemas['ProtocolException']).read(decoder)
        assert header['protocol']==4 and header['messageType']==1000 and header['correlationId']==3
        assert error['error']['code']==4, error
        stream=io.BytesIO(); encoder=avro.io.BinaryEncoder(stream)
        avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':0,'messageType':8,'correlationId':0,'messageId':5,'messageFlags':2},encoder)
        avro.io.DatumWriter(schemas['Ping']).write({'currentDateTime':0},encoder)
        await ws.send(stream.getvalue())
        decoder=avro.io.BinaryDecoder(io.BytesIO(await ws.recv()))
        header=avro.io.DatumReader(schemas['MessageHeader']).read(decoder)
        avro.io.DatumReader(schemas['Pong']).read(decoder)
        assert header['messageType']==9 and header['correlationId']==5
        stream=io.BytesIO(); encoder=avro.io.BinaryEncoder(stream)
        avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':3,'messageType':1,'correlationId':0,'messageId':7,'messageFlags':2},encoder)
        avro.io.DatumWriter(schemas['GetResources']).write({'context':{'uri':'eml:///','depth':1,
            'dataObjectTypes':[], 'navigableEdges':'Primary', 'includeSecondaryTargets':False,
            'includeSecondarySources':False}, 'scope':'targets', 'countObjects':False,
            'storeLastWriteFilter':None, 'activeStatusFilter':None, 'includeEdges':False},encoder)
        await ws.send(stream.getvalue())
        decoder=avro.io.BinaryDecoder(io.BytesIO(await ws.recv()))
        header=avro.io.DatumReader(schemas['MessageHeader']).read(decoder)
        error=avro.io.DatumReader(schemas['ProtocolException']).read(decoder)
        assert header['protocol']==3 and header['correlationId']==7 and error['error']['code']==4
    try:
        async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':'Basic invalid'},proxy=None):
            raise AssertionError('Unauthorized client accepted')
    except websockets.exceptions.InvalidStatus as exc:
        assert exc.response.status_code==403
    for username in ('revoked-client', 'etp-no-grants-test'):
        encoded=base64.b64encode((username+':isolated-development-only').encode()).decode()
        try:
            async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':'Basic '+encoded},proxy=None):
                raise AssertionError('Revoked or ungranted client accepted')
        except websockets.exceptions.InvalidStatus as exc:
            assert exc.response.status_code==403
    async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':auth},proxy=None) as ws:
        await ws.send(session_request)
        await ws.recv()
        stream=io.BytesIO(); encoder=avro.io.BinaryEncoder(stream)
        avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':0,'messageType':5,'correlationId':0,'messageId':3,'messageFlags':2},encoder)
        avro.io.DatumWriter(schemas['CloseSession']).write({'reason':'synthetic test complete'},encoder)
        await ws.send(stream.getvalue())
        try:
            await ws.recv()
            raise AssertionError('Closed session remained open')
        except websockets.exceptions.ConnectionClosedOK as exc:
            assert exc.rcvd and exc.rcvd.code == 1000
    live_auth='Basic '+base64.b64encode(b'etp-live-revoke-test:isolated-development-only').decode()
    async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':live_auth},proxy=None) as ws:
        await ws.send(session_request); await ws.recv()
        with engine.begin() as conn:
            conn.execute(text("UPDATE witsml_dev_clients SET active=false WHERE username='etp-live-revoke-test'"))
        await ws.send(session_request)
        try:
            await ws.recv()
            raise AssertionError('Revoked session remained open')
        except websockets.exceptions.ConnectionClosedError as exc:
            assert exc.rcvd and exc.rcvd.code == 1008
    async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':auth},proxy=None) as ws:
        await ws.send(b'\xff')
        try:
            await ws.recv()
            raise AssertionError('Malformed data accepted')
        except websockets.exceptions.ConnectionClosedError as exc:
            assert exc.rcvd and exc.rcvd.code == 1007
    async with websockets.connect('wss://localhost:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':auth},proxy=None) as ws:
        try:
            await ws.recv()
            raise AssertionError('Idle connection remained open')
        except websockets.exceptions.ConnectionClosedError as exc:
            assert exc.rcvd and exc.rcvd.code == 1008
    try:
        async with websockets.connect('wss://127.0.0.1:18444/etp12',ssl=context,subprotocols=['etp12.energistics.org'],additional_headers={'Authorization':auth},proxy=None):
            raise AssertionError('Hostname mismatch accepted')
    except ssl.SSLCertVerificationError:
        pass
    print('WSS core session/closure/reconnect, idle timeout, malformed, revoked/no-grant and modification rejection, hostname verification passed; no data protocols advertised')

now=dt.datetime.now(dt.timezone.utc); ca_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable ETP CA')])
ca=(x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(ca_key,hashes.SHA256()))
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
cert=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])).issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),critical=False).sign(ca_key,hashes.SHA256()))
engine=create_engine(DB)
with engine.begin() as conn:
    if conn.execute(text("SELECT 1 FROM witsml_dev_clients WHERE username IN ('etp-no-grants-test','etp-live-revoke-test')")).first():
        raise SystemExit('Synthetic test client already exists')
    for user in ('etp-no-grants-test','etp-live-revoke-test'):
        set_client(conn,user,'isolated-development-only')
    conn.execute(text("INSERT INTO witsml_dev_grants(username,rig_id) VALUES ('etp-live-revoke-test','rig-a')"))
with tempfile.TemporaryDirectory(prefix='etp-test-') as directory:
    root=Path(directory); (root/'ca.pem').write_bytes(ca.public_bytes(serialization.Encoding.PEM)); (root/'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM)); (root/'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    process=subprocess.Popen([sys.executable,'-m','uvicorn','services.witsml_dev_etp12:app','--host','127.0.0.1','--port','18444','--ssl-keyfile',str(root/'key.pem'),'--ssl-certfile',str(root/'cert.pem'),'--log-level','error'],env=dict(os.environ,WITSML_DEV_ETP_IDLE_SECONDS='2'))
    try:
        deadline = time.monotonic() + 30
        while True:
            if process.poll() is not None:
                raise RuntimeError(f'Isolated ETP process exited before readiness: {process.returncode}')
            try:
                with socket.create_connection(('127.0.0.1', 18444), timeout=0.5):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Isolated ETP listener did not start within 30 seconds')
                time.sleep(0.2)
        asyncio.run(check(str(root/'ca.pem')))
    finally:
        process.terminate(); process.wait(timeout=10)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM witsml_dev_grants WHERE username='etp-live-revoke-test'"))
            conn.execute(text("DELETE FROM witsml_dev_clients WHERE username IN ('etp-no-grants-test','etp-live-revoke-test')"))
        engine.dispose()
