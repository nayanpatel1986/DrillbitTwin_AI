"""Small ETP 1.2 binary Avro codec using the bundled Energistics schemas."""

import io
import json
from pathlib import Path

import avro.io
import avro.schema

FIN = 0x02
SUBPROTOCOL = "etp12.energistics.org"

_bundle = json.loads(Path(__file__).with_name("etp12_schemas.json").read_text(encoding="utf-8"))
_header_schema = None
_messages = {}
_names = {}
for item in _bundle["messages"]:
    schema = avro.schema.parse(json.dumps(item["schema"]))
    if item["name"] == "MessageHeader":
        _header_schema = schema
        continue
    key = (int(item["protocol"]), int(item["messageType"]))
    _messages[key] = (item["name"], schema)
    _names[(int(item["protocol"]), item["name"])] = (int(item["messageType"]), schema)


def _write(schema, value, stream):
    avro.io.DatumWriter(schema).write(value, avro.io.BinaryEncoder(stream))


def encode(protocol, name, body, message_id, correlation_id=0, flags=FIN):
    lookup_protocol = 0 if name in {"Acknowledge", "ProtocolException"} else protocol
    message_type, body_schema = _names[(lookup_protocol, name)]
    stream = io.BytesIO()
    _write(_header_schema, {"protocol": protocol, "messageType": message_type, "correlationId": correlation_id,
                            "messageId": message_id, "messageFlags": flags}, stream)
    _write(body_schema, body, stream)
    return stream.getvalue()


def decode(payload):
    stream = io.BytesIO(payload)
    decoder = avro.io.BinaryDecoder(stream)
    header = avro.io.DatumReader(_header_schema).read(decoder)
    key_protocol = 0 if int(header["messageType"]) in {1000, 1001} else int(header["protocol"])
    item = _messages.get((key_protocol, int(header["messageType"])))
    if not item:
        return {"header": header, "protocol": int(header["protocol"]), "name": None, "body": None}
    name, schema = item
    return {"header": header, "protocol": int(header["protocol"]), "name": name,
            "body": avro.io.DatumReader(schema).read(decoder)}
