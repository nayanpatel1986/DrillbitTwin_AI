"""Experimental, explicit opt-in change journal for the disposable dev DB only.

The transaction advisory lock serializes captured writes before allocating an
event number and remains held until commit/rollback. This can block acquisition;
it is not suitable for installation on the rig without load and failure testing.
"""
from sqlalchemy import text

DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'


def _assert_dev(engine):
    if engine.url.render_as_string(hide_password=False) != DEV_DB:
        raise ValueError('Change journal may only be installed in the isolated development database')


def install_dev_changefeed(engine):
    _assert_dev(engine)
    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS telemetry.witsml_dev_changes (
            id bigserial PRIMARY KEY, operation text NOT NULL,
            before_row jsonb, after_row jsonb
        )'''))
        conn.execute(text('''CREATE OR REPLACE FUNCTION telemetry.witsml_dev_record_change()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_advisory_xact_lock(722041, 1411);
            INSERT INTO telemetry.witsml_dev_changes(operation, before_row, after_row)
            VALUES (TG_OP,
                CASE WHEN TG_OP IN ('UPDATE','DELETE') THEN to_jsonb(OLD) ELSE NULL END,
                CASE WHEN TG_OP IN ('INSERT','UPDATE') THEN to_jsonb(NEW) ELSE NULL END);
            IF TG_OP = 'DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
        END $$'''))
        conn.execute(text('DROP TRIGGER IF EXISTS witsml_dev_change ON telemetry.modbus'))
        conn.execute(text('''CREATE TRIGGER witsml_dev_change AFTER INSERT OR UPDATE OR DELETE
            ON telemetry.modbus FOR EACH ROW EXECUTE FUNCTION telemetry.witsml_dev_record_change()'''))


def fetch_changes(engine, after=0, limit=100):
    _assert_dev(engine)
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        raise ValueError('Invalid change cursor')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError('Invalid page limit')
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(text('''
            SELECT id, operation, before_row, after_row FROM telemetry.witsml_dev_changes
            WHERE id > :after ORDER BY id LIMIT :limit
        '''), {'after': after, 'limit': limit}).mappings()]
