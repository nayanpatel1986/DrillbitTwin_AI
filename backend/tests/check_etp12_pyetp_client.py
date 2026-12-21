"""Independent pyetp interoperability probe against the isolated WSS fixture."""

import asyncio
import base64
import os
import ssl
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ['TEMP']) / 'drillbit-witsml-dev' / 'pyetp-client'))
if not hasattr(os, 'sched_getaffinity'):
    os.sched_getaffinity = lambda _pid: set(range(os.cpu_count() or 1))

import websockets
from lxml import etree
from energistics.base import Protocol, Role
from energistics.etp.v12.datatypes import SupportedDataObject, SupportedProtocol
from energistics.etp.v12.datatypes.object import ContextInfo, ContextScopeKind, RelationshipKind
from energistics.etp.v12.protocol.discovery import GetResources, GetResourcesResponse
from energistics.etp.v12.protocol.store import GetDataObjects, GetDataObjectsResponse
from pyetp.client import ETPClient


async def main():
    ca, well_uuid, denied_uuid = sys.argv[1:4]
    ssl_context = ssl.create_default_context(cafile=ca)
    password = base64.b64encode(b'synthetic-a:isolated-development-only').decode('ascii')
    async with websockets.connect('wss://localhost:18445/etp12', ssl=ssl_context,
            proxy=None, subprotocols=['etp12.energistics.org'],
            additional_headers={'Authorization': f'Basic {password}'}) as websocket:
        client = ETPClient(websocket, etp_timeout=10, use_compression=False)
        client.requested_protocols = [
            SupportedProtocol(protocol=Protocol.CORE, role=Role.CLIENT),
            SupportedProtocol(protocol=Protocol.DISCOVERY, role=Role.CUSTOMER),
            SupportedProtocol(protocol=Protocol.STORE, role=Role.CUSTOMER),
        ]
        kinds = ['Well']
        if os.getenv('WITSML_TEST_BORE_A'):
            kinds.extend(['Wellbore', 'Log', 'ChannelSet', 'Channel'])
        client.supported_data_objects = [SupportedDataObject(qualified_type=f'witsml21.{kind}') for kind in kinds]
        async with client:
            discovery = GetResources(context=ContextInfo(uri='eml:///', depth=1,
                data_object_types=['witsml21.Well'], navigable_edges=RelationshipKind.PRIMARY),
                scope=ContextScopeKind.TARGETS)
            discovered = await client.send_and_recv(discovery)
            assert len(discovered) == 1 and isinstance(discovered[0], GetResourcesResponse)
            uris = {r.uri for r in discovered[0].resources}
            expected = f'eml:///witsml21.Well({well_uuid})'
            assert uris == {expected} and f'eml:///witsml21.Well({denied_uuid})' not in uris
            objects = await client.send_and_recv(GetDataObjects(uris={'well': expected}))
            assert len(objects) == 1 and isinstance(objects[0], GetDataObjectsResponse)
            assert objects[0].data_objects['well'].resource.uri == expected
            if len(kinds) > 1:
                schema_path = (Path(os.environ['WITSML21_SCHEMA_ROOT']) /
                    'energyml/data/witsml/v2.1/xsd_schemas/WitsmlAllObjects.xsd')
                schema = etree.XMLSchema(etree.parse(str(schema_path)))
                parent = expected
                for kind, env_name, scope in (('Wellbore', 'WITSML_TEST_BORE_A', ContextScopeKind.SOURCES),
                                              ('Log', 'WITSML_TEST_LOG_A', ContextScopeKind.SOURCES),
                                              ('ChannelSet', 'WITSML_TEST_SET_A', ContextScopeKind.TARGETS),
                                              ('Channel', 'WITSML_TEST_CHANNEL_A', ContextScopeKind.TARGETS)):
                    expected_child = f'eml:///witsml21.{kind}({os.environ[env_name]})'
                    found = await client.send_and_recv(GetResources(context=ContextInfo(
                        uri=parent, depth=1, data_object_types=[f'witsml21.{kind}'],
                        navigable_edges=RelationshipKind.PRIMARY), scope=scope))
                    assert len(found) == 1 and isinstance(found[0], GetResourcesResponse)
                    assert expected_child in {r.uri for r in found[0].resources}, (kind, found)
                    retrieved = await client.send_and_recv(GetDataObjects(uris={'object': expected_child}))
                    assert len(retrieved) == 1 and isinstance(retrieved[0], GetDataObjectsResponse)
                    item = retrieved[0].data_objects['object']
                    assert item.resource.uri == expected_child
                    schema.assertValid(etree.fromstring(item.data))
                    parent = expected_child
    print('PASS: independent pyetp negotiated WSS and schema-validated authorized synthetic ' + ', '.join(kinds))


asyncio.run(main())
