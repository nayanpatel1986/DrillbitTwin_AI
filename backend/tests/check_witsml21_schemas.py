"""Validate synthetic WITSML objects against a separately supplied schema package."""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree
from services import witsml21_dev_objects as objects


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path, help="Extracted Energistics package root")
    args = parser.parse_args()
    data = args.package / "energyml" / "data"
    witsml = data / "witsml" / "v2.1" / "xsd_schemas" / "WitsmlAllObjects.xsd"
    common = data / "common" / "v2.3" / "xsd_schemas" / "EmlAllObjects.xsd"
    if not witsml.is_file() or not common.is_file():
        parser.error("Package must contain WITSML 2.1 and Common 2.3 schemas")
    xml_parser = etree.XMLParser(no_network=True, resolve_entities=False)
    document = etree.parse(str(witsml), xml_parser)
    if document.getroot().get("version") != "2.1":
        raise ValueError("Unexpected WITSML schema version")
    schema = etree.XMLSchema(document)
    synthetic = b'''<w:Well xmlns:w="http://www.energistics.org/energyml/data/witsmlv2"
      xmlns:e="http://www.energistics.org/energyml/data/commonv2"
      uuid="1bb80cb7-021c-4bf6-b0fd-5a733081dd32" schemaVersion="2.1">
      <e:Citation><e:Title>SYNTHETIC TEST WELL</e:Title>
      <e:Originator>Isolated test</e:Originator><e:Creation>2026-01-01T00:00:00Z</e:Creation>
      <e:Format>Schema validation test</e:Format></e:Citation>
      <e:ActiveStatus>active</e:ActiveStatus></w:Well>'''
    valid = etree.fromstring(synthetic, xml_parser)
    schema.assertValid(valid)
    invalid = etree.fromstring(synthetic.replace(b'schemaVersion="2.1"', b'schemaVersion="2.1" invalid="yes"'), xml_parser)
    if schema.validate(invalid):
        raise AssertionError("Invalid synthetic object unexpectedly passed validation")
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    well_uid = '1bb80cb7-021c-4bf6-b0fd-5a733081dd32'
    bore_uid = 'b1880cb7-021c-4bf6-b0fd-5a733081dd32'
    uid = 'c1880cb7-021c-4bf6-b0fd-5a733081dd32'
    for node in (objects.wellbore(bore_uid, 'Synthetic bore', 'Test', created, 'active', well_uid, 'Synthetic well'),
                 objects.log(uid, 'Synthetic log', 'Test', created, 'active', bore_uid, 'Synthetic bore'),
                 objects.channel_set(uid, 'Synthetic set', 'Test', created, 'active', bore_uid, 'Synthetic bore')):
        schema.assertValid(etree.fromstring(objects.validated_xml(node, schema), xml_parser))
    synthetic_kind = {'uuid': 'd1880cb7-021c-4bf6-b0fd-5a733081dd32',
                      'qualified_type': 'eml23.PropertyKind', 'title': 'Synthetic property kind'}
    synthetic_company = {'uuid': 'e1880cb7-021c-4bf6-b0fd-5a733081dd32',
                         'qualified_type': 'eml23.BusinessAssociate', 'title': 'Synthetic company'}
    index = {'kind': 'date time', 'unit': 's', 'direction': 'increasing', 'mnemonic': 'TIME'}
    channel_args = (uid, 'Synthetic channel', 'Test', created, 'active', 'TEST', 'TEST',
                    'double', 'm', synthetic_kind, synthetic_company, index)
    synthetic_channel = objects.channel(*channel_args)
    schema.assertValid(etree.fromstring(objects.validated_xml(synthetic_channel, schema), xml_parser))
    set_uid = 'a1880cb7-021c-4bf6-b0fd-5a733081dd32'
    nested_set = objects.channel_set(set_uid, 'Synthetic set', 'Test', created, 'active',
                                     bore_uid, 'Synthetic bore', channels=(synthetic_channel,))
    nested_log = objects.log('f1880cb7-021c-4bf6-b0fd-5a733081dd32', 'Synthetic log', 'Test',
                             created, 'active', bore_uid, 'Synthetic bore', channel_sets=(nested_set,))
    schema.assertValid(etree.fromstring(objects.validated_xml(nested_log, schema), xml_parser))
    assert synthetic_channel.getparent() is None and nested_set.getparent() is None
    linked_channel = objects.channel(*channel_args, bore_uid=bore_uid, bore_title='Synthetic bore')
    schema.assertValid(etree.fromstring(objects.validated_xml(linked_channel, schema), xml_parser))
    wrong_bore_channel = objects.channel(*channel_args, bore_uid=well_uid, bore_title='Wrong bore')
    try:
        objects.channel_set(set_uid, 'Synthetic set', 'Test', created, 'active', bore_uid,
                            'Synthetic bore', channels=(wrong_bore_channel,))
    except ValueError:
        pass
    else:
        raise AssertionError('Channel from another Wellbore unexpectedly accepted')
    try:
        objects.log('f1880cb7-021c-4bf6-b0fd-5a733081dd32', 'Synthetic log', 'Test', created,
                    'active', well_uid, 'Wrong bore', channel_sets=(nested_set,))
    except ValueError:
        pass
    else:
        raise AssertionError('ChannelSet from another Wellbore unexpectedly accepted')
    try:
        objects.channel_set(set_uid, 'Synthetic set', 'Test', created, 'active', bore_uid,
                            'Synthetic bore', channels=(synthetic_channel, synthetic_channel))
    except ValueError:
        pass
    else:
        raise AssertionError('Duplicate Channel UUID unexpectedly accepted')
    try:
        objects.channel(*channel_args[:9], None, synthetic_company, index)
    except ValueError:
        pass
    else:
        raise AssertionError('Missing property-kind reference unexpectedly accepted')
    try:
        objects.channel(*channel_args[:10], None, index)
    except ValueError:
        pass
    else:
        raise AssertionError('Missing logging-company reference unexpectedly accepted')
    invalid_channel = objects.channel(*channel_args)
    invalid_channel.find('{%s}DataKind' % objects.WITS).text = 'not-a-data-kind'
    if schema.validate(invalid_channel):
        raise AssertionError('Invalid channel data kind unexpectedly passed validation')
    try:
        objects.wellbore(bore_uid, 'Synthetic bore', 'Test', created, 'active', '', 'Synthetic well')
    except ValueError:
        pass
    else:
        raise AssertionError('Missing well identity unexpectedly accepted')
    print('PASS: synthetic Well, Wellbore, Log, ChannelSet and Channel validate; nested containment, references and duplicate guards verified')


if __name__ == "__main__":
    main()
