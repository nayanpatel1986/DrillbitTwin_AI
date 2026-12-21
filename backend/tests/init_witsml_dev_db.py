"""Initialize only the dedicated local WITSML development database."""
import os
import sys

if os.environ.get('DATABASE_URL') != 'postgresql://witsmltest@127.0.0.1:25432/postgres':
    raise SystemExit('Refusing to initialize a non-development database')

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from sqlalchemy import text
from database import Base, engine
import db_models  # noqa: F401
from services.witsml_dev_access import install_dev_access

Base.metadata.create_all(engine)
install_dev_access(engine)
with engine.begin() as connection:
    connection.execute(text('CREATE SCHEMA IF NOT EXISTS telemetry'))
    connection.execute(text('CREATE TABLE IF NOT EXISTS telemetry.modbus ('
                            'time timestamptz NOT NULL, tags jsonb NOT NULL, fields jsonb NOT NULL)'))
print('Initialized dedicated WITSML development database')
