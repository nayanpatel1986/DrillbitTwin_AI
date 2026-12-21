"""Independent Zeep client for the local development transport only."""
import os
import requests
from lxml import etree
from requests.auth import HTTPBasicAuth
from zeep import Client
from zeep.transports import Transport

url = 'http://127.0.0.1:18081/witsml'
assert requests.get(url + '?wsdl', timeout=5).status_code == 401
assert requests.post(url, data=b'<invalid/>', timeout=5).status_code == 401
session = requests.Session()
session.auth = HTTPBasicAuth(os.environ['WITSML_DEV_USER'], os.environ['WITSML_DEV_PASSWORD'])
client = Client(url + '?wsdl', transport=Transport(session=session, timeout=10))
assert client.service.WMLS_GetVersion() == '1.4.1.1'
cap = client.service.WMLS_GetCap(OptionsIn='dataVersion=1.4.1.1')
print('GetCap:', cap)
cap_schema = etree.XMLSchema(etree.parse(os.environ['WITSML_DEV_CAP_XSD']))
cap_schema.assertValid(etree.fromstring(cap.CapabilitiesOut.encode()))
print('Capabilities validate against official obj_capServer.xsd')
query = '<wells xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1"><well uid=""><name/></well></wells>'
response = client.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=query,
                                           OptionsIn='returnElements=all', CapabilitiesIn='')
print('GetFromStore:', response)
root = etree.fromstring(response.XMLout.encode())
names = root.xpath('//*[local-name()="well"]/*[local-name()="name"]/text()')
for expected in ('Synthetic WITSML Well', 'Synthetic Second Well', 'Synthetic Multi Interval Well'):
    assert names.count(expected) == 1, (expected, names)
empty_query = '<wells xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1"><well uid="well-does-not-exist"><name/></well></wells>'
empty = client.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=empty_query,
                                        OptionsIn='returnElements=all', CapabilitiesIn='')
assert etree.fromstring(empty.XMLout.encode()).xpath('count(//*[local-name()="well"])') == 0
schema = etree.XMLSchema(etree.parse(os.environ['WITSML_DEV_WELL_XSD']))
schema.assertValid(root)
print('Well XML validates against official obj_well.xsd')
uid = root.xpath('//*[local-name()="well"][*[local-name()="name" and text()="Synthetic WITSML Well"]]/@uid')[0]
second_uid = root.xpath('//*[local-name()="well"][*[local-name()="name" and text()="Synthetic Second Well"]]/@uid')[0]
multi_uid = root.xpath('//*[local-name()="well"][*[local-name()="name" and text()="Synthetic Multi Interval Well"]]/@uid')[0]
bore_query = ('<wellbores xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
              '<wellbore uidWell="' + uid + '" uid=""><nameWell/><name/></wellbore></wellbores>')
bore = client.service.WMLS_GetFromStore(WMLtypeIn='wellbore', QueryIn=bore_query,
                                       OptionsIn='returnElements=all', CapabilitiesIn='')
bore_root = etree.fromstring(bore.XMLout.encode())
assert bore_root.xpath('count(//*[local-name()="wellbore"])') == 1
bore_schema = etree.XMLSchema(etree.parse(os.environ['WITSML_DEV_WELLBORE_XSD']))
bore_schema.assertValid(bore_root)
print('Wellbore XML validates against official obj_wellbore.xsd')
log_query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
             '<log uidWell="' + uid + '" uidWellbore="synthetic-bore" uid="synthetic-log">'
             '<startDateTimeIndex>2026-01-01T00:00:00Z</startDateTimeIndex>'
             '<endDateTimeIndex>2026-01-01T00:00:02Z</endDateTimeIndex><logData/></log></logs>')
log = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=log_query,
                                      OptionsIn='returnElements=all', CapabilitiesIn='')
log_root = etree.fromstring(log.XMLout.encode())
print('Log XML:', log.XMLout)
log_schema = etree.XMLSchema(etree.parse(os.environ['WITSML_DEV_LOG_XSD']))
log_schema.assertValid(log_root)
discovery_query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
                   '<log uidWell="' + uid + '" uidWellbore="synthetic-bore" uid=""><name/></log></logs>')
discovery = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=discovery_query,
                                            OptionsIn='returnElements=header-only', CapabilitiesIn='')
discovery_root = etree.fromstring(discovery.XMLout.encode()); log_schema.assertValid(discovery_root)
assert 'synthetic-log' in discovery_root.xpath('//*[local-name()="log"]/@uid')
samples = log_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert len(samples) == 2 and samples[0].endswith(',12.5') and samples[1].endswith(',')
second_query = log_query.replace(uid, second_uid).replace('00:00:00Z', '00:00:02Z')
second_log = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=second_query,
                                             OptionsIn='returnElements=all', CapabilitiesIn='')
