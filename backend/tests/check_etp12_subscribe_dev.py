"""Isolated check of the ETP 1.2 ChannelSubscribe live-data path (Protocol 21).

Synthetic only. It drives the real session handler with a stub WebSocket and a stub historian
reader, so it tests the protocol behaviour - negotiation, subscription bookkeeping, frame
correlation, corrections, annotations, unsubscribe and revocation - without a database and
without any rig data. It is NOT interoperability evidence and NOT a conformance test.

Run:  python3 -I tests/check_etp12_subscribe_dev.py
"""
import asyncio
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('WITSML_DEV_DATABASE_URL', 'postgresql://witsmltest@127.0.0.1:25432/postgres')
for name in ('WITSML_DEV_ETP_WELL_DISCOVERY', 'WITSML_DEV_ETP_WELLBORE', 'WITSML_DEV_ETP_LOG',
             'WITSML_DEV_ETP_CHANNEL_METADATA', 'WITSML_DEV_ETP_CHANNEL_DATA',
             'WITSML_DEV_ETP_CHANNEL_SUBSCRIBE'):
    os.environ[name] = '1'
os.environ['WITSML_DEV_ETP_POLL_SECONDS'] = '0.05'

from services import witsml_dev_etp12 as etp          # noqa: E402

CHANNEL_UUID = '11111111-2222-3333-4444-555555555555'
STAMP = b'credential-stamp'
failures = []


def check(name, condition, detail=''):
    print(('  ok   ' if condition else '  FAIL ') + name + ('' if condition else f' :: {detail}'))
    if not condition:
        failures.append(name)


class StubWebSocket:
    """Only what the handler uses. Incoming frames are fed by the test, outgoing ones collected."""

    def __init__(self):
        self.client = type('c', (), {'host': '127.0.0.1'})()
        self.url = type('u', (), {'scheme': 'wss'})()
        self.headers = {'authorization': 'Basic dGVzdDp0ZXN0'}
        self.scope = {'subprotocols': [etp.codec.SUBPROTOCOL]}
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = None
        self.accepted = False

    async def accept(self, subprotocol=None):
        self.accepted = True

    async def receive(self):
        return await self.incoming.get()

    async def send_bytes(self, payload):
        self.sent.append(etp.codec.decode(payload))

    async def close(self, code=1000, reason=''):
        self.closed = (code, reason)
        await self.incoming.put({'type': 'websocket.disconnect'})

    def feed(self, protocol, name, body, message_id):
        self.incoming.put_nowait({'type': 'websocket.receive',
                                  'bytes': etp.codec.encode(protocol, name, body, message_id, 0)})

    def names(self):
        return [m['name'] for m in self.sent]

    def last(self, name):
        for message in reversed(self.sent):
            if message['name'] == name:
                return message
        return None


def session_request():
    return {'applicationName': 'check', 'applicationVersion': '0', 'clientInstanceId': uuid.uuid4().bytes,
            'requestedProtocols': [
                {'protocol': 0, 'protocolVersion': {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0},
                 'role': 'server', 'protocolCapabilities': {}},
                {'protocol': 21, 'protocolVersion': {'major': 1, 'minor': 2, 'revision': 0, 'patch': 0},
                 'role': 'customer', 'protocolCapabilities': {
                     'MaxRangeDataItemCount': {'item': etp.RANGE_ITEM_LIMIT}}}],
            'supportedDataObjects': [{'qualifiedType': 'witsml21.*', 'dataObjectCapabilities': {}}],
            'supportedCompression': [], 'supportedFormats': ['xml'], 'currentDateTime': 0,
            'endpointCapabilities': {}, 'earliestRetainedChangeTime': 0,
            'serverAuthorizationRequired': False}


def item(channel_id, microseconds, value):
    return {'channelId': channel_id, 'indexes': [{'item': microseconds}],
            'value': {'item': value}, 'valueAttributes': []}


