"""Local-only experimental WITSML 1.4.1.1 read-only SOAP transport.

Not registered in the production application. Not a complete WITSML server.
"""
import json
import logging
import os
import time
import hmac
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from lxml import etree
from sqlalchemy import create_engine, text
from services.witsml_dev_logs import WitsmlQueryError, log_xml
from services.witsml_dev_access import authenticate, allowed_wells

SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
MSG = 'http://www.witsml.org/message/120'
WITS = 'http://www.witsml.org/schemas/1series'
WSDL = 'http://schemas.xmlsoap.org/wsdl/'
WSDL_SOAP = 'http://schemas.xmlsoap.org/wsdl/soap/'
DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'

if os.getenv('WITSML_DEV_DATABASE_URL') != DEV_DB:
    raise RuntimeError('Development server requires the isolated localhost database')
official_wsdl = Path(os.environ['WITSML_DEV_WSDL']).read_bytes()
endpoint = os.getenv('WITSML_DEV_PUBLIC_ENDPOINT', 'http://127.0.0.1:18081/witsml')
parsed_endpoint = urlsplit(endpoint)
if (parsed_endpoint.scheme not in ('http', 'https') or not parsed_endpoint.hostname or
        parsed_endpoint.username or parsed_endpoint.password or parsed_endpoint.query or parsed_endpoint.fragment or
        not parsed_endpoint.path.startswith('/') or
        (parsed_endpoint.scheme != 'https' and parsed_endpoint.hostname not in ('127.0.0.1', 'localhost', '::1'))):
    raise RuntimeError('WITSML_DEV_PUBLIC_ENDPOINT must be an HTTPS URL without credentials, query or fragment (HTTP only allowed on loopback)')
# Explicit configuration is authoritative; forwarded host/proto headers are never used.
engine = create_engine(DEV_DB, pool_size=2, max_overflow=0)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
if os.getenv('DATABASE_URL') == DEV_DB:
    from services.witsml_dev_admin import router as admin_router
    app.include_router(admin_router)
access_logger = logging.getLogger('witsml.development.access')


@app.get('/internal/health')
def health(request: Request):
    expected = os.getenv('WITSML_DEV_HEALTH_TOKEN', '')
    supplied = request.headers.get('x-witsml-health', '')
    if not expected or not hmac.compare_digest(expected, supplied):
        return Response(status_code=404)
    return {'service': 'witsml-dev-soap', 'ready': True}


