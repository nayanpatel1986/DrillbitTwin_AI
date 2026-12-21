"""Schema-validated object building blocks for the isolated ETP experiment.

No objects are exposed over ETP by this module. Callers must supply trusted,
persisted identifiers and metadata; in particular it never invents channels.
"""
from datetime import datetime, timezone
from uuid import UUID
from copy import deepcopy

from lxml import etree

WITS = 'http://www.energistics.org/energyml/data/witsmlv2'
EML = 'http://www.energistics.org/energyml/data/commonv2'


def _child(parent, namespace, name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name} must be supplied')
    element = etree.SubElement(parent, f'{{{namespace}}}{name}')
    element.text = value
    return element


def _uuid(value):
    return str(UUID(str(value)))


def _object(kind, uid, title, originator, created, active_status):
    if not isinstance(created, datetime) or created.tzinfo is None or created.utcoffset() is None:
        raise ValueError('Creation must be an explicitly supplied timezone-aware timestamp')
    node = etree.Element(f'{{{WITS}}}{kind}', nsmap={'witsml': WITS, 'eml': EML},
                         uuid=_uuid(uid), schemaVersion='2.1')
    citation = etree.SubElement(node, f'{{{EML}}}Citation')
    _child(citation, EML, 'Title', title)
    _child(citation, EML, 'Originator', originator)
    _child(citation, EML, 'Creation', created.astimezone(timezone.utc).isoformat())
    _child(citation, EML, 'Format', 'Drillbit Twin isolated WITSML development')
    _child(node, EML, 'ActiveStatus', active_status)
    return node


def _reference(parent, name, uid, kind, title):
    ref = etree.SubElement(parent, f'{{{WITS}}}{name}')
    _child(ref, EML, 'Uuid', _uuid(uid))
    _child(ref, EML, 'QualifiedType', f'witsml21.{kind}')
    _child(ref, EML, 'Title', title)


def _explicit_reference(parent, name, reference):
    if not isinstance(reference, dict) or set(reference) != {'uuid', 'qualified_type', 'title'}:
        raise ValueError(f'{name} needs an explicit UUID, qualified type and title')
    ref = etree.SubElement(parent, f'{{{WITS}}}{name}')
    _child(ref, EML, 'Uuid', _uuid(reference['uuid']))
    _child(ref, EML, 'QualifiedType', reference['qualified_type'])
    _child(ref, EML, 'Title', reference['title'])


def wellbore(uid, title, originator, created, active_status, well_uid, well_title):
    node = _object('Wellbore', uid, title, originator, created, active_status)
    _reference(node, 'Well', well_uid, 'Well', well_title)
    return node


def well(uid, title, originator, created, active_status):
    return _object('Well', uid, title, originator, created, active_status)


def _append_objects(parent, children, expected):
    seen = set()
    for child in children:
        if child.tag != f'{{{WITS}}}{expected}':
            raise ValueError(f'Expected {expected} object')
        uid = _uuid(child.get('uuid'))
        if uid in seen:
            raise ValueError(f'Duplicate {expected} UUID')
        seen.add(uid)
        parent.append(deepcopy(child))


def log(uid, title, originator, created, active_status, bore_uid, bore_title, channel_sets=()):
    node = _object('Log', uid, title, originator, created, active_status)
    channel_sets = tuple(channel_sets)
    for channel_set_node in channel_sets:
        parent_uuid = channel_set_node.findtext(f'{{{WITS}}}Wellbore/{{{EML}}}Uuid')
        if not parent_uuid or _uuid(parent_uuid) != _uuid(bore_uid):
            raise ValueError('ChannelSet must reference the Log Wellbore')
    _append_objects(node, channel_sets, 'ChannelSet')
    _reference(node, 'Wellbore', bore_uid, 'Wellbore', bore_title)
    return node


def channel_set(uid, title, originator, created, active_status, bore_uid, bore_title, channels=()):
    node = _object('ChannelSet', uid, title, originator, created, active_status)
    channels = tuple(channels)
    for channel_node in channels:
        parent_uuid = channel_node.findtext(f'{{{WITS}}}Wellbore/{{{EML}}}Uuid')
        if parent_uuid and _uuid(parent_uuid) != _uuid(bore_uid):
            raise ValueError('Channel must reference the ChannelSet Wellbore')
    _append_objects(node, channels, 'Channel')
    _reference(node, 'Wellbore', bore_uid, 'Wellbore', bore_title)
    return node


def channel(uid, title, originator, created, active_status, mnemonic, global_mnemonic,
            data_kind, unit, property_kind, logging_company, index, bore_uid=None, bore_title=None):
    """Build a Channel only when all schema-required metadata is supplied."""
    node = _object('Channel', uid, title, originator, created, active_status)
    for name, value in (('Mnemonic', mnemonic), ('GlobalMnemonic', global_mnemonic),
                        ('DataKind', data_kind), ('Uom', unit)):
        _child(node, WITS, name, value)
    _explicit_reference(node, 'ChannelPropertyKind', property_kind)
    _explicit_reference(node, 'LoggingCompany', logging_company)
    if not isinstance(index, dict) or set(index) != {'kind', 'unit', 'direction', 'mnemonic'}:
        raise ValueError('Index needs explicit kind, unit, direction and mnemonic')
    index_node = etree.SubElement(node, f'{{{WITS}}}Index')
    for name, key in (('IndexKind', 'kind'), ('Uom', 'unit'),
                      ('Direction', 'direction'), ('Mnemonic', 'mnemonic')):
        _child(index_node, WITS, name, index[key])
    if bore_uid is not None or bore_title is not None:
        _reference(node, 'Wellbore', bore_uid, 'Wellbore', bore_title)
    return node


def validated_xml(node, schema):
    schema.assertValid(node)
    return etree.tostring(node, encoding='UTF-8', xml_declaration=True)
