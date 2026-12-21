"""Bounded synthetic-development WITSML log XML, not a production service."""
from contextlib import nullcontext
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from lxml import etree
from sqlalchemy import text
from services.witsml_history import read_assigned_page
from services.witsml_publishing import ChannelMapping, PublishedLog, utc_timestamp
from services.witsml_profiles import RigCurve, RigProfile, RigWellBinding, validate_catalog

WITS = 'http://www.witsml.org/schemas/1series'
MAX_ROWS = 100


class WitsmlQueryError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def child(parent, name, value, **attrs):
    node = etree.SubElement(parent, '{%s}%s' % (WITS, name), **attrs)
    node.text = str(value)
    return node


def log_xml(engine, selector, options):
    parsed = {}
    for entry in filter(None, (part.strip() for part in options.split(';'))):
        key, sep, value = entry.partition('=')
        if not sep or key not in ('returnElements', 'maxReturnNodes') or key in parsed:
            raise ValueError('Unsupported log query option')
        parsed[key] = value
    mode = parsed.get('returnElements', 'all')
    if mode not in ('all', 'header-only'):
        raise ValueError('Unsupported returnElements option')
    raw_limit = parsed.get('maxReturnNodes', str(MAX_ROWS))
    if not raw_limit.isdigit() or int(raw_limit) < 1:
        raise WitsmlQueryError(-402, 'maxReturnNodes must be a positive integer')
    limit = min(int(raw_limit), MAX_ROWS)
    if set(selector.attrib) - {'uidWell', 'uidWellbore', 'uid'}:
        raise ValueError('Unsupported log selector')
    well_uid, bore_uid, log_uid = (selector.get(k, '') for k in ('uidWell', 'uidWellbore', 'uid'))
    if not well_uid or not bore_uid:
        raise ValueError('A well and wellbore UID are required')
    if not well_uid.startswith('well-') or not well_uid[5:].isdigit():
        raise ValueError('Invalid well UID')
    allowed = {'nameWell', 'nameWellbore', 'name', 'startDateTimeIndex', 'endDateTimeIndex', 'logCurveInfo', 'logData'}
    if any(etree.QName(n).localname not in allowed for n in selector):
        raise ValueError('Unsupported log query field')
    if any((n.text or '').strip() for n in selector if etree.QName(n).localname not in ('startDateTimeIndex', 'endDateTimeIndex')):
        raise ValueError('Non-empty log name filters are not supported')
    start_text = selector.findtext('{%s}startDateTimeIndex' % WITS)
    end_text = selector.findtext('{%s}endDateTimeIndex' % WITS)
    if bool(start_text) != bool(end_text):
        raise ValueError('Both time bounds are required')
    # Row locks protect assignment boundaries against concurrent changeover while
    # historian reads use the same transaction.
    conn = engine.connect()
    transaction = conn.begin()
    try:
        records = conn.execute(text('''SELECT a.id,a.device_name,a.well_id,a.wellbore_uid,a.starts_at,a.ends_at,
            w.name,w.status,r.id AS rig_id,r.name AS rig_name,r.rig_type,b.name AS bore_name,
            l.uid AS log_uid,l.name AS log_name FROM witsml_well_assignments a
            JOIN wells w ON w.id=a.well_id JOIN witsml_dev_well_rigs wr ON wr.well_id=w.id
            JOIN witsml_dev_rigs r ON r.id=wr.rig_id
            JOIN witsml_dev_wellbores b ON b.well_id=w.id AND b.uid=a.wellbore_uid
            JOIN witsml_dev_logs l ON l.well_id=w.id AND l.wellbore_uid=b.uid
            WHERE a.well_id=:well_id AND a.wellbore_uid=:bore AND (:log_uid='' OR l.uid=:log_uid)
              AND EXISTS (SELECT 1 FROM witsml_dev_curves c WHERE c.well_id=l.well_id
                AND c.wellbore_uid=l.wellbore_uid AND c.log_uid=l.uid
                AND c.enabled AND c.verified AND c.evidence <> '' AND c.historian_unit=c.output_unit)
            ORDER BY a.starts_at FOR SHARE OF a,w'''),
            {'well_id': int(well_uid[5:]), 'bore': bore_uid, 'log_uid': log_uid}).mappings().all()
        # Only the disposable development database may inject a bounded delay for lock tests.
        delay = os.getenv('WITSML_DEV_TEST_READ_DELAY_MS', '0')
        if delay != '0':
            if engine.url.render_as_string(hide_password=False) != 'postgresql://witsmltest@127.0.0.1:25432/postgres' or not delay.isdigit() or int(delay) > 2000:
                raise RuntimeError('Invalid isolated read-delay configuration')
            conn.execute(text('SELECT pg_sleep(:seconds)'), {'seconds': int(delay) / 1000})
        if not log_uid and mode == 'header-only':
            grouped = {}
            for record in records:
                grouped.setdefault(record['log_uid'], []).append(record)
            root = etree.Element('{%s}logs' % WITS, nsmap={None: WITS}, version='1.4.1.1')
            for uid in sorted(grouped)[:limit]:
                xml, _ = _build_logs(conn, grouped[uid], well_uid, bore_uid, uid, start_text, end_text, mode, limit)
                root.extend(etree.fromstring(xml.encode()))
            return etree.tostring(root, encoding='unicode'), (2 if len(grouped) > limit else 1)
        return _build_logs(conn, records, well_uid, bore_uid, log_uid, start_text, end_text, mode, limit)
    finally:
        transaction.rollback()
        conn.close()


