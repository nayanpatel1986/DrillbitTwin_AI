"""Disposable-development-only WITSML client identities and rig scopes."""
import base64
import hashlib
import hmac
import os
from sqlalchemy import text

DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
ITERATIONS = 310000


def require_dev(engine):
    if engine.url.render_as_string(hide_password=False) != DEV_DB:
        raise ValueError('Development database required')


def install_dev_access(engine):
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'witsml-dev-schema'})
        conn.execute(text('CREATE TABLE IF NOT EXISTS witsml_dev_schema_version (version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())'))
        for sql in (
            'CREATE TABLE IF NOT EXISTS witsml_dev_rigs (id text PRIMARY KEY, name text NOT NULL, rig_type text NOT NULL)',
            'CREATE TABLE IF NOT EXISTS witsml_dev_well_rigs (well_id integer PRIMARY KEY REFERENCES wells(id), rig_id text NOT NULL REFERENCES witsml_dev_rigs(id))',
            'CREATE TABLE IF NOT EXISTS witsml_dev_clients (username text PRIMARY KEY, salt text NOT NULL, password_hash text NOT NULL, active boolean NOT NULL DEFAULT true)',
            'CREATE TABLE IF NOT EXISTS witsml_dev_grants (username text NOT NULL REFERENCES witsml_dev_clients(username), rig_id text NOT NULL REFERENCES witsml_dev_rigs(id), PRIMARY KEY(username,rig_id))',
            'CREATE TABLE IF NOT EXISTS witsml_dev_well_settings (well_id integer PRIMARY KEY REFERENCES witsml_dev_well_rigs(well_id), timezone text NOT NULL)',
            'CREATE TABLE IF NOT EXISTS witsml_dev_wellbores (well_id integer NOT NULL REFERENCES witsml_dev_well_rigs(well_id), uid text NOT NULL, name text NOT NULL, PRIMARY KEY(well_id,uid))',
            'CREATE TABLE IF NOT EXISTS witsml_dev_logs (well_id integer NOT NULL, wellbore_uid text NOT NULL, uid text NOT NULL, name text NOT NULL, PRIMARY KEY(well_id,wellbore_uid,uid), FOREIGN KEY(well_id,wellbore_uid) REFERENCES witsml_dev_wellbores(well_id,uid))',
            'CREATE TABLE IF NOT EXISTS witsml_dev_curves (well_id integer NOT NULL, wellbore_uid text NOT NULL, log_uid text NOT NULL, source text NOT NULL, mnemonic text NOT NULL, source_unit text NOT NULL, acquisition_conversion text NOT NULL, historian_unit text NOT NULL, output_unit text NOT NULL, enabled boolean NOT NULL DEFAULT false, verified boolean NOT NULL DEFAULT false, evidence text NOT NULL DEFAULT \'\', PRIMARY KEY(well_id,wellbore_uid,log_uid,mnemonic), FOREIGN KEY(well_id,wellbore_uid,log_uid) REFERENCES witsml_dev_logs(well_id,wellbore_uid,uid))',
            'CREATE TABLE IF NOT EXISTS witsml_dev_admin_audit (id bigserial PRIMARY KEY, occurred_at timestamptz NOT NULL DEFAULT now(), actor text NOT NULL, action text NOT NULL, target text NOT NULL)',
            'CREATE TABLE IF NOT EXISTS witsml_dev_access_audit (id bigserial PRIMARY KEY, occurred_at timestamptz NOT NULL DEFAULT now(), client_id text, peer text, method text NOT NULL, path text NOT NULL, http_status integer NOT NULL)',
        ):
            conn.execute(text(sql))
        conn.execute(text('INSERT INTO witsml_dev_schema_version(version) VALUES (1) ON CONFLICT DO NOTHING'))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml_dev_audit_retention (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            retention_days integer NOT NULL DEFAULT 90 CHECK (retention_days BETWEEN 1 AND 3650))'''))
        conn.execute(text('INSERT INTO witsml_dev_audit_retention(singleton,retention_days) VALUES (true,90) ON CONFLICT DO NOTHING'))
        conn.execute(text('INSERT INTO witsml_dev_schema_version(version) VALUES (2) ON CONFLICT DO NOTHING'))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_channel_references (
            well_id integer NOT NULL, wellbore_uid text NOT NULL, log_uid text NOT NULL, mnemonic text NOT NULL,
            global_mnemonic text NOT NULL, property_uuid uuid NOT NULL, property_type text NOT NULL,
            property_title text NOT NULL, company_uuid uuid NOT NULL, company_type text NOT NULL,
            company_title text NOT NULL, evidence text NOT NULL, verified boolean NOT NULL DEFAULT false,
            PRIMARY KEY(well_id,wellbore_uid,log_uid,mnemonic),
            FOREIGN KEY(well_id,wellbore_uid,log_uid,mnemonic)
              REFERENCES witsml_dev_curves(well_id,wellbore_uid,log_uid,mnemonic))'''))
        conn.execute(text('INSERT INTO witsml_dev_schema_version(version) VALUES (3) ON CONFLICT DO NOTHING'))
        for column, definition in (
            ('operation', 'text'), ('wml_type', 'text'), ('result_code', 'text'),
            ('sample_count', 'integer NOT NULL DEFAULT 0'),
        ):
            conn.execute(text(f'ALTER TABLE witsml_dev_access_audit ADD COLUMN IF NOT EXISTS {column} {definition}'))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml_dev_activity_config (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            timeout_seconds integer NOT NULL DEFAULT 300 CHECK (timeout_seconds BETWEEN 5 AND 86400))'''))
        conn.execute(text('INSERT INTO witsml_dev_activity_config(singleton,timeout_seconds) VALUES (true,300) ON CONFLICT DO NOTHING'))
        conn.execute(text('CREATE INDEX IF NOT EXISTS witsml_dev_access_client_time ON witsml_dev_access_audit(client_id,occurred_at DESC)'))
        conn.execute(text('INSERT INTO witsml_dev_schema_version(version) VALUES (4) ON CONFLICT DO NOTHING'))


def rollback_dev_activity(engine):
    """Never discard recorded operation outcomes or a custom timeout."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'witsml-dev-schema'})
        timeout = conn.execute(text('SELECT timeout_seconds FROM witsml_dev_activity_config WHERE singleton=true FOR UPDATE')).scalar_one()
        recorded = conn.execute(text('''SELECT 1 FROM witsml_dev_access_audit
            WHERE operation IS NOT NULL OR wml_type IS NOT NULL OR result_code IS NOT NULL OR sample_count<>0 LIMIT 1''')).first()
        if timeout != 300 or recorded:
            raise ValueError('Activity configuration or recorded SOAP outcomes would be lost')
        conn.execute(text('DROP INDEX witsml_dev_access_client_time'))
        conn.execute(text('DROP TABLE witsml_dev_activity_config'))
        for column in ('sample_count', 'result_code', 'wml_type', 'operation'):
            conn.execute(text(f'ALTER TABLE witsml_dev_access_audit DROP COLUMN {column}'))
        conn.execute(text('DELETE FROM witsml_dev_schema_version WHERE version=4'))


def rollback_dev_retention(engine):
    """Roll back only the optional retention policy, never configuration/audit data."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'witsml-dev-schema'})
        days = conn.execute(text('SELECT retention_days FROM witsml_dev_audit_retention WHERE singleton=true FOR UPDATE')).scalar_one()
        if days != 90:
            raise ValueError('Restore default retention before rollback; custom policy would be lost')
        conn.execute(text('DROP TABLE witsml_dev_audit_retention'))
        conn.execute(text('DELETE FROM witsml_dev_schema_version WHERE version=2'))


def rollback_dev_channel_references(engine):
    """Never discard configured references during a development rollback."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'witsml-dev-schema'})
        if conn.execute(text('SELECT 1 FROM witsml21_dev_channel_references LIMIT 1')).first():
            raise ValueError('Channel reference records exist; rollback would discard configuration')
        conn.execute(text('DROP TABLE witsml21_dev_channel_references'))
        conn.execute(text('DELETE FROM witsml_dev_schema_version WHERE version=3'))


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS).hex()


def set_client(conn, username, password):
    if not username or len(password) < 16:
        raise ValueError('Username and password of at least 16 characters are required')
    salt = os.urandom(16).hex()
    conn.execute(text('''INSERT INTO witsml_dev_clients(username,salt,password_hash,active)
        VALUES (:u,:s,:p,true) ON CONFLICT(username) DO UPDATE SET salt=:s,password_hash=:p,active=true'''),
        {'u': username, 's': salt, 'p': password_hash(password, salt)})


def authenticate(engine, header):
    require_dev(engine)
    try:
        scheme, encoded = header.split(' ', 1)
        if scheme.lower() != 'basic':
            return None
        user, password = base64.b64decode(encoded, validate=True).decode().split(':', 1)
    except (ValueError, UnicodeDecodeError):
        return None
    with engine.connect() as conn:
        row = conn.execute(text('SELECT salt,password_hash,active FROM witsml_dev_clients WHERE username=:u'), {'u': user}).mappings().first()
    if not row or not row['active']:
        return None
    return user if hmac.compare_digest(password_hash(password, row['salt']), row['password_hash']) else None


def active_credential_stamp(engine, user):
    """Opaque in-memory session stamp; changes on rotation or revocation."""
    require_dev(engine)
    with engine.connect() as conn:
        row = conn.execute(text('''SELECT salt,password_hash FROM witsml_dev_clients
            WHERE username=:u AND active=true'''), {'u': user}).first()
    return row[0] + ':' + row[1] if row else None


def allowed_wells(engine, user):
    require_dev(engine)
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(text('''SELECT wr.well_id FROM witsml_dev_well_rigs wr
            JOIN witsml_dev_grants g ON g.rig_id=wr.rig_id WHERE g.username=:u'''), {'u': user})}


def active_rig_grants(engine, user):
    """Return current grants only for an active development client."""
    require_dev(engine)
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(text('''SELECT g.rig_id FROM witsml_dev_grants g
            JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true WHERE g.username=:u'''), {'u': user})}
