"""Explicit, disposable-database-only identity catalog for ETP development."""
from uuid import uuid4

from sqlalchemy import text

from services.witsml_dev_access import require_dev


def install_well_discovery(engine):
    """Install an opt-in registry in the dedicated development database only."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_well_resources (
            well_id integer PRIMARY KEY, object_uuid uuid NOT NULL UNIQUE,
            rig_id text NOT NULL, name text NOT NULL, status text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            revision bigint NOT NULL DEFAULT 1, deleted_at timestamptz)'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_well() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF TG_OP='DELETE' THEN
                UPDATE witsml21_dev_well_resources SET deleted_at=clock_timestamp(),
                    changed_at=clock_timestamp(), revision=revision+1
                    WHERE well_id=OLD.id AND deleted_at IS NULL;
                RETURN OLD;
            END IF;
            IF NEW.name IS DISTINCT FROM OLD.name OR NEW.status IS DISTINCT FROM OLD.status THEN
                UPDATE witsml21_dev_well_resources SET name=NEW.name,status=NEW.status,
                    changed_at=clock_timestamp(),revision=revision+1
                    WHERE well_id=NEW.id AND deleted_at IS NULL;
            END IF;
            RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_well ON wells'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_well AFTER UPDATE OR DELETE ON wells
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_well()'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_binding() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF TG_OP='DELETE' THEN
                UPDATE witsml21_dev_well_resources SET deleted_at=clock_timestamp(),
                    changed_at=clock_timestamp(), revision=revision+1
                    WHERE well_id=OLD.well_id AND deleted_at IS NULL;
                RETURN OLD;
            END IF;
            IF NEW.rig_id IS DISTINCT FROM OLD.rig_id THEN
                UPDATE witsml21_dev_well_resources SET rig_id=NEW.rig_id,
                    changed_at=clock_timestamp(),revision=revision+1
                    WHERE well_id=NEW.well_id AND deleted_at IS NULL;
            END IF;
            RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_binding ON witsml_dev_well_rigs'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_binding AFTER UPDATE OR DELETE ON witsml_dev_well_rigs
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_binding()'''))


def publish_well(engine, well_id):
    """Explicitly publish a configured test well; timestamps start at publication."""
    require_dev(engine)
    with engine.begin() as conn:
        row = conn.execute(text('''SELECT w.name,w.status,r.rig_id FROM wells w
            JOIN witsml_dev_well_rigs r ON r.well_id=w.id WHERE w.id=:id'''), {'id': well_id}).mappings().first()
        if not row:
            raise ValueError('Configured well and rig binding required')
        conn.execute(text('''INSERT INTO witsml21_dev_well_resources(well_id,object_uuid,rig_id,name,status)
            VALUES (:id,CAST(:uuid AS uuid),:rig,:name,:status) ON CONFLICT(well_id) DO NOTHING'''),
            {'id': well_id, 'uuid': str(uuid4()), 'rig': row['rig_id'], 'name': row['name'], 'status': row['status']})
        resource = conn.execute(text('SELECT object_uuid,deleted_at FROM witsml21_dev_well_resources WHERE well_id=:id'), {'id': well_id}).first()
        if resource.deleted_at is not None:
            raise ValueError('Deleted publication identity cannot be silently reused')
        return str(resource.object_uuid)


def install_wellbore_discovery(engine):
    """Install Wellbore lifecycle tracking only in the disposable database."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_bore_resources (
            well_id integer NOT NULL, bore_uid text NOT NULL, object_uuid uuid NOT NULL UNIQUE,
            name text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), revision bigint NOT NULL DEFAULT 1,
            deleted_at timestamptz, PRIMARY KEY(well_id,bore_uid))'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_bore() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP='DELETE' THEN
            UPDATE witsml21_dev_bore_resources SET deleted_at=clock_timestamp(),
              changed_at=clock_timestamp(),revision=revision+1
              WHERE well_id=OLD.well_id AND bore_uid=OLD.uid AND deleted_at IS NULL;
            RETURN OLD;
          END IF;
          IF NEW.well_id IS DISTINCT FROM OLD.well_id OR NEW.uid IS DISTINCT FROM OLD.uid THEN
            RAISE EXCEPTION 'Wellbore identity cannot be changed in place';
          END IF;
          IF NEW.name IS DISTINCT FROM OLD.name THEN
            UPDATE witsml21_dev_bore_resources SET name=NEW.name,changed_at=clock_timestamp(),revision=revision+1
              WHERE well_id=NEW.well_id AND bore_uid=NEW.uid AND deleted_at IS NULL;
          END IF;
          RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_bore ON witsml_dev_wellbores'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_bore AFTER UPDATE OR DELETE ON witsml_dev_wellbores
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_bore()'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_bore_parent() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF NEW.name IS DISTINCT FROM OLD.name OR NEW.status IS DISTINCT FROM OLD.status OR
             NEW.rig_id IS DISTINCT FROM OLD.rig_id OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
            UPDATE witsml21_dev_bore_resources SET changed_at=clock_timestamp(),revision=revision+1,
              deleted_at=CASE WHEN NEW.deleted_at IS NOT NULL THEN clock_timestamp() ELSE deleted_at END
              WHERE well_id=NEW.well_id AND deleted_at IS NULL;
          END IF;
          RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_bore_parent ON witsml21_dev_well_resources'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_bore_parent AFTER UPDATE ON witsml21_dev_well_resources
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_bore_parent()'''))


def publish_wellbore(engine, well_id, bore_uid):
    require_dev(engine)
    with engine.begin() as conn:
        row = conn.execute(text('''SELECT b.name FROM witsml_dev_wellbores b
            JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id AND w.deleted_at IS NULL
            WHERE b.well_id=:well AND b.uid=:bore'''), {'well': well_id, 'bore': bore_uid}).first()
        if not row:
            raise ValueError('Configured Wellbore and published parent Well required')
        conn.execute(text('''INSERT INTO witsml21_dev_bore_resources(well_id,bore_uid,object_uuid,name)
            VALUES (:well,:bore,CAST(:uuid AS uuid),:name) ON CONFLICT(well_id,bore_uid) DO NOTHING'''),
            {'well': well_id, 'bore': bore_uid, 'uuid': str(uuid4()), 'name': row.name})
        result = conn.execute(text('''SELECT object_uuid,deleted_at FROM witsml21_dev_bore_resources
            WHERE well_id=:well AND bore_uid=:bore'''), {'well': well_id, 'bore': bore_uid}).first()
        if result.deleted_at is not None:
            raise ValueError('Deleted Wellbore publication identity cannot be silently reused')
        return str(result.object_uuid)


def install_log_discovery(engine):
    """Install Log tracking only in the dedicated development database."""
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_log_resources (
            well_id integer NOT NULL, bore_uid text NOT NULL, log_uid text NOT NULL,
            object_uuid uuid NOT NULL UNIQUE, name text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), revision bigint NOT NULL DEFAULT 1,
            deleted_at timestamptz, PRIMARY KEY(well_id,bore_uid,log_uid))'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_log() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP='DELETE' THEN
            UPDATE witsml21_dev_log_resources SET deleted_at=clock_timestamp(),changed_at=clock_timestamp(),revision=revision+1
              WHERE well_id=OLD.well_id AND bore_uid=OLD.wellbore_uid AND log_uid=OLD.uid AND deleted_at IS NULL;
            RETURN OLD;
          END IF;
          IF NEW.well_id IS DISTINCT FROM OLD.well_id OR NEW.wellbore_uid IS DISTINCT FROM OLD.wellbore_uid OR NEW.uid IS DISTINCT FROM OLD.uid THEN
            RAISE EXCEPTION 'Log identity cannot be changed in place';
          END IF;
          IF NEW.name IS DISTINCT FROM OLD.name THEN
            UPDATE witsml21_dev_log_resources SET name=NEW.name,changed_at=clock_timestamp(),revision=revision+1
              WHERE well_id=NEW.well_id AND bore_uid=NEW.wellbore_uid AND log_uid=NEW.uid AND deleted_at IS NULL;
          END IF;
          RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_log ON witsml_dev_logs'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_log AFTER UPDATE OR DELETE ON witsml_dev_logs
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_log()'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION witsml21_dev_track_log_parent() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF NEW.name IS DISTINCT FROM OLD.name OR NEW.changed_at IS DISTINCT FROM OLD.changed_at OR
             NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
            UPDATE witsml21_dev_log_resources SET changed_at=clock_timestamp(),revision=revision+1,
              deleted_at=CASE WHEN NEW.deleted_at IS NOT NULL THEN clock_timestamp() ELSE deleted_at END
              WHERE well_id=NEW.well_id AND bore_uid=NEW.bore_uid AND deleted_at IS NULL;
          END IF;
          RETURN NEW;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml21_dev_track_log_parent ON witsml21_dev_bore_resources'))
        conn.execute(text('''CREATE TRIGGER witsml21_dev_track_log_parent AFTER UPDATE ON witsml21_dev_bore_resources
            FOR EACH ROW EXECUTE FUNCTION witsml21_dev_track_log_parent()'''))


def publish_log(engine, well_id, bore_uid, log_uid):
    require_dev(engine)
    with engine.begin() as conn:
        row = conn.execute(text('''SELECT l.name FROM witsml_dev_logs l
            JOIN witsml21_dev_bore_resources b ON b.well_id=l.well_id AND b.bore_uid=l.wellbore_uid AND b.deleted_at IS NULL
            JOIN witsml21_dev_well_resources w ON w.well_id=b.well_id AND w.deleted_at IS NULL
            WHERE l.well_id=:well AND l.wellbore_uid=:bore AND l.uid=:log'''),
            {'well':well_id,'bore':bore_uid,'log':log_uid}).first()
        if not row:
            raise ValueError('Configured Log and published parent Wellbore required')
        params = {'well':well_id,'bore':bore_uid,'log':log_uid,'uuid':str(uuid4()),'name':row.name}
        conn.execute(text('''INSERT INTO witsml21_dev_log_resources(well_id,bore_uid,log_uid,object_uuid,name)
            VALUES (:well,:bore,:log,CAST(:uuid AS uuid),:name) ON CONFLICT(well_id,bore_uid,log_uid) DO NOTHING'''), params)
        result = conn.execute(text('''SELECT object_uuid,deleted_at FROM witsml21_dev_log_resources
            WHERE well_id=:well AND bore_uid=:bore AND log_uid=:log'''), params).first()
        if result.deleted_at is not None:
            raise ValueError('Deleted Log publication identity cannot be silently reused')
        return str(result.object_uuid)


def install_catalog(engine):
    require_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS witsml21_dev_identities (
            kind text NOT NULL CHECK (kind IN ('Well','Wellbore','Log')),
            well_id integer NOT NULL REFERENCES witsml_dev_well_rigs(well_id),
            bore_uid text NOT NULL DEFAULT '', log_uid text NOT NULL DEFAULT '',
            object_uuid uuid NOT NULL UNIQUE, created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (kind,well_id,bore_uid,log_uid),
            CHECK ((kind='Well' AND bore_uid='' AND log_uid='') OR
                   (kind='Wellbore' AND bore_uid<>'' AND log_uid='') OR
                   (kind='Log' AND bore_uid<>'' AND log_uid<>'')))'''))


