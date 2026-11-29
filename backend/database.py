from sqlalchemy import create_engine, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import os

# Default to the docker service name 'postgres'
# Connection string: postgresql://user:password@host:port/dbname
SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL")

if not SQLALCHEMY_DATABASE_URL:
    # Build from components if partials exist, otherwise fail
    user = os.getenv("POSTGRES_USER")
    password = os.getenv("POSTGRES_PASSWORD")
    db = os.getenv("POSTGRES_DB", "rig_manager")
    host = os.getenv("POSTGRES_HOST", "postgres")
    port = os.getenv("POSTGRES_PORT", "5432")
    
    if user and password:
        SQLALCHEMY_DATABASE_URL = f"postgresql://{user}:{password}@{host}:{port}/{db}"
    else:
        raise RuntimeError(
            "DATABASE_URL or POSTGRES_USER/PASSWORD environment variables must be set. "
            "Insecure defaults have been removed for safety."
        )

# If running locally (not in docker) efficiently, we might need localhost
# SQLALCHEMY_DATABASE_URL = "postgresql://admin:password123@localhost:5432/rig_manager"

engine = create_engine(SQLALCHEMY_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def ensure_well_gto_schema():
    """Add the two Well reference columns for existing PostgreSQL deployments."""
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("ALTER TABLE wells ADD COLUMN IF NOT EXISTS rig_id VARCHAR"))
            connection.execute(text("ALTER TABLE wells ADD COLUMN IF NOT EXISTS planned_td FLOAT"))
            connection.execute(text("ALTER TABLE wells ADD COLUMN IF NOT EXISTS active_gto_id INTEGER"))


TELEMETRY_MEASUREMENTS = ("modbus", "realtime_drilling", "witsml")


def ensure_timescale_schema(require_extension=None):
    """Create the telemetry hypertables used by Telegraf and analytics queries."""
    if engine.dialect.name != "postgresql":
        return False

    if require_extension is None:
        require_extension = os.getenv("TIMESCALE_REQUIRED", "true").lower() == "true"

    extension_ready = False
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
        extension_ready = True
    except Exception:
        if require_extension:
            raise RuntimeError(
                "TimescaleDB extension is required but is not installed or preloaded."
            )

    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS telemetry"))
        for measurement in TELEMETRY_MEASUREMENTS:
            connection.execute(text(f'''CREATE TABLE IF NOT EXISTS telemetry.{measurement} (
                time TIMESTAMPTZ NOT NULL,
                tags JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                fields JSONB NOT NULL DEFAULT '{{}}'::jsonb
            )'''))
            connection.execute(text(
                f"CREATE INDEX IF NOT EXISTS ix_{measurement}_time "
                f"ON telemetry.{measurement} (time DESC)"
            ))
            connection.execute(text(
                f"CREATE INDEX IF NOT EXISTS ix_{measurement}_device "
                f"ON telemetry.{measurement} ((tags->>'device_name'), time DESC)"
            ))
            if extension_ready:
                connection.execute(text(
                    f"SELECT create_hypertable('telemetry.{measurement}', "
                    "'time', if_not_exists => TRUE, migrate_data => TRUE)"
                ))
    return extension_ready

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