second_root = etree.fromstring(second_log.XMLout.encode()); log_schema.assertValid(second_root)
second_samples = second_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert len(second_samples) == 1 and second_samples[0].endswith(',140.0')
assert second_root.xpath('//*[local-name()="logCurveInfo"][*[local-name()="mnemonic" and text()="HKLD"]]/*[local-name()="unit"]/text()') == ['kN']
multi_query = log_query.replace(uid, multi_uid).replace('00:00:02Z</endDateTimeIndex>', '00:00:06Z</endDateTimeIndex>')
multi = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=multi_query,
                                         OptionsIn='returnElements=all', CapabilitiesIn='')
multi_root = etree.fromstring(multi.XMLout.encode()); log_schema.assertValid(multi_root)
multi_rows = multi_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert [r.split('T')[1][:8] for r in multi_rows] == ['00:00:00', '00:00:01', '00:00:04', '00:00:05']
pages, next_start = [], '2026-01-01T00:00:00Z'
for _ in range(4):
    page_query = multi_query.replace('2026-01-01T00:00:00Z</startDateTimeIndex>', next_start + '</startDateTimeIndex>')
    part = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=page_query,
                                             OptionsIn='returnElements=all;maxReturnNodes=2', CapabilitiesIn='')
    part_root = etree.fromstring(part.XMLout.encode()); log_schema.assertValid(part_root)
    part_rows = part_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
    pages.extend(part_rows)
    if part.Result != 2:
        break
    next_start = part_rows[-1].split(',')[0]
else:
    raise AssertionError('Pagination did not finish')
assert list(dict.fromkeys(pages)) == multi_rows
header = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=log_query,
                                         OptionsIn='returnElements=header-only', CapabilitiesIn='')
header_root = etree.fromstring(header.XMLout.encode()); log_schema.assertValid(header_root)
assert not header_root.xpath('//*[local-name()="logData"]')
too_large = second_query.replace('00:00:02Z</endDateTimeIndex>', '00:02:00Z</endDateTimeIndex>')
page1 = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=too_large,
                                        OptionsIn='returnElements=all;maxReturnNodes=100', CapabilitiesIn='')
assert page1.Result == 2
page1_root = etree.fromstring(page1.XMLout.encode()); log_schema.assertValid(page1_root)
page1_rows = page1_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert len(page1_rows) == 100
last_time = page1_rows[-1].split(',')[0]
page2_query = too_large.replace('2026-01-01T00:00:02Z</startDateTimeIndex>', last_time + '</startDateTimeIndex>')
page2 = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=page2_query,
                                        OptionsIn='returnElements=all;maxReturnNodes=100', CapabilitiesIn='')
assert page2.Result == 1
page2_root = etree.fromstring(page2.XMLout.encode()); log_schema.assertValid(page2_root)
page2_rows = page2_root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert page2_rows[0] == page1_rows[-1]
assert len({r.split(',')[0] for r in page1_rows + page2_rows}) == 102
invalid_limit = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=too_large,
                                                OptionsIn='returnElements=all;maxReturnNodes=0', CapabilitiesIn='')
assert invalid_limit.Result == -402
missing_query = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn='', OptionsIn='', CapabilitiesIn='')
assert missing_query.Result == -408
bad_xml = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn='<logs', OptionsIn='', CapabilitiesIn='')
assert bad_xml.Result == -410
unsupported = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=log_query,
                                              OptionsIn='returnElements=data-only', CapabilitiesIn='')
assert unsupported.Result == -1001
assert session.post(url, data=b'<not-soap/>', timeout=5).status_code == 400
print('Header-only, well boundary and 102 timestamps across two bounded pages passed')
print('Log XML validates; sample values and missing-value gap preserved')
denied = client.service.WMLS_AddToStore(WMLtypeIn='well', XMLin='', OptionsIn='', CapabilitiesIn='')
print('AddToStore:', denied)
assert denied.Result < 0
assert client.service.WMLS_UpdateInStore(WMLtypeIn='well', XMLin='', OptionsIn='', CapabilitiesIn='').Result < 0
assert client.service.WMLS_DeleteFromStore(WMLtypeIn='well', QueryIn='', OptionsIn='', CapabilitiesIn='').Result < 0
print('Unauthorized requests, UID filtering and three modification rejections passed')

def scoped_client(user):
    scoped = requests.Session()
    scoped.auth = HTTPBasicAuth(user, 'isolated-development-only')
    return Client(url + '?wsdl', transport=Transport(session=scoped, timeout=10))

a, b = scoped_client('client-a'), scoped_client('client-b')
a_wells = a.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
b_wells = b.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
a_uids = set(etree.fromstring(a_wells.XMLout.encode()).xpath('//*[local-name()="well"]/@uid'))
b_uids = set(etree.fromstring(b_wells.XMLout.encode()).xpath('//*[local-name()="well"]/@uid'))
assert uid in a_uids and second_uid not in a_uids
assert second_uid in b_uids and uid not in b_uids
assert a.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=second_query, OptionsIn='returnElements=all', CapabilitiesIn='').Result == -414
assert b.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=log_query, OptionsIn='returnElements=all', CapabilitiesIn='').Result == -414
assert requests.get(url + '?wsdl', auth=HTTPBasicAuth('revoked-client', 'isolated-development-only'), timeout=5).status_code == 401
print('Client rig isolation, direct UID denial, and revoked credentials passed')