def register(engine, kind, well_id, bore_uid='', log_uid=''):
    """Create one stable publication ID after verifying its configured parent."""
    require_dev(engine)
    with engine.begin() as conn:
        params = {'kind': kind, 'well': well_id, 'bore': bore_uid, 'log': log_uid}
        if kind == 'Well':
            exists = conn.execute(text('SELECT 1 FROM witsml_dev_well_rigs WHERE well_id=:well'), params).first()
        elif kind == 'Wellbore':
            exists = conn.execute(text('SELECT 1 FROM witsml_dev_wellbores WHERE well_id=:well AND uid=:bore'), params).first()
        elif kind == 'Log':
            exists = conn.execute(text('SELECT 1 FROM witsml_dev_logs WHERE well_id=:well AND wellbore_uid=:bore AND uid=:log'), params).first()
        else:
            raise ValueError('Unsupported publication object type')
        if not exists:
            raise ValueError('Publication object does not exist in configuration')
        params['uuid'] = str(uuid4())
        conn.execute(text('''INSERT INTO witsml21_dev_identities(kind,well_id,bore_uid,log_uid,object_uuid)
            VALUES (:kind,:well,:bore,:log,CAST(:uuid AS uuid))
            ON CONFLICT(kind,well_id,bore_uid,log_uid) DO NOTHING'''), params)
        return str(conn.execute(text('''SELECT object_uuid FROM witsml21_dev_identities
            WHERE kind=:kind AND well_id=:well AND bore_uid=:bore AND log_uid=:log'''), params).scalar_one())
