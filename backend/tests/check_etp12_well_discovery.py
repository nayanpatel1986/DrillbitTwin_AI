"""Isolated synthetic WSS discovery test; not an interoperability certification."""
import asyncio
import base64
import datetime as dt
import io
import json
import os
import queue
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import uuid
from pathlib import Path

import avro.io
import avro.schema
import websockets
import psutil
from lxml import etree
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine, text
from services.witsml_dev_access import DEV_DB, set_client
from services.witsml21_dev_catalog import install_well_discovery, publish_well, install_wellbore_discovery, publish_wellbore, install_log_discovery, publish_log
from services.witsml21_dev_channels import install_channel_registry, publish_channel

if os.getenv('WITSML_DEV_DATABASE_URL') != DEV_DB:
    raise SystemExit('Dedicated development database required')

bundle = json.loads(Path('services/etp12_schemas.json').read_text())
schemas = {m['name']: avro.schema.parse(json.dumps(m['schema'])) for m in bundle['messages']
           if m['name'] in ('MessageHeader', 'RequestSession', 'OpenSession', 'GetResources', 'GetResourcesResponse',
                            'GetDataObjects', 'GetDataObjectsResponse', 'ProtocolException', 'PutDataObjects',
                            'GetChannelMetadata', 'GetChannelMetadataResponse', 'GetRanges', 'GetRangesResponse',
                            'CancelGetRanges', 'Ping', 'Pong')}


class ClientDatumWriter(avro.io.DatumWriter):
    def write_union(self, writers_schema, datum, encoder):
        if ([schema.type for schema in writers_schema.schemas] == ['null','long','double','record']
                and isinstance(datum,int) and not isinstance(datum,bool)):
            encoder.write_long(1)
            return self.write_data(writers_schema.schemas[1],datum,encoder)
        if ([schema.type for schema in writers_schema.schemas][:6] == ['null','boolean','int','long','float','double']
                and isinstance(datum,int) and not isinstance(datum,bool)):
            encoder.write_long(3)
            return self.write_data(writers_schema.schemas[3],datum,encoder)
        return super().write_union(writers_schema,datum,encoder)