def _build_logs(conn, records, well_uid, bore_uid, log_uid, start_text, end_text, mode, limit):
    root = etree.Element('{%s}logs' % WITS, nsmap={None: WITS}, version='1.4.1.1')
    if not records:
        return etree.tostring(root, encoding='unicode'), 1
    first = records[0]
    bore_name, uid = first['bore_name'], first['log_uid']
    if any(record['log_uid'] != uid for record in records):
        raise ValueError('Queries selecting multiple logs are not yet supported')
    profile = RigProfile(first['rig_id'], first['rig_name'], first['rig_type'])
    curve_records = conn.execute(text('''SELECT * FROM witsml_dev_curves
        WHERE well_id=:well AND wellbore_uid=:bore AND log_uid=:log ORDER BY mnemonic'''),
        {'well': first['well_id'], 'bore': bore_uid, 'log': uid}).mappings().all()
    curves = tuple(RigCurve(profile.rig_id, c['source'], c['mnemonic'], c['source_unit'],
                            c['acquisition_conversion'], c['historian_unit'], c['output_unit'],
                            c['enabled'], c['verified'], c['evidence']) for c in curve_records)
    channels = tuple(ChannelMapping(c.source_field, c.mnemonic, c.output_unit, True)
                     for c in curves if c.enabled and c.verified)
    published = PublishedLog(well_uid, bore_uid, uid, channels)
    intervals = []
    for record in records:
        binding = RigWellBinding(profile.rig_id, well_uid, bore_uid, record['device_name'])
        validate_catalog((profile,), (binding,))
        start_at = utc_timestamp(record['starts_at'])
        end_at = record['ends_at']
        if end_at is None:
            if record['status'] != 'active':
                raise ValueError('Open assignment belongs to a non-active well')
            end_at = datetime.now(timezone.utc)
        end_at = utc_timestamp(end_at)
        if intervals and start_at < intervals[-1][2]:
            raise ValueError('Overlapping log assignments cannot be published')
        intervals.append((record, start_at, end_at))
    rows = []
    partial = False
    if start_text and mode != 'header-only':
        start, end = utc_timestamp(start_text), utc_timestamp(end_text)
        if end < start:
            raise ValueError('End must not precede start')
        for record, start_at, end_at in intervals:
            lo, hi = max(start, start_at), min(end, end_at)
            if hi < lo or lo >= end_at:
                continue
            values = dict(record); values['ends_at'] = end_at
            assignment = SimpleNamespace(**values)
            class BoundEngine:
                def connect(self):
                    return nullcontext(conn)
            result = read_assigned_page(BoundEngine(), assignment, record['well_id'], bore_uid, published,
                                        lo, hi, limit=max(1, limit - len(rows)))
            if len(rows) == limit and result['rows']:
                partial = True
                break
            rows.extend(result['rows'])
            if result['next_after'] is not None:
                partial = True
                break
    node = etree.SubElement(root, '{%s}log' % WITS, uidWell=well_uid, uidWellbore=bore_uid, uid=uid)
    child(node, 'nameWell', first['name']); child(node, 'nameWellbore', bore_name)
    child(node, 'name', first['log_name']); child(node, 'indexType', 'date time')
    if rows:
        child(node, 'startDateTimeIndex', rows[0][0].isoformat())
        child(node, 'endDateTimeIndex', rows[-1][0].isoformat())
    child(node, 'indexCurve', 'TIME')
    for mnemonic, unit, dtype in [('TIME', 's', 'date time')] + [(c.mnemonic, c.unit, 'double') for c in channels]:
        curve = etree.SubElement(node, '{%s}logCurveInfo' % WITS, uid=mnemonic)
        child(curve, 'mnemonic', mnemonic); child(curve, 'unit', unit); child(curve, 'typeLogData', dtype)
    if rows:
        data = etree.SubElement(node, '{%s}logData' % WITS)
        child(data, 'mnemonicList', ','.join(['TIME'] + [c.mnemonic for c in channels]))
        child(data, 'unitList', ','.join(['s'] + [c.unit for c in channels]))
        for timestamp, values in rows:
            child(data, 'data', ','.join([timestamp.isoformat()] + [str(values[c.mnemonic]) if values[c.mnemonic] is not None else '' for c in channels]))
    return etree.tostring(root, encoding='unicode'), (2 if partial else 1)