@app.middleware('http')
async def audit_request(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    access_logger.warning('client=%r peer=%r method=%s path=%s status=%s duration_ms=%d',
                          getattr(request.state, 'client_id', None),
                          request.client.host if request.client else None,
                          request.method, request.url.path, response.status_code,
                          int((time.monotonic() - started) * 1000))
    if request.url.path == '/witsml':
        with engine.begin() as conn:
            conn.execute(text('''INSERT INTO witsml_dev_access_audit
                (client_id,peer,method,path,http_status,operation,wml_type,result_code,sample_count)
                VALUES (:client,:peer,:method,:path,:status,:operation,:wml_type,:result,:samples)'''),
                {'client': getattr(request.state, 'client_id', None),
                 'peer': request.client.host if request.client else None,
                 'method': request.method, 'path': request.url.path, 'status': response.status_code,
                 'operation': getattr(request.state, 'operation', None),
                 'wml_type': getattr(request.state, 'wml_type', None),
                 'result': getattr(request.state, 'result_code', None),
                 'samples': getattr(request.state, 'sample_count', 0)})
    return response


def soap_response(operation, fields):
    env = etree.Element('{%s}Envelope' % SOAP, nsmap={'soap': SOAP, 'w': MSG})
    body = etree.SubElement(env, '{%s}Body' % SOAP)
    node = etree.SubElement(body, '{%s}%sResponse' % (MSG, operation))
    for name, value in fields:
        etree.SubElement(node, name).text = str(value)
    return etree.tostring(env, xml_declaration=True, encoding='utf-8')


@app.api_route('/witsml', methods=['GET', 'POST'])
async def witsml(request: Request):
    client = authenticate(engine, request.headers.get('authorization', ''))
    if not client:
        request.state.operation = 'authentication'
        request.state.result_code = 'HTTP 401'
        return Response(status_code=401, headers={'WWW-Authenticate': 'Basic realm="WITSML development"'})
    request.state.client_id = client
    if request.method == 'GET':
        if 'wsdl' not in request.query_params:
            return Response(status_code=404)
        wsdl = etree.fromstring(official_wsdl, etree.XMLParser(resolve_entities=False, no_network=True))
        for address in wsdl.xpath('//soap:address', namespaces={'soap': WSDL_SOAP}):
            address.set('location', endpoint)
        request.state.operation = 'WSDL'
        request.state.result_code = 'HTTP 200'
        return Response(etree.tostring(wsdl, xml_declaration=True, encoding='utf-8'), media_type='text/xml')
    raw = await request.body()
    if len(raw) > 65536:
        return Response(status_code=413)
    op = None
    permitted_wells = allowed_wells(engine, client)
    try:
        root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
        nodes = root.xpath('/s:Envelope/s:Body/*', namespaces={'s': SOAP})
        if len(nodes) != 1 or etree.QName(nodes[0]).namespace != MSG:
            raise ValueError('Invalid SOAP operation')
        node = nodes[0]
        op = etree.QName(node).localname
        request.state.operation = op[:64]
        args = {etree.QName(c).localname: c.text or '' for c in node}
        if op == 'WMLS_GetFromStore':
            request.state.wml_type = args.get('WMLtypeIn', '')[:32]
        if op == 'WMLS_GetVersion':
            fields = [('Result', '1.4.1.1')]
        elif op == 'WMLS_GetCap':
            cap = '<capServers xmlns="http://www.witsml.org/api/141" version="1.4.1"><capServer apiVers="1.4.1"><description>Experimental read-only well, wellbore and bounded time-log reads</description><changeDetectionPeriod>0</changeDetectionPeriod><function name="WMLS_GetVersion"/><function name="WMLS_GetCap"/><function name="WMLS_GetFromStore"><dataObject>well</dataObject><dataObject>wellbore</dataObject><dataObject maxDataNodes="100">log</dataObject></function></capServer></capServers>'
            fields = [('Result', '1'), ('CapabilitiesOut', cap), ('SuppMsgOut', '')]
        elif op == 'WMLS_GetFromStore':
            if not args.get('WMLtypeIn'):
                raise WitsmlQueryError(-407, 'WMLtypeIn must not be empty')
            if not args.get('QueryIn'):
                raise WitsmlQueryError(-408, 'QueryIn must not be empty')
            if args.get('WMLtypeIn') == 'log':
                query = etree.fromstring(args.get('QueryIn', '').encode(), etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
                if query.tag != '{%s}logs' % WITS or query.get('version') != '1.4.1.1' or len(query) != 1 or query[0].tag != '{%s}log' % WITS:
                    raise ValueError('Invalid log query')
                well_uid = query[0].get('uidWell', '')
                if not well_uid.startswith('well-') or not well_uid[5:].isdigit() or int(well_uid[5:]) not in permitted_wells:
                    raise WitsmlQueryError(-414, 'Access denied')
                xml, result = log_xml(engine, query[0], args.get('OptionsIn', ''))
                request.state.sample_count = len(etree.fromstring(xml.encode()).xpath(
                    '//*[local-name()="logData"]/*[local-name()="data"]'))
                fields = [('Result', result), ('XMLout', xml), ('SuppMsgOut', '')]
            elif args.get('WMLtypeIn') == 'wellbore':
                query = etree.fromstring(args.get('QueryIn', '').encode(), etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
                if query.tag != '{%s}wellbores' % WITS or query.get('version') != '1.4.1.1':
                    raise ValueError('Invalid wellbore query')
                selectors = list(query)
                if len(selectors) != 1 or selectors[0].tag != '{%s}wellbore' % WITS:
                    raise ValueError('Expected one wellbore selector')
                selector = selectors[0]
                if set(selector.attrib) - {'uid', 'uidWell'} or any(
                    etree.QName(child).localname not in ('name', 'nameWell') or (child.text or '').strip()
                    for child in selector
                ):
                    raise ValueError('Unsupported wellbore selector')
                bores = etree.Element('{%s}wellbores' % WITS, nsmap={None: WITS}, version='1.4.1.1')
                with engine.connect() as conn:
                    records = conn.execute(text('SELECT DISTINCT w.id,w.name,b.uid AS wellbore_uid,b.name AS bore_name FROM wells w JOIN witsml_well_assignments a ON a.well_id=w.id JOIN witsml_dev_wellbores b ON b.well_id=w.id AND b.uid=a.wellbore_uid ORDER BY w.id,b.uid LIMIT 100')).mappings().all()
                for row in records:
                    if row['id'] not in permitted_wells:
                        continue
                    well_uid = 'well-' + str(row['id'])
                    if selector.get('uidWell') and selector.get('uidWell') != well_uid:
                        continue
                    if selector.get('uid') and selector.get('uid') != row['wellbore_uid']:
                        continue
                    name = row['bore_name']
                    if not isinstance(name, str) or not name.strip():
                        continue
                    bore = etree.SubElement(bores, '{%s}wellbore' % WITS, uidWell=well_uid, uid=row['wellbore_uid'])
                    etree.SubElement(bore, '{%s}nameWell' % WITS).text = row['name']
                    etree.SubElement(bore, '{%s}name' % WITS).text = name
                fields = [('Result', '1'), ('XMLout', etree.tostring(bores, encoding='unicode')), ('SuppMsgOut', '')]
            elif args.get('WMLtypeIn') != 'well':
                fields = [('Result', '-1'), ('XMLout', ''), ('SuppMsgOut', 'Only well and wellbore discovery are supported')]
            else:
                query = etree.fromstring(args.get('QueryIn', '').encode(), etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
                if query.tag != '{%s}wells' % WITS or query.get('version') != '1.4.1.1':
                    raise ValueError('Invalid well query')
                selectors = list(query)
                if len(selectors) != 1 or selectors[0].tag != '{%s}well' % WITS:
                    raise ValueError('Expected one well selector')
                selector = selectors[0]
                if any(etree.QName(child).localname != 'name' or (child.text or '').strip() for child in selector):
                    raise ValueError('Only UID selection and empty name projection are supported')
                uid = selector.get('uid', '')
                if set(selector.attrib) - {'uid'}:
                    raise ValueError('Unsupported well selector')
                wells = etree.Element('{%s}wells' % WITS, nsmap={None: WITS}, version='1.4.1.1')
                with engine.connect() as conn:
                    records = conn.execute(text('SELECT DISTINCT w.id,w.name,s.timezone FROM wells w JOIN witsml_well_assignments a ON a.well_id=w.id JOIN witsml_dev_well_settings s ON s.well_id=w.id ORDER BY w.id LIMIT 100')).mappings().all()
                for row in records:
                    if row['id'] not in permitted_wells:
                        continue
                    if uid and uid != 'well-' + str(row['id']):
                        continue
                    zone = row['timezone']
                    if not zone:
                        continue
                    child = etree.SubElement(wells, '{%s}well' % WITS, uid='well-' + str(row['id']))
                    etree.SubElement(child, '{%s}name' % WITS).text = row['name']
                    etree.SubElement(child, '{%s}timeZone' % WITS).text = zone
                fields = [('Result', '1'), ('XMLout', etree.tostring(wells, encoding='unicode')), ('SuppMsgOut', '')]
        elif op in ('WMLS_AddToStore', 'WMLS_UpdateInStore', 'WMLS_DeleteFromStore'):
            fields = [('Result', '-414'), ('SuppMsgOut', 'Read-only service')]
        else:
            raise ValueError('Unsupported SOAP operation')
        request.state.result_code = str(dict(fields).get('Result', ''))[:32]
        return Response(soap_response(op, fields), media_type='text/xml')
    except WitsmlQueryError as exc:
        request.state.result_code = str(exc.code)
        return Response(soap_response('WMLS_GetFromStore', [('Result', exc.code), ('XMLout', ''), ('SuppMsgOut', str(exc))]), media_type='text/xml')
    except etree.XMLSyntaxError:
        if op == 'WMLS_GetFromStore':
            request.state.result_code = '-410'
            return Response(soap_response(op, [('Result', -410), ('XMLout', ''), ('SuppMsgOut', 'Invalid query XML')]), media_type='text/xml')
        return Response(status_code=400)
    except (ValueError, json.JSONDecodeError):
        if op == 'WMLS_GetFromStore':
            # -1001 is an explicitly proprietary error for unsupported development features.
            request.state.result_code = '-1001'
            return Response(soap_response(op, [('Result', -1001), ('XMLout', ''), ('SuppMsgOut', 'Unsupported or invalid development query')]), media_type='text/xml')
        return Response(status_code=400)