async def settle(rounds=6):
    for _ in range(rounds):
        await asyncio.sleep(etp.SUBSCRIPTION_POLL_SECONDS)


async def run():
    socket = StubWebSocket()
    reads = []
    script = {'appended': {}, 'corrections': {}}
    revoked = {'now': False}

    def fake_metadata(client, requests, channel_ids):
        # Only the session's channel-id registration matters here; the metadata document itself is
        # already covered by check_witsml21_channel_registry.py against the official schema.
        channel_ids[CHANNEL_UUID] = 1
        return {}, {}

    def fake_reader(client, wanted, now):
        reads.append(list(wanted))
        appended = {key: list(script['appended'].get(key, [])) for key, *_ in wanted}
        corrections = {key: list(script['corrections'].get(key, [])) for key, *_ in wanted
                       if script['corrections'].get(key)}
        script['appended'], script['corrections'] = {}, {}
        return appended, corrections

    etp.channel_metadata = fake_metadata
    etp.read_subscription_updates = fake_reader
    etp.authenticate = lambda engine, authorization: 'tester'
    etp.active_rig_grants = lambda engine, client: not revoked['now']
    etp.active_credential_stamp = lambda engine, client: None if revoked['now'] else STAMP

    task = asyncio.create_task(etp.etp(socket))
    socket.feed(0, 'RequestSession', session_request(), 2)
    await settle(2)
    opened = socket.last('OpenSession')
    check('session opens', opened is not None)
    protocol21 = [p for p in opened['body']['supportedProtocols'] if p['protocol'] == 21]
    check('Protocol 21 offered with a detection period', bool(protocol21)
          and 'ChangeDetectionPeriod' in protocol21[0]['protocolCapabilities'],
          protocol21[0]['protocolCapabilities'] if protocol21 else 'absent')

    socket.feed(21, 'GetChannelMetadata', {'uris': {'m': f'eml:///witsml21.Channel({CHANNEL_UUID})'}}, 4)
    await settle(2)

    # --- subscribe, then receive appended samples -------------------------------------------
    socket.feed(21, 'SubscribeChannels', {'channels': {'s1': {
        'channelId': 1, 'startIndex': {'item': None}, 'dataChanges': True,
        'requestLatestIndexCount': None}}}, 6)
    await settle(2)
    check('subscribe accepted', socket.last('SubscribeChannelsResponse') is not None
          and 's1' in socket.last('SubscribeChannelsResponse')['body']['success'])
    script['appended'] = {'s1': [item(1, 1_000_000, 10.0), item(1, 1_500_000, 11.0)]}
    await settle(3)
    data = socket.last('ChannelData')
    check('appended samples are delivered', data is not None and len(data['body']['data']) == 2,
          data['body'] if data else 'no ChannelData')
    check('ChannelData is correlated to the subscribe request',
          data is not None and data['header']['correlationId'] == 6,
          data['header'] if data else '')
    check('no value is invented between samples',
          data is not None and [d['value']['item'] for d in data['body']['data']] == [10.0, 11.0])
    before = len(reads)
    await settle(3)
    check('cursor advanced past the delivered samples',
          len(reads) > before and reads[-1][0][3] == 1_500_000, reads[-1][0][3] if reads else '')

    # --- a corrected value ------------------------------------------------------------------
    script['corrections'] = {'s1': [item(1, 1_000_000, 99.0)]}
    await settle(3)
    replaced = socket.last('RangeReplaced')
    check('a corrected value is reported as RangeReplaced', replaced is not None
          and replaced['body']['data'][0]['value']['item'] == 99.0)
    check('the replaced interval names only the corrected samples', replaced is not None
          and replaced['body']['changedInterval']['startIndex']['item'] == 1_000_000
          and replaced['body']['changedInterval']['endIndex']['item'] == 1_000_000)

    socket.feed(21, 'GetChangeAnnotations', {'channels': {'c': {
        'sinceChangeTime': 0, 'channelIds': [1]}}, 'latestOnly': False}, 8)
    await settle(2)
    annotations = socket.last('GetChangeAnnotationsResponse')
    check('the change is listed as an annotation', annotations is not None
          and len(annotations['body']['changes']['c']['changes']['1']) == 1,
          annotations['body'] if annotations else 'none')

    # --- rejected subscriptions -------------------------------------------------------------
    socket.feed(21, 'SubscribeChannels', {'channels': {'s2': {
        'channelId': 1, 'startIndex': {'item': None}, 'dataChanges': False,
        'requestLatestIndexCount': 5}}}, 10)
    await settle(2)
    rejected = socket.last('ProtocolException')
    check('requestLatestIndexCount is refused, not approximated', rejected is not None
          and rejected['body']['errors'].get('s2', {}).get('code') == 7,
          rejected['body'] if rejected else 'none')
    socket.feed(21, 'SubscribeChannels', {'channels': {'s3': {
        'channelId': 77, 'startIndex': {'item': None}, 'dataChanges': False,
        'requestLatestIndexCount': None}}}, 12)
    await settle(2)
    unknown = socket.last('ProtocolException')
    check('an unknown channel id is refused', unknown['body']['errors'].get('s3', {}).get('code') == 11)

    # --- unsubscribe ------------------------------------------------------------------------
    socket.feed(21, 'UnsubscribeChannels', {'channelIds': {'u': 1}}, 14)
    await settle(2)
    stopped = socket.last('SubscriptionsStopped')
    check('unsubscribe is confirmed', stopped is not None and stopped['body']['channelIds'] == {'u': 1})
    frames = len([m for m in socket.sent if m['name'] == 'ChannelData'])
    script['appended'] = {'s1': [item(1, 9_000_000, 12.0)]}
    await settle(3)
    check('no data after unsubscribe',
          len([m for m in socket.sent if m['name'] == 'ChannelData']) == frames)

    # --- a range request must leave the session able to receive again ------------------------
    etp.parse_channel_ranges = lambda body, channel_ids: [(CHANNEL_UUID, 1, 0, 1)]

    def fake_pages(client, requests, cancelled, output, limit=0):
        output.put(('page', [item(1, 2_000_000, 13.0)]))
        output.put(('done', None))

    etp.produce_range_pages = fake_pages
    socket.feed(21, 'GetRanges', {'requestUuid': uuid.uuid4().bytes,
        'channelRanges': [{'channelIds': [1], 'secondaryIntervals': [],
                           'interval': etp.index_interval(0, 1)}]}, 15)
    await settle(4)
    ranged = socket.last('GetRangesResponse')
    check('a range request is answered', ranged is not None)
    pongs = len([m for m in socket.sent if m['name'] == 'Pong'])
    socket.feed(0, 'Ping', {'currentDateTime': 0}, 17)
    await settle(3)
    check('the session still receives messages after a range request',
          len([m for m in socket.sent if m['name'] == 'Pong']) == pongs + 1)

    # --- revocation stops a silent subscriber ------------------------------------------------
    socket.feed(21, 'SubscribeChannels', {'channels': {'s4': {
        'channelId': 1, 'startIndex': {'item': None}, 'dataChanges': False,
        'requestLatestIndexCount': None}}}, 18)
    await settle(2)
    revoked['now'] = True
    await settle(4)
    final = socket.last('SubscriptionsStopped')
    check('revocation stops the subscription without the client speaking',
          final is not None and final['body']['reason'] == 'Client access revoked', final['body'] if final else '')
    check('the session is closed on revocation', socket.closed is not None and socket.closed[0] == 1008,
          socket.closed)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


if __name__ == '__main__':
    print('ETP 1.2 ChannelSubscribe isolated check (synthetic, no database, no rig data)')
    asyncio.run(run())
    print(('FAILED: ' + ', '.join(failures)) if failures else 'ALL CHECKS PASSED')
    sys.exit(1 if failures else 0)
