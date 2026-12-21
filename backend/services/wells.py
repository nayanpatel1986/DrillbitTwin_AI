from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth.router import get_current_user, require_operator_or_admin
from database import get_db
from db_models import User, Well, WellStatus, WellGTO, WellGTOSection, WellGTOFormationPressure, WellGTOTargetParameter
from services.export import _build_xlsx_bytes
from services.timescale import TimescaleWrapper
from services.well_gto import WellGTOService

router = APIRouter(prefix="/wells", tags=["wells"])

SERVICE_TYPES = [
    "Drilling",
    "Workover",
    "Completion",
    "Fishing",
    "Well Control",
    "Cementing",
    "Logging",
    "Testing",
]


class WellCreate(BaseModel):
    name: str
    uwi: Optional[str] = ""
    field: Optional[str] = ""
    operator: Optional[str] = ""
    rig: Optional[str] = ""
    location: Optional[str] = ""
    country: Optional[str] = ""
    serviceType: Optional[str] = ""
    jobNo: Optional[str] = ""
    objective: Optional[str] = ""
    companyMan: Optional[str] = ""
    toolpusher: Optional[str] = ""
    plannedTdM: Optional[float] = None
    spudDate: Optional[str] = None


class WellUpdate(WellCreate):
    pass


class GTOSection(BaseModel):
    section_name: str
    depth_from: float
    depth_to: float
    hole_size: float
    bit_size: float
    casing_size: Optional[float] = None
    casing_shoe_depth: Optional[float] = None


class GTOFormation(BaseModel):
    formation_name: str
    formation_top_depth: float
    formation_bottom_depth: float
    lithology: Optional[str] = None
    mud_weight: float
    pore_pressure: Optional[float] = None
    fracture_gradient: Optional[float] = None
    ecd_limit: Optional[float] = None
    safe_mud_window: Optional[str] = None


class GTOTarget(BaseModel):
    depth_from: float
    depth_to: float
    target_wob_min: Optional[float] = None
    target_wob_max: Optional[float] = None
    target_rpm_min: Optional[float] = None
    target_rpm_max: Optional[float] = None
    target_flow_min: Optional[float] = None
    target_flow_max: Optional[float] = None
    target_spp_min: Optional[float] = None
    target_spp_max: Optional[float] = None
    target_rop: Optional[float] = None
    torque_limit: Optional[float] = None
    max_trip_speed: Optional[float] = None
    expected_trouble_zone: Optional[str] = None


class GTOCreate(BaseModel):
    gto_number: str
    gto_version: str
    is_active: bool = True


class WellWithGTO(BaseModel):
    well: WellCreate
    gto: GTOCreate
    sections: List[GTOSection] = []
    formations_pressure: List[GTOFormation] = []
    target_parameters: List[GTOTarget] = []


