"""Separate Zeep process: read the disposable log created via the browser."""
import os
import requests
from lxml import etree
from requests.auth import HTTPBasicAuth
from zeep import Client
from zeep.transports import Transport

session = requests.Session()
session.auth = HTTPBasicAuth('client-a', 'isolated-development-only')
client = Client('http://127.0.0.1:18081/witsml?wsdl', transport=Transport(session=session, timeout=10))
query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
         '<log uidWell="well-5" uidWellbore="synthetic-bore" uid="ui-browser-log">'
         '<startDateTimeIndex>2026-01-01T00:00:00Z</startDateTimeIndex>'
         '<endDateTimeIndex>2026-01-01T00:00:02Z</endDateTimeIndex><logData/></log></logs>')
result = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
assert result.Result == 1, result
root = etree.fromstring(result.XMLout.encode())
etree.XMLSchema(etree.parse(os.environ['WITSML_DEV_LOG_XSD'])).assertValid(root)
data = root.xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')
assert data and data[0].endswith(',12.5'), data
print('Browser-created synthetic log returned through Zeep and validated against the official log schema:', data)
other = requests.Session()
other.auth = HTTPBasicAuth('client-b', 'isolated-development-only')
other_client = Client('http://127.0.0.1:18081/witsml?wsdl', transport=Transport(session=other, timeout=10))
denied = other_client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
assert denied.Result == -414 and not denied.XMLout, denied
print('Direct cross-rig log request rejected')
