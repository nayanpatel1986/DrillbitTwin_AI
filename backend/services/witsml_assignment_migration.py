"""Explicit assignment migration; never runs automatically on production startup."""
from sqlalchemy import text


def allow_open_assignments(connection, *, temporary=False):
    table = 'pg_temp.witsml_well_assignments' if temporary else 'public.witsml_well_assignments'
    connection.execute(text(f'ALTER TABLE {table} ALTER COLUMN ends_at DROP NOT NULL'))


def rollback_open_assignments(connection, *, temporary=False):
    table = 'pg_temp.witsml_well_assignments' if temporary else 'public.witsml_well_assignments'
    # SET NOT NULL fails atomically if an open assignment still exists.
    connection.execute(text(f'ALTER TABLE {table} ALTER COLUMN ends_at SET NOT NULL'))
