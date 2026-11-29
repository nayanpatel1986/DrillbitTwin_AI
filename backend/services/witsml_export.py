"""WITSML XML exports for the Edge Sync page.

The exports deliberately read the current application's active well and
Timescale history.  They do not import identity or credentials from the
reference EDGE project.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Tuple
from xml.etree import ElementTree as ET

from db_models import Well, WellStatus
from services.timescale import TimescaleWrapper


WITSML_1411 = "http://www.witsml.org/schemas/1series"
WITSML_21 = "http://www.energistics.org/energyml/data/witsmlv2"
EML_23 = "http://www.energistics.org/energyml/data/commonv2"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
ID_NAMESPACE = uuid.UUID("f1ab1a54-98f0-4c5d-84cb-1cc1de09299f")

CHANNELS: List[Tuple[str, str, str]] = [
    ("HOLE_DEPTH", "HDTH", "m"),
    ("BIT_DEPTH", "BDTH", "m"),
    ("WOB", "WOB", "t"),
    ("RPM", "RPM", "rpm"),
    ("TORQUE", "TORQUE", "kN.m"),
    ("ROP", "ROP", "m/h"),
    ("SPP", "SPP", "psi"),
    ("STP_PRS", "STP_PRS", "psi"),
    ("FLOW_IN", "FLOW_IN", "L/min"),
    ("TOT_SPM", "TOT_SPM", "spm"),
    ("MW", "MW", "ppg"),
    ("WOH", "WOH", "t"),
]


def active_well(db) -> Well:
    well = (
        db.query(Well)
        .filter(Well.status == WellStatus.ACTIVE.value)
        .order_by(Well.start_date.desc())
        .first()
    )
    if not well:
        raise ValueError("No active well is configured")
    return well


def _metadata(well: Well) -> Dict[str, Any]:
    try:
        value = json.loads(well.description or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _uid(kind: str, value: str) -> str:
    return str(uuid.uuid5(ID_NAMESPACE, f"{kind}:{value}"))


def _iso(value: Any) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _text(parent: ET.Element, name: str, value: Any, **attrs) -> ET.Element | None:
    if value is None or value == "":
        return None
    child = ET.SubElement(parent, name, attrs)
    child.text = str(value)
    return child


def _xml(root: ET.Element) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _well_values(well: Well) -> Dict[str, Any]:
    meta = _metadata(well)
    return {
        "name": well.name or "UNNAMED",
        "uwi": well.api_number or "",
        "operator": well.operator or "",
        "field": meta.get("field", ""),
        "country": meta.get("country", ""),
        "rig": well.rig_id or meta.get("rig", "E-1400-7"),
        "planned_td": well.planned_td or meta.get("plannedTdM"),
        "start": well.start_date,
        "end": well.end_date,
        "status": well.status,
    }


def well_1411(well: Well) -> bytes:
    w = _well_values(well)
    root = ET.Element("wells", {"xmlns": WITSML_1411, "version": "1.4.1.1"})
    node = ET.SubElement(root, "well", {"uid": _uid("well", w["name"])})
    for name, value in (
        ("name", w["name"]), ("numGovt", w["uwi"]), ("operator", w["operator"]),
        ("field", w["field"]), ("country", w["country"]), ("statusWell", w["status"]),
        ("dTimSpud", _iso(w["start"])),
    ):
        _text(node, name, value)
    if w["planned_td"] is not None:
        _text(node, "waterDepth", w["planned_td"], uom="m")
    common = ET.SubElement(node, "commonData")
    _text(common, "sourceName", "Drillbit Twin")
    _text(common, "dTimCreation", _iso(w["start"]))
    _text(common, "dTimLastChange", _iso(datetime.now(timezone.utc)))
    return _xml(root)


def _history(minutes: int) -> List[Dict[str, Any]]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=max(1, min(60, minutes)))
    return TimescaleWrapper().query_custom_range(start.isoformat(), end.isoformat(), fields=[c[0] for c in CHANNELS])


def log_1411(well: Well, minutes: int) -> bytes:
    w = _well_values(well)
    rows = _history(minutes)
    root = ET.Element("logs", {"xmlns": WITSML_1411, "version": "1.4.1.1"})
    log = ET.SubElement(root, "log", {
        "uidWell": _uid("well", w["name"]),
        "uidWellbore": _uid("wellbore", w["name"]),
        "uid": _uid("log", w["name"]),
    })
    for name, value in (("nameWell", w["name"]), ("nameWellbore", w["name"]), ("name", "Drillbit Twin time log"), ("indexType", "date time"), ("indexCurve", "TIME")):
        _text(log, name, value)
    info = ET.SubElement(log, "logCurveInfo", {"uid": "TIME"})
    _text(info, "mnemonic", "TIME"); _text(info, "unit", "s"); _text(info, "typeLogData", "date time")
    for _, mnemonic, unit in CHANNELS:
        info = ET.SubElement(log, "logCurveInfo", {"uid": mnemonic})
        _text(info, "mnemonic", mnemonic); _text(info, "unit", unit); _text(info, "typeLogData", "double")
    data = ET.SubElement(log, "logData")
    _text(data, "mnemonicList", ",".join(["TIME"] + [c[1] for c in CHANNELS]))
    _text(data, "unitList", ",".join(["s"] + [c[2] for c in CHANNELS]))
    for row in rows:
        values = [_iso(row.get("time"))]
        for field, _, _ in CHANNELS:
            value = row.get(field)
            values.append("" if value is None else f"{float(value):.6g}")
        _text(data, "data", ",".join(values))
    return _xml(root)


def _root21(kind: str, identity: str) -> ET.Element:
    ET.register_namespace("witsml", WITSML_21)
    ET.register_namespace("eml", EML_23)
    ET.register_namespace("xsi", XSI)
    return ET.Element(f"{{{WITSML_21}}}{kind}", {"uuid": _uid(kind, identity), "schemaVersion": "2.1"})


def _citation(root: ET.Element, title: str, rig: str, created: Any) -> None:
    citation = ET.SubElement(root, f"{{{EML_23}}}Citation")
    _text(citation, f"{{{EML_23}}}Title", title)
    _text(citation, f"{{{EML_23}}}Originator", rig)
    _text(citation, f"{{{EML_23}}}Creation", _iso(created))
    _text(citation, f"{{{EML_23}}}Format", "Drillbit Twin WITSML 2.1")
    _text(citation, f"{{{EML_23}}}LastUpdate", _iso(datetime.now(timezone.utc)))


def object_21(well: Well, kind: str, include_data: bool = False) -> bytes:
    w = _well_values(well)
    title = w["name"]
    normalized = {"well": "Well", "wellbore": "Wellbore", "rigutilization": "RigUtilization", "log": "Log", "channelset": "ChannelSet"}[kind]
    root = _root21(normalized, f"{w['rig']}:{title}")
    _citation(root, title if kind in ("well", "wellbore") else f"{w['rig']} on {title}", w["rig"], w["start"])
    _text(root, f"{{{EML_23}}}ActiveStatus", "active" if w["status"] == "active" else "inactive")
    if kind == "well":
        _text(root, f"{{{WITSML_21}}}NumGovt", w["uwi"])
        _text(root, f"{{{WITSML_21}}}Field", w["field"])
        _text(root, f"{{{WITSML_21}}}Country", w["country"])
        _text(root, f"{{{WITSML_21}}}StatusWell", "working over" if w["status"] == "active" else "unknown")
        _text(root, f"{{{WITSML_21}}}DTimSpud", _iso(w["start"]))
    elif kind == "wellbore":
        _text(root, f"{{{WITSML_21}}}Number", "1")
        _text(root, f"{{{WITSML_21}}}StatusWellbore", "working over" if w["status"] == "active" else "unknown")
        if w["planned_td"] is not None:
            md = ET.SubElement(root, f"{{{WITSML_21}}}MdPlanned")
            _text(md, f"{{{EML_23}}}MeasuredDepth", w["planned_td"], uom="m")
    elif kind == "rigutilization":
        _text(root, f"{{{WITSML_21}}}StartOperationTime", _iso(w["start"]))
        if w["end"]:
            _text(root, f"{{{WITSML_21}}}EndOperationTime", _iso(w["end"]))
    else:
        _text(root, f"{{{WITSML_21}}}ChannelState", "real time")
        rows = _history(60)
        for field, mnemonic, unit in CHANNELS:
            channel = ET.SubElement(root, f"{{{WITSML_21}}}Channel", {"uuid": _uid("channel", field), "schemaVersion": "2.1"})
            _citation(channel, field, w["rig"], w["start"])
            _text(channel, f"{{{WITSML_21}}}Mnemonic", mnemonic)
            _text(channel, f"{{{WITSML_21}}}DataKind", "double")
            _text(channel, f"{{{WITSML_21}}}Uom", unit)
        if include_data:
            payload = []
            for row in rows:
                payload.append([[ _iso(row.get("time")) ], [row.get(c[0]) for c in CHANNELS]])
            data = ET.SubElement(root, f"{{{WITSML_21}}}Data")
            _text(data, f"{{{WITSML_21}}}Data", json.dumps(payload, separators=(",", ":")))
    return _xml(root)
