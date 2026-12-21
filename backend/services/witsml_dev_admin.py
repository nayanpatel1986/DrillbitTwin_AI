"""Admin APIs for the local-only WITSML development service.

These APIs are not included in the production app. No credentials or password
hashes are returned, and audit records never contain credential material.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, SecretStr, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from auth.router import require_admin
from database import get_db
from db_models import User
from services.witsml_dev_access import DEV_DB, set_client
from services.witsml_profiles import RigCurve
from services.witsml_dev_lifecycle import lifecycle, etp_lifecycle
import re
from uuid import UUID
from datetime import datetime, timedelta, timezone

router = APIRouter(prefix='/witsml-dev-admin', tags=['witsml-dev-admin'])


def admin_only(user: User = Depends(require_admin)):
    if not user.is_active:
        raise HTTPException(status_code=403, detail='Inactive administrator')
    return user


def checked_db(db: Session = Depends(get_db)):
    if db.get_bind().url.render_as_string(hide_password=False) != DEV_DB:
        raise HTTPException(status_code=503, detail='Development database required')
    return db


def audit(db, actor, action, target):
    db.execute(text('INSERT INTO witsml_dev_admin_audit(actor,action,target) VALUES (:actor,:action,:target)'),
               {'actor': actor.username, 'action': action, 'target': target})


@router.get('/runtime')
def runtime(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    try:
        return {'etp_core_experiment': etp_lifecycle.status(), 'versions': [lifecycle.status(),
                {'version': '2.0', 'state': 'unavailable', 'detail': 'Inbound ETP 1.1 server not implemented', 'endpoint': None},
                {'version': '2.1', 'state': 'unavailable',
                 'detail': 'Managed service is Core-only; opt-in isolated Discovery/Store/GetRanges experiment is incomplete and nonconformant',
                 'endpoint': None}]}
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/publication-freshness')
def publication_freshness(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    """Report actual mapped samples, not SOAP process health or PLC connectivity."""
    observed_at = datetime.now(timezone.utc)
    try:
        db.execute(text("SET LOCAL statement_timeout = '2000ms'"))
        rows = db.execute(text('''SELECT w.id AS well_id, a.wellbore_uid, l.uid AS log_uid,
            MAX(sample.time) AS latest_sample_at
            FROM witsml_well_assignments a
            JOIN wells w ON w.id=a.well_id
            JOIN witsml_dev_well_rigs wr ON wr.well_id=w.id
            JOIN witsml_dev_wellbores b ON b.well_id=w.id AND b.uid=a.wellbore_uid
            JOIN witsml_dev_logs l ON l.well_id=w.id AND l.wellbore_uid=b.uid
            JOIN witsml_dev_curves c ON c.well_id=l.well_id AND c.wellbore_uid=l.wellbore_uid
                AND c.log_uid=l.uid AND c.enabled AND c.verified AND c.evidence <> ''
                AND c.historian_unit=c.output_unit
            LEFT JOIN LATERAL (
                SELECT t.time FROM telemetry.modbus t
                WHERE t.tags->>'device_name'=a.device_name AND t.time>=a.starts_at
                  AND (a.ends_at IS NULL OR t.time<a.ends_at)
                  AND jsonb_typeof(t.fields->c.source)='number'
                ORDER BY t.time DESC LIMIT 1
            ) sample ON true
            GROUP BY w.id,a.wellbore_uid,l.uid ORDER BY w.id,a.wellbore_uid,l.uid
            LIMIT 100''')).mappings().all()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail='Publication freshness query unavailable or timed out') from exc
    latest = max((row['latest_sample_at'] for row in rows if row['latest_sample_at']), default=None)
    age = (observed_at - latest).total_seconds() if latest else None
    return {'observed_at': observed_at, 'latest_sample_at': latest,
        'sample_age_seconds': age, 'data_freshness': 'no data' if age is None else
        ('recent' if 0 <= age <= 60 else 'stale or clock mismatch'),
        'logs': [dict(row) for row in rows], 'plc_connection': 'unknown'}


@router.post('/runtime/start')
def start_runtime(db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    try:
        result = lifecycle.start()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit(db, actor, 'start_managed_soap', result['state']); db.commit()
    return result


@router.post('/runtime/etp-core/{action}')
def control_etp_core(action: str, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if action not in ('start', 'stop'):
        raise HTTPException(status_code=404, detail='Unknown action')
    try:
        result = etp_lifecycle.start() if action == 'start' else etp_lifecycle.stop()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit(db, actor, action + '_etp_core_experiment', result['state']); db.commit()
    return result


@router.post('/runtime/stop')
def stop_runtime(db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    try:
        result = lifecycle.stop()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    audit(db, actor, 'stop_managed_soap', result['state']); db.commit()
    return result


class RigInput(BaseModel):
    name: str
    rig_type: str


class ClientInput(BaseModel):
    password: SecretStr
    rig_ids: list[str]


class RotationInput(BaseModel):
    password: SecretStr


class GrantsInput(BaseModel):
    rig_ids: list[str]


class RetentionInput(BaseModel):
    retention_days: int = Field(ge=1, le=3650)


class ActivityTimeoutInput(BaseModel):
    timeout_seconds: int = Field(ge=5, le=86400)


def activity_state(observed_at, last_success, last_failure, request_count, timeout_seconds):
    if request_count == 0:
        return 'No requests received'
    cutoff = observed_at.timestamp() - timeout_seconds
    if last_failure and last_failure.timestamp() >= cutoff and (not last_success or last_failure > last_success):
        return 'Authentication failed'
    if last_success and last_success.timestamp() >= cutoff:
        return 'Recently active'
    return 'Inactive'


@router.get('/client-activity')
def client_activity(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    observed_at = datetime.now(timezone.utc)
    timeout = db.execute(text('SELECT timeout_seconds FROM witsml_dev_activity_config WHERE singleton=true')).scalar_one()
    rows = db.execute(text('''SELECT c.username,c.active,
        last_request.occurred_at AS last_request_at,last_request.operation AS last_operation,
        last_request.result_code AS last_result,last_request.http_status AS last_http_status,
        success.occurred_at AS last_success_at,
        log_data.occurred_at AS last_log_data_at,log_data.sample_count AS last_log_sample_count
        FROM witsml_dev_clients c
        LEFT JOIN LATERAL (SELECT occurred_at,operation,result_code,http_status
            FROM witsml_dev_access_audit WHERE client_id=c.username ORDER BY occurred_at DESC,id DESC LIMIT 1) last_request ON true
        LEFT JOIN LATERAL (SELECT occurred_at FROM witsml_dev_access_audit
            WHERE client_id=c.username AND http_status=200
              AND result_code IN ('HTTP 200','1','2','1.4.1.1')
            ORDER BY occurred_at DESC,id DESC LIMIT 1) success ON true
        LEFT JOIN LATERAL (SELECT occurred_at,sample_count FROM witsml_dev_access_audit
            WHERE client_id=c.username AND operation='WMLS_GetFromStore' AND wml_type='log'
              AND result_code IN ('1','2')
            ORDER BY occurred_at DESC,id DESC LIMIT 1) log_data ON true
        ORDER BY c.username''')).mappings().all()
    summary = db.execute(text('''SELECT count(*) AS request_count,
        max(occurred_at) FILTER (WHERE http_status=401) AS last_auth_failure_at,
        count(*) FILTER (WHERE http_status=401 AND occurred_at>=:cutoff) AS recent_auth_failures,
        max(a.occurred_at) FILTER (WHERE c.active=true AND a.http_status=200
          AND result_code IN ('HTTP 200','1','2','1.4.1.1')) AS last_success_at
        FROM witsml_dev_access_audit a LEFT JOIN witsml_dev_clients c ON c.username=a.client_id
        WHERE a.path='/witsml' '''),
        {'cutoff': observed_at - timedelta(seconds=timeout)}).mappings().one()
    clients = []
    for row in rows:
        item = dict(row)
        item['status'] = ('Revoked' if not row['active'] else
            'Recently active' if row['last_success_at'] and
            (observed_at - row['last_success_at']).total_seconds() <= timeout else
            'Inactive' if row['last_request_at'] else 'No requests received')
        clients.append(item)
    return {'observed_at': observed_at, 'timeout_seconds': timeout,
        'status': activity_state(observed_at, summary['last_success_at'], summary['last_auth_failure_at'],
            summary['request_count'], timeout),
        'last_success_at': summary['last_success_at'],
        'last_auth_failure_at': summary['last_auth_failure_at'],
        'recent_auth_failures': summary['recent_auth_failures'], 'clients': clients}


@router.put('/client-activity/timeout')
def set_activity_timeout(payload: ActivityTimeoutInput, db: Session = Depends(checked_db),
                         actor: User = Depends(admin_only)):
    db.execute(text('UPDATE witsml_dev_activity_config SET timeout_seconds=:seconds WHERE singleton=true'),
               {'seconds': payload.timeout_seconds})
    audit(db, actor, 'set_client_activity_timeout', str(payload.timeout_seconds))
    db.commit()
    return {'timeout_seconds': payload.timeout_seconds}


class ChannelReferenceInput(BaseModel):
    global_mnemonic: str = Field(min_length=1, max_length=64)
    property_uuid: UUID
    property_type: str = Field(min_length=1, max_length=128)
    property_title: str = Field(min_length=1, max_length=2000)
    company_uuid: UUID
    company_type: str = Field(min_length=1, max_length=128)
    company_title: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(max_length=4000)
    verified: bool = False


@router.get('/audit-retention')
def get_retention(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    days = db.execute(text('SELECT retention_days FROM witsml_dev_audit_retention WHERE singleton=true')).scalar_one()
    return {'retention_days': days}


@router.put('/audit-retention')
def set_retention(payload: RetentionInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    db.execute(text('UPDATE witsml_dev_audit_retention SET retention_days=:days WHERE singleton=true'), {'days': payload.retention_days})
    audit(db, actor, 'set_audit_retention', str(payload.retention_days)); db.commit()
    return {'retention_days': payload.retention_days}


@router.post('/audit-retention/cleanup')
def cleanup_audit(db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    days = db.execute(text('SELECT retention_days FROM witsml_dev_audit_retention WHERE singleton=true FOR UPDATE')).scalar_one()
    params = {'days': days}
    admin = db.execute(text("DELETE FROM witsml_dev_admin_audit WHERE occurred_at < now() - (:days * interval '1 day')"), params).rowcount
    access = db.execute(text("DELETE FROM witsml_dev_access_audit WHERE occurred_at < now() - (:days * interval '1 day')"), params).rowcount
    audit(db, actor, 'cleanup_audit', f'admin={admin},access={access},days={days}'); db.commit()
    return {'admin_deleted': admin, 'access_deleted': access, 'retention_days': days}


class WellBindingInput(BaseModel):
    rig_id: str
    timezone: str


class NameInput(BaseModel):
    name: str


class CurveInput(BaseModel):
    source: str
    source_unit: str
    acquisition_conversion: str
    historian_unit: str
    output_unit: str
    enabled: bool = False
    verified: bool = False
    evidence: str = ''


@router.get('/publication')
def publication(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    queries = {
        'wells': 'SELECT w.id,w.name,wr.rig_id,s.timezone FROM wells w LEFT JOIN witsml_dev_well_rigs wr ON wr.well_id=w.id LEFT JOIN witsml_dev_well_settings s ON s.well_id=w.id ORDER BY w.id',
        'wellbores': 'SELECT well_id,uid,name FROM witsml_dev_wellbores ORDER BY well_id,uid',
        'logs': 'SELECT well_id,wellbore_uid,uid,name FROM witsml_dev_logs ORDER BY well_id,wellbore_uid,uid',
        'curves': 'SELECT well_id,wellbore_uid,log_uid,source,mnemonic,source_unit,acquisition_conversion,historian_unit,output_unit,enabled,verified,evidence FROM witsml_dev_curves ORDER BY well_id,wellbore_uid,log_uid,mnemonic',
    }
    result = {key: [dict(row) for row in db.execute(text(sql)).mappings()] for key, sql in queries.items()}
    available = db.execute(text("SELECT to_regclass('witsml21_dev_channel_references') IS NOT NULL")).scalar_one()
    result['channel_references'] = ([dict(row) for row in db.execute(text('''SELECT well_id,wellbore_uid,log_uid,mnemonic,
        global_mnemonic,property_uuid,property_type,property_title,company_uuid,company_type,company_title,evidence,verified
        FROM witsml21_dev_channel_references ORDER BY well_id,wellbore_uid,log_uid,mnemonic''')).mappings()] if available else [])
    result['channel_reference_migration_required'] = not available
    return result


@router.put('/publication/wells/{well_id}/wellbores/{bore}/logs/{log}/curves/{mnemonic}/channel-references')
def save_channel_references(well_id: int, bore: str, log: str, mnemonic: str, payload: ChannelReferenceInput,
                            db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if not db.execute(text("SELECT to_regclass('witsml21_dev_channel_references') IS NOT NULL")).scalar_one():
        raise HTTPException(status_code=503, detail='Isolated Channel reference migration is required')
    values = payload.model_dump(mode='json')
    for key in ('global_mnemonic', 'property_type', 'property_title', 'company_type', 'company_title'):
        if not values[key].strip() or values[key] != values[key].strip():
            raise HTTPException(status_code=400, detail=f'{key} must be nonempty and trimmed')
    if payload.verified and not payload.evidence.strip():
        raise HTTPException(status_code=400, detail='Verification evidence is required')
    for key in ('property_type', 'company_type'):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9]*\.[A-Za-z][A-Za-z0-9]*', values[key]):
            raise HTTPException(status_code=400, detail=f'{key} must be an Energistics qualified type')
    args = {'well_id': well_id, 'bore': bore, 'log': log, 'mnemonic': mnemonic, **values}
    if not db.execute(text('''SELECT 1 FROM witsml_dev_curves WHERE well_id=:well_id
        AND wellbore_uid=:bore AND log_uid=:log AND mnemonic=:mnemonic'''), args).first():
        raise HTTPException(status_code=404, detail='Save the curve mapping first')
    db.execute(text('''INSERT INTO witsml21_dev_channel_references
        (well_id,wellbore_uid,log_uid,mnemonic,global_mnemonic,property_uuid,property_type,property_title,
         company_uuid,company_type,company_title,evidence,verified)
        VALUES (:well_id,:bore,:log,:mnemonic,:global_mnemonic,CAST(:property_uuid AS uuid),:property_type,:property_title,
         CAST(:company_uuid AS uuid),:company_type,:company_title,:evidence,:verified)
        ON CONFLICT(well_id,wellbore_uid,log_uid,mnemonic) DO UPDATE SET
         global_mnemonic=EXCLUDED.global_mnemonic, property_uuid=EXCLUDED.property_uuid,
         property_type=EXCLUDED.property_type, property_title=EXCLUDED.property_title,
         company_uuid=EXCLUDED.company_uuid, company_type=EXCLUDED.company_type,
         company_title=EXCLUDED.company_title, evidence=EXCLUDED.evidence, verified=EXCLUDED.verified'''), args)
    audit(db, actor, 'save_channel_references', f'{well_id}/{bore}/{log}/{mnemonic}')
    db.commit()
    return {'well_id': well_id, 'mnemonic': mnemonic, 'verified': payload.verified, 'published': False}


@router.put('/publication/wells/{well_id}')
def bind_well(well_id: int, payload: WellBindingInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    zone = re.fullmatch(r'([+-])(\d\d):(\d\d)', payload.timezone)
    if not zone or int(zone.group(2)) > 14 or int(zone.group(3)) > 59 or (int(zone.group(2)) == 14 and int(zone.group(3)) != 0):
        raise HTTPException(status_code=400, detail='Timezone must be an offset such as +05:30')
    if not db.execute(text('SELECT 1 FROM wells WHERE id=:id'), {'id': well_id}).first():
        raise HTTPException(status_code=404, detail='Well not found')
    if not db.execute(text('SELECT 1 FROM witsml_dev_rigs WHERE id=:id'), {'id': payload.rig_id}).first():
        raise HTTPException(status_code=400, detail='Unknown rig')
    current = db.execute(text('SELECT rig_id FROM witsml_dev_well_rigs WHERE well_id=:id'), {'id': well_id}).scalar()
    if current and current != payload.rig_id:
        raise HTTPException(status_code=409, detail='Well already belongs to another rig; review historical ownership')
    db.execute(text('INSERT INTO witsml_dev_well_rigs(well_id,rig_id) VALUES (:id,:rig) ON CONFLICT(well_id) DO NOTHING'), {'id': well_id, 'rig': payload.rig_id})
    db.execute(text('INSERT INTO witsml_dev_well_settings(well_id,timezone) VALUES (:id,:tz) ON CONFLICT(well_id) DO UPDATE SET timezone=EXCLUDED.timezone'), {'id': well_id, 'tz': payload.timezone})
    audit(db, actor, 'bind_well', str(well_id)); db.commit()
    return {'well_id': well_id, 'rig_id': payload.rig_id, 'timezone': payload.timezone}


@router.put('/publication/wells/{well_id}/wellbores/{uid}')
def save_bore(well_id: int, uid: str, payload: NameInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if not uid.strip() or not payload.name.strip():
        raise HTTPException(status_code=400, detail='Wellbore UID and name are required')
    if not db.execute(text('SELECT 1 FROM witsml_dev_well_rigs WHERE well_id=:id'), {'id': well_id}).first():
        raise HTTPException(status_code=400, detail='Bind the well to a rig first')
    db.execute(text('INSERT INTO witsml_dev_wellbores(well_id,uid,name) VALUES (:id,:uid,:name) ON CONFLICT(well_id,uid) DO UPDATE SET name=EXCLUDED.name'), {'id': well_id, 'uid': uid, 'name': payload.name})
    audit(db, actor, 'save_wellbore', f'{well_id}/{uid}'); db.commit()
    return {'well_id': well_id, 'uid': uid, 'name': payload.name}


@router.put('/publication/wells/{well_id}/wellbores/{bore}/logs/{uid}')
def save_log(well_id: int, bore: str, uid: str, payload: NameInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if not uid.strip() or not payload.name.strip():
        raise HTTPException(status_code=400, detail='Log UID and name are required')
    if not db.execute(text('SELECT 1 FROM witsml_dev_wellbores WHERE well_id=:id AND uid=:b'), {'id': well_id, 'b': bore}).first():
        raise HTTPException(status_code=400, detail='Unknown wellbore')
    db.execute(text('INSERT INTO witsml_dev_logs(well_id,wellbore_uid,uid,name) VALUES (:id,:b,:uid,:name) ON CONFLICT(well_id,wellbore_uid,uid) DO UPDATE SET name=EXCLUDED.name'), {'id': well_id, 'b': bore, 'uid': uid, 'name': payload.name})
    audit(db, actor, 'save_log', f'{well_id}/{bore}/{uid}'); db.commit()
    return {'well_id': well_id, 'wellbore_uid': bore, 'uid': uid, 'name': payload.name}


@router.put('/publication/wells/{well_id}/wellbores/{bore}/logs/{log}/curves/{mnemonic}')
def save_curve(well_id: int, bore: str, log: str, mnemonic: str, payload: CurveInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    rig = db.execute(text('SELECT wr.rig_id FROM witsml_dev_logs l JOIN witsml_dev_well_rigs wr ON wr.well_id=l.well_id WHERE l.well_id=:id AND l.wellbore_uid=:b AND l.uid=:l'), {'id': well_id, 'b': bore, 'l': log}).scalar()
    if not rig:
        raise HTTPException(status_code=400, detail='Unknown log')
    try:
        RigCurve(rig, payload.source, mnemonic, payload.source_unit, payload.acquisition_conversion,
                 payload.historian_unit, payload.output_unit, payload.enabled, payload.verified, payload.evidence)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    args = {'id': well_id, 'b': bore, 'l': log, 'm': mnemonic, **payload.model_dump()}
    db.execute(text('''INSERT INTO witsml_dev_curves(well_id,wellbore_uid,log_uid,mnemonic,source,source_unit,acquisition_conversion,historian_unit,output_unit,enabled,verified,evidence)
        VALUES (:id,:b,:l,:m,:source,:source_unit,:acquisition_conversion,:historian_unit,:output_unit,:enabled,:verified,:evidence)
        ON CONFLICT(well_id,wellbore_uid,log_uid,mnemonic) DO UPDATE SET source=EXCLUDED.source,source_unit=EXCLUDED.source_unit,acquisition_conversion=EXCLUDED.acquisition_conversion,historian_unit=EXCLUDED.historian_unit,output_unit=EXCLUDED.output_unit,enabled=EXCLUDED.enabled,verified=EXCLUDED.verified,evidence=EXCLUDED.evidence'''), args)
    audit(db, actor, 'save_curve', f'{well_id}/{bore}/{log}/{mnemonic}'); db.commit()
    return {'mnemonic': mnemonic, 'enabled': payload.enabled, 'verified': payload.verified}


@router.get('/rigs')
def list_rigs(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    return [dict(row) for row in db.execute(text('SELECT id,name,rig_type FROM witsml_dev_rigs ORDER BY id')).mappings()]


@router.put('/rigs/{rig_id}')
def save_rig(rig_id: str, payload: RigInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if not all(v.strip() and v == v.strip() for v in (rig_id, payload.name, payload.rig_type)):
        raise HTTPException(status_code=400, detail='Rig ID, name and type are required')
    db.execute(text('''INSERT INTO witsml_dev_rigs(id,name,rig_type) VALUES (:id,:name,:kind)
        ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name,rig_type=EXCLUDED.rig_type'''),
        {'id': rig_id, 'name': payload.name, 'kind': payload.rig_type})
    audit(db, actor, 'save_rig', rig_id); db.commit()
    return {'id': rig_id, 'name': payload.name, 'rig_type': payload.rig_type}


@router.get('/clients')
def list_clients(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    rows = db.execute(text('''SELECT c.username,c.active,
        COALESCE(array_agg(g.rig_id ORDER BY g.rig_id) FILTER (WHERE g.rig_id IS NOT NULL), ARRAY[]::text[]) AS rig_ids
        FROM witsml_dev_clients c LEFT JOIN witsml_dev_grants g ON g.username=c.username
        GROUP BY c.username,c.active ORDER BY c.username''')).mappings()
    return [dict(row) for row in rows]


@router.put('/clients/{username}/grants')
def update_grants(username: str, payload: GrantsInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if len(set(payload.rig_ids)) != len(payload.rig_ids):
        raise HTTPException(status_code=400, detail='Rig IDs must be distinct')
    client = db.execute(text('SELECT active FROM witsml_dev_clients WHERE username=:u FOR UPDATE'), {'u': username}).first()
    if not client or not client.active:
        raise HTTPException(status_code=404, detail='Active client not found')
    for rig in payload.rig_ids:
        if not db.execute(text('SELECT 1 FROM witsml_dev_rigs WHERE id=:r'), {'r': rig}).first():
            raise HTTPException(status_code=400, detail='Unknown rig')
    db.execute(text('DELETE FROM witsml_dev_grants WHERE username=:u'), {'u': username})
    for rig in payload.rig_ids:
        db.execute(text('INSERT INTO witsml_dev_grants(username,rig_id) VALUES (:u,:r)'), {'u': username, 'r': rig})
    audit(db, actor, 'update_client_grants', username)
    db.commit()
    return {'username': username, 'rig_ids': payload.rig_ids}


@router.get('/audit')
def list_audit(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    rows = db.execute(text('SELECT id,occurred_at,actor,action,target FROM witsml_dev_admin_audit ORDER BY id DESC LIMIT 100')).mappings()
    return [dict(row) for row in rows]


@router.get('/access-audit')
def list_access_audit(db: Session = Depends(checked_db), _: User = Depends(admin_only)):
    rows = db.execute(text('''SELECT id,occurred_at,client_id,peer,method,path,http_status,
        operation,wml_type,result_code,sample_count FROM witsml_dev_access_audit ORDER BY id DESC LIMIT 100''')).mappings()
    return [dict(row) for row in rows]


@router.post('/clients/{username}', status_code=201)
def create_client(username: str, payload: ClientInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    if db.execute(text('SELECT 1 FROM witsml_dev_clients WHERE username=:u'), {'u': username}).first():
        raise HTTPException(status_code=409, detail='Client already exists')
    if not payload.rig_ids or len(set(payload.rig_ids)) != len(payload.rig_ids):
        raise HTTPException(status_code=400, detail='At least one distinct rig is required')
    for rig in payload.rig_ids:
        if not db.execute(text('SELECT 1 FROM witsml_dev_rigs WHERE id=:r'), {'r': rig}).first():
            raise HTTPException(status_code=400, detail='Unknown rig')
    try:
        set_client(db.connection(), username, payload.password.get_secret_value())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for rig in payload.rig_ids:
        db.execute(text('INSERT INTO witsml_dev_grants(username,rig_id) VALUES (:u,:r)'), {'u': username, 'r': rig})
    audit(db, actor, 'create_client', username); db.commit()
    return {'username': username, 'active': True, 'rig_ids': payload.rig_ids}


@router.post('/clients/{username}/rotate')
def rotate_client(username: str, payload: RotationInput, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    row = db.execute(text('SELECT active FROM witsml_dev_clients WHERE username=:u FOR UPDATE'), {'u': username}).first()
    if not row or not row.active:
        raise HTTPException(status_code=404, detail='Active client not found')
    try:
        set_client(db.connection(), username, payload.password.get_secret_value())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(db, actor, 'rotate_client', username); db.commit()
    return {'username': username, 'active': True}


@router.post('/clients/{username}/revoke')
def revoke_client(username: str, db: Session = Depends(checked_db), actor: User = Depends(admin_only)):
    result = db.execute(text('UPDATE witsml_dev_clients SET active=false WHERE username=:u'), {'u': username})
    if not result.rowcount:
        raise HTTPException(status_code=404, detail='Client not found')
    audit(db, actor, 'revoke_client', username); db.commit()
    return {'username': username, 'active': False}
