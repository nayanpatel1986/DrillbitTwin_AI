"""Verify the browser-removed rig grant with an independent SOAP client."""
from lxml import etree
import requests
from zeep import Client
from zeep.transports import Transport

session = requests.Session()
session.auth = ('browser-rotation-test', 'synthetic-new-password-2026')
client = Client('http://127.0.0.1:18081/witsml?wsdl', transport=Transport(session=session, timeout=5))
query = '<wells xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1"><well uid=""><name/></well></wells>'
response = client.service.WMLS_GetFromStore(WMLtypeIn='well', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
assert response.Result == 1 and not etree.fromstring(response.XMLout.encode()).xpath('//*[local-name()="well"]')
query = '<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1"><log uidWell="well-5" uidWellbore="synthetic-bore" uid="synthetic-log"><name/></log></logs>'
response = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query, OptionsIn='returnElements=header-only', CapabilitiesIn='')
assert response.Result == -414 and not response.XMLout
print('Browser-removed rig grant: discovery empty, direct log UID denied')