async def client(cafile, expected, forbidden):
    auth = 'Basic ' + base64.b64encode(b'synthetic-a:isolated-development-only').decode()
    ctx = ssl.create_default_context(cafile=cafile)
    async with websockets.connect('wss://localhost:18445/etp12', ssl=ctx, proxy=None,
                                  subprotocols=['etp12.energistics.org'], additional_headers={'Authorization': auth}) as ws:
        version = {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0}
        last_message_id = 0
        def encode(protocol, message_type, message_id, name, body):
            nonlocal last_message_id
            assert message_id > last_message_id and message_id % 2 == 1
            last_message_id = message_id
            buf = io.BytesIO(); encoder = avro.io.BinaryEncoder(buf)
            avro.io.DatumWriter(schemas['MessageHeader']).write({'protocol':protocol, 'messageType':message_type,
                'correlationId':0, 'messageId':message_id, 'messageFlags':2}, encoder)
            ClientDatumWriter(schemas[name]).write(body, encoder)
            return buf.getvalue()
        def decode(payload, name):
            decoder = avro.io.BinaryDecoder(io.BytesIO(payload))
            header = avro.io.DatumReader(schemas['MessageHeader']).read(decoder)
            if header['messageType'] == 1000 and name != 'ProtocolException':
                error = avro.io.DatumReader(schemas['ProtocolException']).read(decoder)
                raise AssertionError(f'Unexpected protocol error for {name}: {error}')
            return header, avro.io.DatumReader(schemas[name]).read(decoder)
        data_test = os.getenv('WITSML_TEST_DATA') == '1'
        channel_test = os.getenv('WITSML_TEST_CHANNEL') == '1' or data_test
        log_test = os.getenv('WITSML_TEST_LOG') == '1' or channel_test
        bore_test = os.getenv('WITSML_TEST_BORE') == '1' or log_test
        supported_objects = [{'qualifiedType':'witsml21.Well','dataObjectCapabilities':{}}]
        if bore_test:
            supported_objects.append({'qualifiedType':'witsml21.Wellbore','dataObjectCapabilities':{}})
        if log_test:
            supported_objects.append({'qualifiedType':'witsml21.Log','dataObjectCapabilities':{}})
        if channel_test:
            supported_objects.extend({'qualifiedType':t,'dataObjectCapabilities':{}} for t in ('witsml21.ChannelSet','witsml21.Channel'))
        requested_protocols = [
            {'protocol':0,'protocolVersion':version,'role':'client','protocolCapabilities':{}},
            {'protocol':3,'protocolVersion':version,'role':'customer','protocolCapabilities':{}},
            {'protocol':4,'protocolVersion':version,'role':'customer','protocolCapabilities':{}}]
        if data_test:
            requested_protocols.append({'protocol':21,'protocolVersion':version,'role':'customer',
                                        'protocolCapabilities':{'MaxRangeDataItemCount':{'item':1000000}}})
        await ws.send(encode(0, 1, 1, 'RequestSession', {'applicationName':'Synthetic client', 'applicationVersion':'1',
            'clientInstanceId':uuid.uuid4().bytes, 'requestedProtocols':[
                *requested_protocols],
            'supportedDataObjects':supported_objects,
            'supportedCompression':[], 'supportedFormats':[], 'currentDateTime':0,
            'earliestRetainedChangeTime':0, 'serverAuthorizationRequired':False, 'endpointCapabilities':{}}))
        header, opened = decode(await ws.recv(), 'OpenSession')
        assert header['correlationId'] == 1 and {p['protocol'] for p in opened['supportedProtocols']} == ({0,3,4,21} if data_test else {0,3,4})
        if data_test:
            range_cap = next(p for p in opened['supportedProtocols'] if p['protocol']==21)
            assert range_cap['protocolCapabilities']['MaxRangeDataItemCount']['item'] == 1000000
        request = {'context':{'uri':'eml:///','depth':1,'dataObjectTypes':['witsml21.Well'],
            'navigableEdges':'Primary','includeSecondaryTargets':False,'includeSecondarySources':False},
            'scope':'targets','countObjects':False,'storeLastWriteFilter':None,'activeStatusFilter':None,'includeEdges':False}
        await ws.send(encode(3, 1, 3, 'GetResources', request))
        header, response = decode(await ws.recv(), 'GetResourcesResponse')
        uris = {r['uri'] for r in response['resources']}
        assert header['correlationId'] == 3 and uris == {f'eml:///witsml21.Well({expected})'}, uris
        assert f'eml:///witsml21.Well({forbidden})' not in uris
        uri = next(iter(uris))
        await ws.send(encode(4, 1, 5, 'GetDataObjects', {'uris':{'well':uri}, 'format':'xml'}))
        header, response = decode(await ws.recv(), 'GetDataObjectsResponse')
        item = response['dataObjects']['well']
        assert header['correlationId'] == 5 and item['resource']['uri'] == uri
        path = Path(os.environ['WITSML21_SCHEMA_ROOT']) / 'energyml/data/witsml/v2.1/xsd_schemas/WitsmlAllObjects.xsd'
        schema = etree.XMLSchema(etree.parse(str(path), etree.XMLParser(no_network=True, resolve_entities=False)))
        xml = etree.fromstring(item['data']); schema.assertValid(xml)
        assert xml.get('uuid') == expected and b'SYNTHETIC A UPDATED' in item['data']
        if bore_test:
            bore_uri = f"eml:///witsml21.Wellbore({os.environ['WITSML_TEST_BORE_A']})"
            other_bore = f"eml:///witsml21.Wellbore({os.environ['WITSML_TEST_BORE_B']})"
            bore_request = {'context':{'uri':uri,'depth':1,'dataObjectTypes':['witsml21.Wellbore'],
                'navigableEdges':'Both','includeSecondaryTargets':False,'includeSecondarySources':False},
                'scope':'sources','countObjects':False,'storeLastWriteFilter':None,'activeStatusFilter':None,'includeEdges':False}
            await ws.send(encode(3, 1, 7, 'GetResources', bore_request))
            header, response = decode(await ws.recv(), 'GetResourcesResponse')
            assert header['correlationId'] == 7 and {r['uri'] for r in response['resources']} == {bore_uri}
            denied_request = dict(bore_request, context=dict(bore_request['context'],
                uri=f'eml:///witsml21.Well({forbidden})'))
            await ws.send(encode(3, 1, 9, 'GetResources', denied_request))
            header, response = decode(await ws.recv(), 'ProtocolException')
            assert header['correlationId'] == 9 and response['error']['code'] == 11
            await ws.send(encode(4, 1, 11, 'GetDataObjects', {'uris':{'bore':bore_uri},'format':'xml'}))
            header, response = decode(await ws.recv(), 'GetDataObjectsResponse')
            bore_xml = etree.fromstring(response['dataObjects']['bore']['data']); schema.assertValid(bore_xml)
            assert bore_xml.get('uuid') == os.environ['WITSML_TEST_BORE_A']
            assert bore_xml.xpath('string(//*[local-name()="Well"]/*[local-name()="Uuid"])') == expected
            assert b'SYNTHETIC BORE UPDATED' in response['dataObjects']['bore']['data']
            for message_id, candidate in ((13,other_bore),(15,f'eml:///witsml21.Wellbore({uuid.uuid4()})')):
                await ws.send(encode(4,1,message_id,'GetDataObjects',{'uris':{'bore':candidate},'format':'xml'}))
                header, response = decode(await ws.recv(), 'ProtocolException')
                assert response['errors']['bore']['code'] == 11
            print('PASS: Wellbore discovery, schema-valid retrieval, parent reference and cross-rig denial')
            if log_test:
                log_uri = f"eml:///witsml21.Log({os.environ['WITSML_TEST_LOG_A']})"
                other_log = f"eml:///witsml21.Log({os.environ['WITSML_TEST_LOG_B']})"
                log_request = {'context':{'uri':bore_uri,'depth':1,'dataObjectTypes':['witsml21.Log'],
                    'navigableEdges':'Both','includeSecondaryTargets':False,'includeSecondarySources':False},
                    'scope':'sources','countObjects':False,'storeLastWriteFilter':None,'activeStatusFilter':None,'includeEdges':False}
                await ws.send(encode(3,1,17,'GetResources',log_request))
                header, response = decode(await ws.recv(),'GetResourcesResponse')
                assert header['correlationId']==17 and {r['uri'] for r in response['resources']} == {log_uri}
                await ws.send(encode(4,1,19,'GetDataObjects',{'uris':{'log':log_uri},'format':'xml'}))
                header, response = decode(await ws.recv(),'GetDataObjectsResponse')
                log_xml = etree.fromstring(response['dataObjects']['log']['data']); schema.assertValid(log_xml)
                assert log_xml.get('uuid') == os.environ['WITSML_TEST_LOG_A']
                assert log_xml.xpath('string(//*[local-name()="Wellbore"]/*[local-name()="Uuid"])') == os.environ['WITSML_TEST_BORE_A']
                assert b'SYNTHETIC LOG UPDATED' in response['dataObjects']['log']['data']
                for msg_id,candidate in ((21,other_log),(23,f'eml:///witsml21.Log({uuid.uuid4()})')):
                    await ws.send(encode(4,1,msg_id,'GetDataObjects',{'uris':{'log':candidate},'format':'xml'}))
                    header,response=decode(await ws.recv(),'ProtocolException')
                    assert response['errors']['log']['code']==11
                denied_log = dict(log_request, context=dict(log_request['context'],uri=other_bore))
                await ws.send(encode(3,1,25,'GetResources',denied_log))
                header,response=decode(await ws.recv(),'ProtocolException')
                assert response['error']['code']==11
                print('PASS: Log discovery, schema-valid header, parent reference and cross-rig denial')
                if channel_test:
                    set_uri=f"eml:///witsml21.ChannelSet({os.environ['WITSML_TEST_SET_A']})"
                    channel_uri=f"eml:///witsml21.Channel({os.environ['WITSML_TEST_CHANNEL_A']})"
                    other_channel=f"eml:///witsml21.Channel({os.environ['WITSML_TEST_CHANNEL_B']})"
                    def child_request(parent,kind):
                        return {'context':{'uri':parent,'depth':1,'dataObjectTypes':['witsml21.'+kind],
                            'navigableEdges':'Both','includeSecondaryTargets':False,'includeSecondarySources':False},
                            'scope':'targets','countObjects':False,'storeLastWriteFilter':None,'activeStatusFilter':None,'includeEdges':False}
                    assert log_xml.xpath('count(//*[local-name()="ChannelSet"])') == 1
                    await ws.send(encode(3,1,27,'GetResources',child_request(log_uri,'ChannelSet')))
                    header,response=decode(await ws.recv(),'GetResourcesResponse')
                    assert {r['uri'] for r in response['resources']}=={set_uri}
                    await ws.send(encode(3,1,29,'GetResources',child_request(set_uri,'Channel')))
                    header,response=decode(await ws.recv(),'GetResourcesResponse')
                    assert channel_uri in {r['uri'] for r in response['resources']}
                    for msg_id,candidate,kind in ((31,set_uri,'ChannelSet'),(33,channel_uri,'Channel')):
                        await ws.send(encode(4,1,msg_id,'GetDataObjects',{'uris':{'object':candidate},'format':'xml'}))
                        header,response=decode(await ws.recv(),'GetDataObjectsResponse')
                        channel_xml=etree.fromstring(response['dataObjects']['object']['data']); schema.assertValid(channel_xml)
                        assert etree.QName(channel_xml).localname==kind
                    await ws.send(encode(4,1,35,'GetDataObjects',{'uris':{'object':other_channel},'format':'xml'}))
                    header,response=decode(await ws.recv(),'ProtocolException')
                    assert response['errors']['object']['code']==11
                    print('PASS: ChannelSet/Channel metadata discovery, schema-valid Store and rig denial')
                    if data_test:
                        channel_uri2=f"eml:///witsml21.Channel({os.environ['WITSML_TEST_CHANNEL_A2']})"
                        await ws.send(encode(21,1,37,'GetChannelMetadata',{'uris':{'a':channel_uri,'b':channel_uri2,'other':other_channel}}))
                        header,response=decode(await ws.recv(),'GetChannelMetadataResponse')
                        ids={key:value['id'] for key,value in response['metadata'].items()}
                        assert set(ids)=={'a','b'} and ids['a']!=ids['b']
                        assert all(value['uom']=='m' and value['status']=='Inactive' for value in response['metadata'].values())
                        first=int(dt.datetime(2026,1,1,tzinfo=dt.timezone.utc).timestamp())*1000000
                        a_interval=response['metadata']['a']['indexes'][0]['interval']
                        b_interval=response['metadata']['b']['indexes'][0]['interval']
                        assert (a_interval['startIndex']['item'],a_interval['endIndex']['item'])==(first,first+699000000)
                        assert (b_interval['startIndex']['item'],b_interval['endIndex']['item'])==(first,first+1000000)
                        header,response=decode(await ws.recv(),'ProtocolException')
                        assert response['errors']['other']['code']==11
                        interval={'startIndex':{'item':first},'endIndex':{'item':first+2000000},'uom':'s','depthDatum':''}
                        def range_request(channel_list):
                            return {'requestUuid':uuid.uuid4().bytes,'channelRanges':[{'channelIds':channel_list,'interval':interval,'secondaryIntervals':[]}]}
                        for msg_id,key,expected_values in ((39,'a',[1.5,None]),(41,'b',[10.0,20.0])):
                            await ws.send(encode(21,9,msg_id,'GetRanges',range_request([ids[key]])))
                            header,response=decode(await ws.recv(),'GetRangesResponse')
                            assert header['correlationId']==msg_id and [x['value']['item'] for x in response['data']]==expected_values
                            assert [x['indexes'][0]['item'] for x in response['data']]==[first,first+1000000]
                        await ws.send(encode(21,9,43,'GetRanges',range_request([ids['a'],ids['b']])))
                        header,response=decode(await ws.recv(),'GetRangesResponse')
                        assert len(response['data'])==4 and header['messageFlags']==2
                        await ws.send(encode(21,9,45,'GetRanges',range_request([99999])))
                        header,response=decode(await ws.recv(),'ProtocolException')
                        assert response['error']['code']==1002
                        await ws.send(encode(21,1,47,'GetChannelMetadata',{'uris':{}}))
                        header,response=decode(await ws.recv(),'ProtocolException')
                        assert header['correlationId']==47 and response['error']['code']==5
                        await ws.send(encode(21,9,49,'GetRanges',{'requestUuid':uuid.uuid4().bytes,'channelRanges':[]}))
                        header,response=decode(await ws.recv(),'ProtocolException')
                        assert header['correlationId']==49 and response['error']['code']==5
                        print('PASS: protocol 21 returned synthetic historian values and gaps with negotiated range capability')
        for message_id, candidate, code in ((51, f'eml:///witsml21.Well({forbidden})', 11),
                                             (53, 'not-a-uri', 9),
                                             (55, f'eml:///witsml21.Well({uuid.uuid4()})', 11)):
            await ws.send(encode(4, 1, message_id, 'GetDataObjects', {'uris':{'query':candidate}, 'format':'xml'}))
            header, response = decode(await ws.recv(), 'ProtocolException')
            assert header['correlationId'] == message_id and response['errors']['query']['code'] == code
        await ws.send(encode(4, 2, 57, 'PutDataObjects', {'dataObjects':{}, 'pruneContainedObjects':False}))
        header, response = decode(await ws.recv(), 'ProtocolException')
        assert header['correlationId'] == 57 and response['error']['code'] == 6
        await ws.send(encode(4, 1, 59, 'GetDataObjects', {'uris':{'allowed':uri,
            'denied':f'eml:///witsml21.Well({forbidden})'}, 'format':'xml'}))
        header, response = decode(await ws.recv(), 'GetDataObjectsResponse')
        assert header['correlationId'] == 59 and header['messageFlags'] == 1 and set(response['dataObjects']) == {'allowed'}
        header, response = decode(await ws.recv(), 'ProtocolException')
        assert header['correlationId'] == 59 and header['messageFlags'] == 3 and response['errors']['denied']['code'] == 11
        if data_test:
            long_interval={'startIndex':{'item':first+100000000},
                           'endIndex':{'item':first+699000000},'uom':'s','depthDatum':''}
            def long_request(request_uuid):
                return {'requestUuid':request_uuid,'channelRanges':[
                    {'channelIds':[ids['a']],'interval':long_interval,'secondaryIntervals':[]}]}
            await ws.send(encode(21,9,61,'GetRanges',long_request(uuid.uuid4().bytes)))
            lengths=[]; values=[]; flags=[]
            while True:
                header,response=decode(await ws.recv(),'GetRangesResponse')
                assert header['correlationId']==61
                lengths.append(len(response['data'])); flags.append(header['messageFlags'])
                values.extend(item['value']['item'] for item in response['data'])
                if header['messageFlags'] & 2: break
            assert lengths==[256,256,88] and flags==[1,1,2]
            assert values==list(map(float,range(100,700)))
            if os.getenv('WITSML_TEST_SKIP_CANCEL') != '1':
                cancel_uuid=uuid.uuid4().bytes
                await ws.send(encode(21,9,63,'GetRanges',long_request(cancel_uuid)))
                header,response=decode(await ws.recv(),'GetRangesResponse')
                assert header['correlationId']==63 and header['messageFlags']==1
                cancelled_values = [item['value']['item'] for item in response['data']]
                await ws.send(encode(21,11,65,'CancelGetRanges',{'requestUuid':cancel_uuid}))
                while True:
                    payload = await ws.recv()
                    probe = avro.io.DatumReader(schemas['MessageHeader']).read(
                        avro.io.BinaryDecoder(io.BytesIO(payload)))
                    if probe['messageType'] == 1000:
                        header,error = decode(payload,'ProtocolException')
                        assert header['correlationId']==65 and error['error']['code']==8
                        continue
                    header,response=decode(payload,'GetRangesResponse')
                    assert header['correlationId']==63
                    cancelled_values.extend(item['value']['item'] for item in response['data'])
                    if header['messageFlags'] & 2:
                        break
                assert len(cancelled_values) <= 600 and len(cancelled_values) == len(set(cancelled_values))
                await ws.send(encode(0,8,67,'Ping',{'currentDateTime':0}))
                while True:
                    payload = await ws.recv()
                    probe = avro.io.DatumReader(schemas['MessageHeader']).read(
                        avro.io.BinaryDecoder(io.BytesIO(payload)))
                    if probe['messageType'] == 1000:
                        header,error=decode(payload,'ProtocolException')
                        assert header['correlationId']==65 and error['error']['code']==8
                        continue
                    header,response=decode(payload,'Pong')
                    assert header['correlationId']==67
                    break
                print('PASS: 600 synthetic records in three bounded multipart frames; cancellation kept session usable')
            else:
                print('PASS: 600 synthetic records in three bounded multipart frames')
        if os.getenv('WITSML_TEST_FINAL') == '1':
            test_engine = create_engine(DEV_DB)
            try:
                if data_test:
                    arrival = dt.datetime(2026,1,1,tzinfo=dt.timezone.utc)+dt.timedelta(microseconds=1500000)
                    with test_engine.begin() as conn:
                        conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
                            VALUES (:time,CAST(:tags AS jsonb),CAST(:fields AS jsonb))'''),
                            {'time':arrival,'tags':json.dumps({'device_name':os.environ['WITSML_TEST_DEVICE']}),
                             'fields':json.dumps({'RAW_A':3.0})})
                    arrival_us=first+1500000
                    arrival_interval={'startIndex':{'item':arrival_us},'endIndex':{'item':arrival_us},'uom':'s','depthDatum':''}
                    await ws.send(encode(21,9,71,'GetRanges',{'requestUuid':uuid.uuid4().bytes,'channelRanges':[
                        {'channelIds':[ids['a']],'interval':arrival_interval,'secondaryIntervals':[]}]}))
                    header,response=decode(await ws.recv(),'GetRangesResponse')
                    assert [(v['indexes'][0]['item'],v['value']['item']) for v in response['data']]==[(arrival_us,3.0)]
                with test_engine.begin() as conn:
                    if log_test:
                        conn.execute(text("DELETE FROM witsml_dev_logs WHERE well_id=1 AND wellbore_uid='bore-a' AND uid='log-a'"))
                if log_test:
                    await ws.send(encode(4,1,73,'GetDataObjects',{'uris':{'log':log_uri},'format':'xml'}))
                    header,response=decode(await ws.recv(),'ProtocolException')
                    assert response['errors']['log']['code']==11
                with test_engine.begin() as conn:
                    if bore_test:
                        conn.execute(text("DELETE FROM witsml_dev_wellbores WHERE well_id=1 AND uid='bore-a'"))
                if bore_test:
                    await ws.send(encode(4,1,75,'GetDataObjects',{'uris':{'bore':bore_uri},'format':'xml'}))
                    header, response = decode(await ws.recv(), 'ProtocolException')
                    assert response['errors']['bore']['code'] == 11
                with test_engine.begin() as conn:
                    conn.execute(text('DELETE FROM witsml_dev_well_rigs WHERE well_id=1'))
                await ws.send(encode(4, 1, 77, 'GetDataObjects', {'uris':{'deleted':uri}, 'format':'xml'}))
                header, response = decode(await ws.recv(), 'ProtocolException')
                assert header['correlationId'] == 77 and response['errors']['deleted']['code'] == 11
                with test_engine.begin() as conn:
                    conn.execute(text("UPDATE witsml_dev_clients SET active=false WHERE username='synthetic-a'"))
                if data_test:
                    await ws.send(encode(21,9,79,'GetRanges',range_request([ids['a']])))
                else:
                    await ws.send(encode(4,1,79,'GetDataObjects',{'uris':{'deleted':uri},'format':'xml'}))
                try:
                    await ws.recv()
                    raise AssertionError('Revoked client remained connected')
                except websockets.exceptions.ConnectionClosedError as exc:
                    assert exc.rcvd and exc.rcvd.code == 1008
            finally:
                test_engine.dispose()
        print('PASS: separate TLS client discovered and schema-validated a Well; cross-rig, malformed, unknown and writes rejected')

    if data_test:
        last_message_id = 0
        auth_b = 'Basic ' + base64.b64encode(b'synthetic-b:isolated-development-only').decode()
        async with websockets.connect('wss://localhost:18445/etp12', ssl=ctx, proxy=None,
                                      subprotocols=['etp12.energistics.org'], additional_headers={'Authorization':auth_b}) as ws:
            await ws.send(encode(0,1,1,'RequestSession',{'applicationName':'Synthetic rig B','applicationVersion':'1',
                'clientInstanceId':uuid.uuid4().bytes,'requestedProtocols':requested_protocols,
                'supportedDataObjects':supported_objects,'supportedCompression':[],'supportedFormats':[],
                'currentDateTime':0,'earliestRetainedChangeTime':0,'serverAuthorizationRequired':False,'endpointCapabilities':{}}))
            header,opened=decode(await ws.recv(),'OpenSession')
            assert 21 in {p['protocol'] for p in opened['supportedProtocols']}
            await ws.send(encode(21,1,3,'GetChannelMetadata',{'uris':{'b':other_channel,'denied':channel_uri}}))
            header,response=decode(await ws.recv(),'GetChannelMetadataResponse')
            channel_id=response['metadata']['b']['id']
            header,response=decode(await ws.recv(),'ProtocolException')
            assert response['errors']['denied']['code']==11
            boundary=first+2000000
            interval={'startIndex':{'item':boundary},'endIndex':{'item':boundary+1000000},'uom':'s','depthDatum':''}
            await ws.send(encode(21,9,5,'GetRanges',{'requestUuid':uuid.uuid4().bytes,'channelRanges':[
                {'channelIds':[channel_id],'interval':interval,'secondaryIntervals':[]}]}))
            header,response=decode(await ws.recv(),'GetRangesResponse')
            assert [(v['indexes'][0]['item'],v['value']['item']) for v in response['data']]==[(boundary,2.5)]
            print('PASS: changeover boundary sample belongs only to later synthetic rig')
            if os.getenv('WITSML_TEST_FINAL') == '1':
                test_engine = create_engine(DEV_DB)
                try:
                    with test_engine.begin() as conn:
                        set_client(conn, 'synthetic-b', 'rotated-synthetic-password')
                    await ws.send(encode(0,8,7,'Ping',{'currentDateTime':0}))
                    try:
                        await ws.recv()
                        raise AssertionError('Rotated client remained connected')
                    except websockets.exceptions.ConnectionClosedError as exc:
                        assert exc.rcvd and exc.rcvd.code == 1008
                    print('PASS: active ETP session closed after synthetic credential rotation')
                finally:
                    test_engine.dispose()


if len(sys.argv) == 5 and sys.argv[1] == '--client':
    asyncio.run(client(*sys.argv[2:]))
    raise SystemExit(0)

schema = 'witsml21_discovery_' + uuid.uuid4().hex
synthetic_device = 'witsml21-etp-test-' + uuid.uuid4().hex
long_device = synthetic_device + '-long'
base = create_engine(DEV_DB)
with base.begin() as conn:
    conn.execute(text(f'CREATE SCHEMA "{schema}"'))
engine = create_engine(DEV_DB, connect_args={'options': f'-csearch_path={schema}'})
try:
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE wells (id integer PRIMARY KEY, name text NOT NULL, status text NOT NULL)'))
        conn.execute(text('CREATE TABLE witsml_dev_well_rigs (well_id integer PRIMARY KEY, rig_id text NOT NULL)'))
        conn.execute(text('CREATE TABLE witsml_dev_wellbores (well_id integer NOT NULL, uid text NOT NULL, name text NOT NULL, PRIMARY KEY(well_id,uid))'))
        conn.execute(text('CREATE TABLE witsml_dev_logs (well_id integer NOT NULL, wellbore_uid text NOT NULL, uid text NOT NULL, name text NOT NULL, PRIMARY KEY(well_id,wellbore_uid,uid))'))
        conn.execute(text('CREATE TABLE witsml_dev_clients (username text PRIMARY KEY, salt text NOT NULL, password_hash text NOT NULL, active boolean NOT NULL)'))
        conn.execute(text('CREATE TABLE witsml_dev_grants (username text NOT NULL, rig_id text NOT NULL)'))
        conn.execute(text("INSERT INTO wells VALUES (1,'SYNTHETIC A','active'),(2,'SYNTHETIC B','active')"))
        conn.execute(text("INSERT INTO witsml_dev_well_rigs VALUES (1,'rig-a'),(2,'rig-b')"))
        conn.execute(text("INSERT INTO witsml_dev_wellbores VALUES (1,'bore-a','SYNTHETIC BORE A'),(2,'bore-b','SYNTHETIC BORE B')"))
        conn.execute(text("INSERT INTO witsml_dev_logs VALUES (1,'bore-a','log-a','SYNTHETIC LOG A'),(2,'bore-b','log-b','SYNTHETIC LOG B')"))
        set_client(conn, 'synthetic-a', 'isolated-development-only')
        conn.execute(text("INSERT INTO witsml_dev_grants VALUES ('synthetic-a','rig-a')"))
        set_client(conn, 'synthetic-b', 'isolated-development-only')
        conn.execute(text("INSERT INTO witsml_dev_grants VALUES ('synthetic-b','rig-b')"))
    install_well_discovery(engine)
    first, second = publish_well(engine, 1), publish_well(engine, 2)
    data_test = os.getenv('WITSML_TEST_DATA') == '1'
    channel_test = os.getenv('WITSML_TEST_CHANNEL') == '1' or data_test
    log_test = os.getenv('WITSML_TEST_LOG') == '1' or channel_test
    bore_test = os.getenv('WITSML_TEST_BORE') == '1' or log_test
    if bore_test:
        install_wellbore_discovery(engine)
        bore_a, bore_b = publish_wellbore(engine, 1, 'bore-a'), publish_wellbore(engine, 2, 'bore-b')
        assert publish_wellbore(engine, 1, 'bore-a') == bore_a
    if log_test:
        install_log_discovery(engine)
        log_a,log_b=publish_log(engine,1,'bore-a','log-a'),publish_log(engine,2,'bore-b','log-b')
        assert publish_log(engine,1,'bore-a','log-a')==log_a
    if channel_test:
        with engine.begin() as conn:
            conn.execute(text('''CREATE TABLE witsml_dev_curves (
                well_id integer,wellbore_uid text,log_uid text,mnemonic text,source text,
                historian_unit text,output_unit text,enabled boolean,verified boolean,evidence text,
                PRIMARY KEY(well_id,wellbore_uid,log_uid,mnemonic))'''))
            conn.execute(text('''CREATE TABLE witsml21_dev_channel_references (
                well_id integer,wellbore_uid text,log_uid text,mnemonic text,global_mnemonic text,
                property_uuid uuid,property_type text,property_title text,company_uuid uuid,company_type text,
                company_title text,evidence text,verified boolean,PRIMARY KEY(well_id,wellbore_uid,log_uid,mnemonic))'''))
            conn.execute(text('''INSERT INTO witsml_dev_curves VALUES
                (1,'bore-a','log-a','A','RAW_A','m','m',true,true,'synthetic'),
                (1,'bore-a','log-a','B','RAW_B','m','m',true,true,'synthetic'),
                (2,'bore-b','log-b','A','RAW_A','m','m',true,true,'synthetic')'''))
            conn.execute(text('''INSERT INTO witsml21_dev_channel_references
                SELECT well_id,wellbore_uid,log_uid,mnemonic,mnemonic,
                'd1880cb7-021c-4bf6-b0fd-5a733081dd32','eml23.PropertyKind','Synthetic property',
                'e1880cb7-021c-4bf6-b0fd-5a733081dd32','eml23.BusinessAssociate','Synthetic company','synthetic',true
                FROM witsml_dev_curves'''))
        install_channel_registry(engine)
        set_a,channel_a=publish_channel(engine,1,'bore-a','log-a','A','inactive')
        _,channel_a2=publish_channel(engine,1,'bore-a','log-a','B','inactive')
        _,channel_b=publish_channel(engine,2,'bore-b','log-b','A','inactive')
    if data_test:
        start = dt.datetime(2026,1,1,tzinfo=dt.timezone.utc)
        with engine.begin() as conn:
            conn.execute(text('''CREATE TABLE witsml_well_assignments (
                device_name text,well_id integer,wellbore_uid text,starts_at timestamptz,ends_at timestamptz)'''))
            conn.execute(text('''INSERT INTO witsml_well_assignments VALUES
                (:device,1,'bore-a',:start,:boundary),(:device,2,'bore-b',:boundary,NULL),
                (:long_device,1,'bore-a',:long_start,:long_end)'''),
                {'device':synthetic_device,'long_device':long_device,'start':start,
                 'boundary':start+dt.timedelta(seconds=2),
                 'long_start':start+dt.timedelta(seconds=100),
                 'long_end':start+dt.timedelta(seconds=700)})
            assert conn.execute(text("SELECT count(*) FROM telemetry.modbus WHERE tags->>'device_name'=:device"),
                                {'device':synthetic_device}).scalar_one()==0
            for seconds,fields in ((0,{'RAW_A':1.5,'RAW_B':10.0}),(1,{'RAW_B':20.0}),(2,{'RAW_A':2.5,'RAW_B':30.0})):
                conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
                    VALUES (:time,CAST(:tags AS jsonb),CAST(:fields AS jsonb))'''),
                    {'time':start+dt.timedelta(seconds=seconds),'tags':json.dumps({'device_name':synthetic_device}),
                     'fields':json.dumps(fields)})
            conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
                SELECT :start + g * interval '1 second', CAST(:tags AS jsonb),
                    jsonb_build_object('RAW_A',g::double precision)
                FROM generate_series(100,699) AS g'''),
                {'start':start,'tags':json.dumps({'device_name':long_device})})
        from services import witsml_dev_etp12 as range_service
        previous_engine, range_service.engine = range_service.engine, engine
        previous_timeout = range_service.RANGE_TIMEOUT_SECONDS
        try:
            request = [(channel_a,1,int((start+dt.timedelta(seconds=100)).timestamp()*1000000),
                        int((start+dt.timedelta(seconds=699)).timestamp()*1000000))]
            def collect(limit):
                output = queue.Queue(maxsize=2)
                cancelled = threading.Event()
                worker = threading.Thread(target=range_service.produce_range_pages,
                    args=('synthetic-a',request,cancelled,output,limit),daemon=True)
                worker.start()
                frames=[]
                while True:
                    kind,value = output.get(timeout=20)
                    frames.append((kind,value))
                    if kind in ('done','limit','error'):
                        break
                worker.join(timeout=6)
                assert not worker.is_alive()
                return frames
            process=psutil.Process()
            rss_before=process.memory_info().rss
            tracemalloc.start()
            frames=collect(300)
            _,peak=tracemalloc.get_traced_memory()
            tracemalloc.stop()
            rss_after=process.memory_info().rss
            assert [len(value) for kind,value in frames if kind=='page']==[256,44]
            assert frames[-1][0]=='limit'
            range_service.RANGE_TIMEOUT_SECONDS=0
            timed=collect(1000000)
            assert timed[-1][0]=='error' and isinstance(timed[-1][1],TimeoutError)
            print(f'PASS: range worker limit/timeout; Python peak={peak} bytes, RSS delta={rss_after-rss_before} bytes')
        finally:
            range_service.RANGE_TIMEOUT_SECONDS=previous_timeout
            range_service.engine=previous_engine
            previous_engine.dispose()
    assert publish_well(engine, 1) == first
    with engine.begin() as conn:
        conn.execute(text("UPDATE wells SET name='SYNTHETIC A UPDATED' WHERE id=1"))
        assert conn.execute(text('SELECT revision FROM witsml21_dev_well_resources WHERE well_id=1')).scalar_one() == 2
        if bore_test:
            conn.execute(text("UPDATE witsml_dev_wellbores SET name='SYNTHETIC BORE UPDATED' WHERE well_id=1 AND uid='bore-a'"))
        if log_test:
            conn.execute(text("UPDATE witsml_dev_logs SET name='SYNTHETIC LOG UPDATED' WHERE well_id=1 AND uid='log-a'"))
    with engine.connect() as conn:
        tx = conn.begin()
        conn.execute(text("UPDATE wells SET name='ROLLBACK' WHERE id=1"))
        if bore_test:
            conn.execute(text("UPDATE witsml_dev_wellbores SET name='ROLLBACK BORE' WHERE well_id=1 AND uid='bore-a'"))
        if log_test:
            conn.execute(text("UPDATE witsml_dev_logs SET name='ROLLBACK LOG' WHERE well_id=1 AND uid='log-a'"))
        tx.rollback()
    engine.dispose()
    with engine.connect() as conn:
        row = conn.execute(text('SELECT object_uuid,name,revision FROM witsml21_dev_well_resources WHERE well_id=1')).first()
        assert str(row.object_uuid) == first and row.name == 'SYNTHETIC A UPDATED' and row.revision == 2
        if bore_test:
            bore_row = conn.execute(text('SELECT object_uuid,name,revision FROM witsml21_dev_bore_resources WHERE well_id=1')).first()
            assert str(bore_row.object_uuid) == bore_a and bore_row.name == 'SYNTHETIC BORE UPDATED' and bore_row.revision == 3
        if log_test:
            log_row=conn.execute(text('SELECT object_uuid,name,revision FROM witsml21_dev_log_resources WHERE well_id=1')).first()
            assert str(log_row.object_uuid)==log_a and log_row.name=='SYNTHETIC LOG UPDATED' and log_row.revision==(6 if channel_test else 4)
    now = dt.datetime.now(dt.timezone.utc); ca_key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable CA')])
    ca = x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(ca_key,hashes.SHA256())
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    cert = x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])).issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),critical=False).sign(ca_key,hashes.SHA256())
    with tempfile.TemporaryDirectory(prefix='etp-well-') as directory:
        root = Path(directory); (root/'ca.pem').write_bytes(ca.public_bytes(serialization.Encoding.PEM)); (root/'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM)); (root/'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        schema_root = str(Path(os.environ['TEMP'])/'drillbit-witsml-dev'/'witsml21-official')
        env = dict(os.environ, PGOPTIONS=f'-csearch_path={schema}', WITSML_DEV_ETP_WELL_DISCOVERY='1',
                   WITSML_DEV_ETP_WELL_STORE='1', WITSML21_SCHEMA_ROOT=schema_root)
        if bore_test:
            env.update(WITSML_DEV_ETP_WELLBORE='1', WITSML_TEST_BORE_A=bore_a, WITSML_TEST_BORE_B=bore_b)
        if log_test:
            env.update(WITSML_DEV_ETP_LOG='1',WITSML_TEST_LOG_A=log_a,WITSML_TEST_LOG_B=log_b)
        if channel_test:
            env.update(WITSML_DEV_ETP_CHANNEL_METADATA='1',WITSML_TEST_SET_A=set_a,
                       WITSML_TEST_CHANNEL_A=channel_a,WITSML_TEST_CHANNEL_A2=channel_a2,WITSML_TEST_CHANNEL_B=channel_b)
        if data_test:
            env.update(WITSML_DEV_ETP_CHANNEL_DATA='1',WITSML_TEST_DEVICE=synthetic_device,
                       WITSML_DEV_ETP_RANGE_TEST_DELAY_MS='50')
        for attempt in range(2):
            server = subprocess.Popen([sys.executable,'-m','uvicorn','services.witsml_dev_etp12:app','--host','127.0.0.1','--port','18445','--ssl-keyfile',str(root/'key.pem'),'--ssl-certfile',str(root/'cert.pem'),'--log-level','error'], env=env)
            try:
                deadline=time.monotonic()+45
                while True:
                    if server.poll() is not None: raise RuntimeError('Server exited before startup')
                    try:
                        with socket.create_connection(('127.0.0.1',18445),timeout=0.5): break
                    except OSError:
                        if time.monotonic()>deadline: raise RuntimeError('Server startup timed out')
                        time.sleep(0.2)
                client_env = dict(env, WITSML_TEST_FINAL='1' if attempt else '0')
                subprocess.run([sys.executable,__file__,'--client',str(root/'ca.pem'),first,second],env=client_env,check=True,timeout=60)
                if os.getenv('WITSML_TEST_PYETP') == '1' and attempt == 0:
                    subprocess.run([sys.executable,'tests/check_etp12_pyetp_client.py',
                        str(root/'ca.pem'),first,second],env=client_env,check=True,timeout=60)
                if data_test and attempt == 0:
                    started = time.monotonic()
                    server_process = psutil.Process(server.pid)
                    rss_start = server_process.memory_info().rss
                    load_env = dict(client_env, WITSML_TEST_SKIP_CANCEL='1')
                    clients = [subprocess.Popen([sys.executable,__file__,'--client',
                        str(root/'ca.pem'),first,second],env=load_env,
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True) for _ in range(3)]
                    try:
                        with engine.connect() as changer:
                            tx = changer.begin()
                            changer.execute(text("SET LOCAL lock_timeout='500ms'"))
                            change_started = time.monotonic()
                            changer.execute(text('''UPDATE witsml_well_assignments SET ends_at=ends_at+interval '1 second'
                                WHERE device_name=:device'''), {'device':long_device})
                            change_ms = (time.monotonic()-change_started)*1000
                            tx.rollback()
                        rss_peak = rss_start
                        while any(child.poll() is None for child in clients):
                            rss_peak = max(rss_peak, server_process.memory_info().rss)
                            time.sleep(0.05)
                        results = [child.communicate(timeout=5) for child in clients]
                        assert all(child.returncode == 0 for child in clients), results
                        duration = time.monotonic()-started
                        assert change_ms < 500 and duration < 60 and rss_peak < 512*1024*1024, (
                            f'changeover_update={change_ms:.1f}ms duration={duration:.2f}s '
                            f'server_rss_peak={rss_peak} bytes')
                        print(f'PASS: 3 separate concurrent WSS clients; duration={duration:.2f}s '
                              f'changeover_update={change_ms:.1f}ms server_rss_peak={rss_peak} bytes')
                    finally:
                        for child in clients:
                            if child.poll() is None:
                                child.terminate(); child.wait(timeout=5)
            finally:
                server.terminate(); server.wait(timeout=10)
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM witsml_dev_well_rigs WHERE well_id=1'))
        row = conn.execute(text('SELECT deleted_at,revision FROM witsml21_dev_well_resources WHERE well_id=1')).first()
        assert row.deleted_at is not None and row.revision == 3
    print('PASS: update, rollback, reconnect persistence and binding-deletion tombstone')
finally:
    engine.dispose()
    if os.getenv('WITSML_TEST_DATA') == '1':
        with base.begin() as conn:
            conn.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'device_name' IN (:device,:long_device)"),
                         {'device':synthetic_device,'long_device':long_device})
    with base.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    base.dispose()