def _safe_datetime(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _parse_description_blob(description: Optional[str]) -> Dict[str, Any]:
    if not description:
        return {}
    try:
        import json

        data = json.loads(description)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _build_description_blob(existing: Optional[str], payload: WellCreate) -> str:
    import json

    data = _parse_description_blob(existing)
    data.update(
        {
            "field": payload.field or "",
            "rig": payload.rig or "",
            "location": payload.location or "",
            "country": payload.country or "",
            "serviceType": payload.serviceType or "",
            "jobNo": payload.jobNo or "",
            "objective": payload.objective or "",
            "companyMan": payload.companyMan or "",
            "toolpusher": payload.toolpusher or "",
            "plannedTdM": payload.plannedTdM,
            "spudDate": payload.spudDate or "",
        }
    )
    return json.dumps(data)


def _generate_api_number(payload: WellCreate) -> str:
    base = (payload.uwi or "").strip() or (payload.name or "").strip().replace(" ", "-")
    base = base or "WELL"
    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    return f"{base}-{stamp}"


def _well_summary_dict(well: Well) -> Dict[str, Any]:
    started_at = well.start_date
    completed_at = well.end_date
    now = datetime.utcnow()

    if started_at is None:
        duration_seconds = 0
    else:
        end_point = completed_at or now
        duration_seconds = max(0, int((end_point - started_at).total_seconds()))

    return {
        "durationHrs": round(duration_seconds / 3600, 2),
        "productiveSec": duration_seconds if well.status == WellStatus.ACTIVE.value else 0,
        "nptSec": 0,
        "joints": 0,
        "depthProgress": 0.0,
        "depthStart": 0.0,
        "depthEnd": 0.0,
        "operations": 0,
        "maintenance": 0,
        "consumption": {
            "dieselLitres": None,
            "source": "unavailable",
        },
    }


def _serialize_well(well: Well) -> Dict[str, Any]:
    meta = _parse_description_blob(well.description)
    return {
        "id": well.id,
        "name": well.name,
        "uwi": well.api_number or "",
        "field": meta.get("field", ""),
        "operator": well.operator or "",
        "rig": meta.get("rig", ""),
        "location": meta.get("location", ""),
        "country": meta.get("country", ""),
        "serviceType": meta.get("serviceType", ""),
        "jobNo": meta.get("jobNo", ""),
        "objective": meta.get("objective", ""),
        "companyMan": meta.get("companyMan", ""),
        "toolpusher": meta.get("toolpusher", ""),
        "plannedTdM": meta.get("plannedTdM"),
        "spudDate": meta.get("spudDate", ""),
        "status": well.status,
        "startedAt": _safe_datetime(well.start_date),
        "completedAt": _safe_datetime(well.end_date),
        "startedBy": "",
        "summary": _well_summary_dict(well),
    }


def _get_well_or_404(db: Session, well_id: int) -> Well:
    well = db.query(Well).filter(Well.id == well_id).first()
    if not well:
        raise HTTPException(status_code=404, detail="Well not found")
    return well


@router.get("/service-types")
def get_service_types(_: User = Depends(get_current_user)):
    return SERVICE_TYPES


@router.get("")
@router.get("/")
def list_wells(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    wells = db.query(Well).order_by(Well.start_date.desc(), Well.id.desc()).all()
    return [_serialize_well(well) for well in wells]


@router.get("/active")
def get_active_well(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    well = db.query(Well).filter(Well.status == WellStatus.ACTIVE.value).order_by(Well.start_date.desc()).first()
    return _serialize_well(well) if well else None


@router.post("")
@router.post("/")
def create_well(payload: WellCreate, db: Session = Depends(get_db), current_user: User = Depends(require_operator_or_admin)):
    api_number = (payload.uwi or "").strip() or _generate_api_number(payload)
    existing = db.query(Well).filter(Well.api_number == api_number).first()
    if existing:
        raise HTTPException(status_code=400, detail="A well with this UWI/API already exists")

    new_well = Well(
        name=payload.name.strip(),
        api_number=api_number,
        operator=(payload.operator or "").strip(),
        status=WellStatus.PLANNED.value,
        start_date=datetime.utcnow(),
        description=_build_description_blob(None, payload),
    )
    db.add(new_well)
    db.commit()
    db.refresh(new_well)
    return _serialize_well(new_well)


def _save_gto(db: Session, well: Well, payload: WellWithGTO) -> WellGTO:
    planned_td = float(payload.well.plannedTdM or 0)
    WellGTOService.validate(payload, planned_td)
    gto = WellGTO(well_id=well.id, rig_id=payload.well.rig.strip(), gto_number=payload.gto.gto_number.strip(), gto_version=payload.gto.gto_version.strip(), is_active=False, status="draft")
    db.add(gto)
    db.flush()
    db.add_all([WellGTOSection(gto_id=gto.id, **row.model_dump()) for row in payload.sections])
    db.add_all([WellGTOFormationPressure(gto_id=gto.id, **row.model_dump()) for row in payload.formations_pressure])
    db.add_all([WellGTOTargetParameter(gto_id=gto.id, **row.model_dump()) for row in payload.target_parameters])
    if payload.gto.is_active:
        WellGTOService.activate(db, well.id, gto.id)
        well.active_gto_id = gto.id
    return gto


@router.post("/create-with-gto")
def create_well_with_gto(payload: WellWithGTO, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    if not payload.well.name.strip() or not payload.well.rig.strip() or payload.well.plannedTdM is None:
        raise HTTPException(422, detail="Well name, rig ID, and planned TD are required")
    api_number = (payload.well.uwi or "").strip() or _generate_api_number(payload.well)
    if db.query(Well).filter(Well.api_number == api_number).first():
        raise HTTPException(status_code=400, detail="A well with this UWI/API already exists")
    well = Well(name=payload.well.name.strip(), api_number=api_number, operator=(payload.well.operator or "").strip(), rig_id=payload.well.rig.strip(), planned_td=payload.well.plannedTdM, status=WellStatus.PLANNED.value, start_date=datetime.utcnow(), description=_build_description_blob(None, payload.well))
    db.add(well)
    db.flush()
    gto = _save_gto(db, well, payload)
    db.commit()
    db.refresh(well)
    return {"well": _serialize_well(well), "activeGTO": WellGTOService.payload(gto)}


@router.get("/{well_id}/active-gto")
def active_gto(well_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    _get_well_or_404(db, well_id)
    gto = WellGTOService.active(db, well_id)
    if not gto:
        return {"configurationStatus": "ACTIVE_GTO_NOT_SELECTED", "activeGTO": None}
    return {"configurationStatus": "OK", "activeGTO": WellGTOService.payload(gto)}


@router.post("/{well_id}/gto")
def create_gto(well_id: int, payload: WellWithGTO, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    well = _get_well_or_404(db, well_id)
    gto = _save_gto(db, well, payload)
    db.commit()
    return WellGTOService.payload(gto)


@router.post("/{well_id}/gto/{gto_id}/activate")
def activate_gto(well_id: int, gto_id: int, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    well = _get_well_or_404(db, well_id)
    gto = WellGTOService.activate(db, well_id, gto_id)
    well.active_gto_id = gto.id
    db.commit()
    return WellGTOService.payload(gto)


@router.get("/{well_id}/gto-context")
def gto_context(well_id: int, depth: float = Query(...), db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    _get_well_or_404(db, well_id)
    return WellGTOService.at_depth(WellGTOService.active(db, well_id), depth)


@router.get("/{well_id}/active-section")
def active_section(well_id: int, depth: float, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return gto_context(well_id, depth, db)


@router.get("/{well_id}/formation-pressure")
def formation_pressure(well_id: int, depth: float, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return gto_context(well_id, depth, db)


@router.get("/{well_id}/target-parameters")
def target_parameters(well_id: int, depth: float, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return gto_context(well_id, depth, db)


@router.put("/{well_id}")
def update_well(well_id: int, payload: WellUpdate, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    well = _get_well_or_404(db, well_id)

    requested_api_number = (payload.uwi or "").strip()
    if requested_api_number and requested_api_number != (well.api_number or ""):
        collision = db.query(Well).filter(Well.api_number == requested_api_number, Well.id != well.id).first()
        if collision:
            raise HTTPException(status_code=400, detail="A well with this UWI/API already exists")
        well.api_number = requested_api_number

    well.name = payload.name.strip()
    well.operator = (payload.operator or "").strip()
    well.description = _build_description_blob(well.description, payload)
    db.commit()
    db.refresh(well)
    return _serialize_well(well)


@router.post("/{well_id}/start")
def start_well(well_id: int, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    active_well = db.query(Well).filter(Well.status == WellStatus.ACTIVE.value, Well.id != well_id).first()
    if active_well:
        raise HTTPException(status_code=400, detail="An active well already exists. Complete it first.")

    well = _get_well_or_404(db, well_id)
    well.status = WellStatus.ACTIVE.value
    well.start_date = datetime.utcnow()
    well.end_date = None
    db.commit()
    db.refresh(well)
    return _serialize_well(well)


@router.post("/{well_id}/complete")
def complete_well(well_id: int, db: Session = Depends(get_db), _: User = Depends(require_operator_or_admin)):
    well = db.query(Well).filter(Well.id == well_id).with_for_update().first()
    if not well:
        raise HTTPException(status_code=404, detail='Well not found')
    from services.witsml_assignments import close_well_assignments
    ended_at = datetime.now(timezone.utc)
    try:
        close_well_assignments(db, well_id, ended_at)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    well.status = WellStatus.COMPLETED.value
    well.end_date = ended_at.replace(tzinfo=None)
    db.commit()
    db.refresh(well)
    return _serialize_well(well)


@router.get("/{well_id}/summary")
def get_well_summary(well_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user), light: int = Query(0)):
    well = _get_well_or_404(db, well_id)
    return _well_summary_dict(well)


@router.get("/{well_id}/report")
def get_well_report(well_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    well = _get_well_or_404(db, well_id)
    summary = _well_summary_dict(well)
    started_at = _safe_datetime(well.start_date)
    completed_at = _safe_datetime(well.end_date)
    report = {
        "well": _serialize_well(well),
        "window": {
            "from": started_at,
            "to": completed_at or _safe_datetime(datetime.utcnow()),
            "elapsedHrs": summary["durationHrs"],
            "days": 1 if well.start_date else 0,
            "dayBoundary": "00:00",
        },
        "summary": summary,
        "days": [],
        "equipmentHealth": [],
        "instruments": {"overdue": 0},
    }
    return report


@router.get("/archives")
def list_archives(_: User = Depends(get_current_user)):
    return []


@router.get("/archive/describe")
def describe_archive(bucket: str, _: User = Depends(get_current_user)):
    return {"bucket": bucket, "from": None, "to": None, "signals": []}


@router.get("/archive/data")
def archive_data(bucket: str, metrics: str = "", every: Optional[str] = None, _: User = Depends(get_current_user)):
    return {"rows": [], "truncated": False, "bucket": bucket, "metrics": metrics.split(",") if metrics else [], "every": every}


@router.get("/archive/export")
def export_archive(bucket: str, format: str = "csv", _: User = Depends(get_current_user)):
    content = "time\n"
    media_type = "text/csv" if format.lower() == "csv" else "application/json"
    filename = f"{bucket or 'archive'}.{ 'json' if format.lower() == 'json' else 'csv'}"
    response = StreamingResponse(iter([content.encode("utf-8")]), media_type=media_type)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@router.post("/import")
def import_history(_: User = Depends(require_operator_or_admin)):
    return {"bucket": "", "rows": 0, "rowsSkipped": 0, "pointsWritten": 0}


@router.get("/{well_id}/export")
def export_well_data(
    well_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
    tier: str = "archive",
    format: str = "xlsx",
):
    well = _get_well_or_404(db, well_id)
    summary = _well_summary_dict(well)

    rows = [
        ["Well Name", well.name],
        ["UWI/API", well.api_number or ""],
        ["Operator", well.operator or ""],
        ["Status", well.status],
        ["Started", _safe_datetime(well.start_date) or ""],
        ["Completed", _safe_datetime(well.end_date) or ""],
        ["Export Tier", tier],
        ["Duration (h)", summary["durationHrs"]],
    ]

    safe_name = (well.name or "well").replace(" ", "_").replace("/", "-")
    file_format = format.lower()

    if file_format == "csv":
        csv_bytes = "\n".join([",".join([str(cell) for cell in row]) for row in rows]).encode("utf-8")
        response = StreamingResponse(iter([csv_bytes]), media_type="text/csv")
        response.headers["Content-Disposition"] = f'attachment; filename="{safe_name}.csv"'
        return response

    if file_format == "json":
        payload = {
            "well": _serialize_well(well),
            "summary": summary,
        }
        return JSONResponse(content=payload, headers={"Content-Disposition": f'attachment; filename="{safe_name}.json"'})

    headers = ["Field", "Value"]
    output = _build_xlsx_bytes(headers, rows)
    response = StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response.headers["Content-Disposition"] = f'attachment; filename="{safe_name}.xlsx"'
    return response
