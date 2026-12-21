"""Verify the labelled browser fixture through a separate Zeep SOAP client."""
import requests
from lxml import etree
from zeep import Client
from zeep.transports import Transport

session = requests.Session()
session.auth = ('testclient', 'isolated-development-only')
client = Client('http://127.0.0.1:18081/witsml?wsdl', transport=Transport(session=session, timeout=5))

def rows(well):
    query = ('<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">'
             f'<log uidWell="well-{well}" uidWellbore="browser-bore" uid="browser-log">'
             '<startDateTimeIndex>2019-01-01T00:00:00Z</startDateTimeIndex>'
             '<endDateTimeIndex>2019-01-01T00:00:03Z</endDateTimeIndex><logData/></log></logs>')
    response = client.service.WMLS_GetFromStore(WMLtypeIn='log', QueryIn=query, OptionsIn='returnElements=all', CapabilitiesIn='')
    assert response.Result == 1, response
    return etree.fromstring(response.XMLout.encode()).xpath('//*[local-name()="logData"]/*[local-name()="data"]/text()')

first, second = rows(22), rows(23)
assert [float(x.split(',')[1]) for x in first] == [10]
assert [float(x.split(',')[1]) for x in second] == [20, 30]
assert '00:00:01' not in first[0] and '00:00:01' in second[0]
print('Synthetic boundary SOAP reads: first well [10], later well [20, 30]; boundary 20 only in later well')
