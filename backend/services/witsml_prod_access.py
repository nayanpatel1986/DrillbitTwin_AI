"""Read-only WITSML identities for a reviewed production or disposable rig copy.

The development module remains untouched and guarded to its fixed test DB.
"""
import base64
import hashlib
import hmac
import os
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine, text

DEV_DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
COPY_DB = 'postgresql://witsmltest@127.0.0.1:25432/witsml_prod_upgrade_20261210'
ITERATIONS = 310000
WITSML_SETTINGS = ('WITSML_ADMIN_ENABLED', 'WITSML_SERVICE_CONTEXT',
                   'WITSML_SERVER_PUBLIC_ENDPOINT', 'WITSML_SERVER_WSDL',
                   'WITSML_SERVER_CERT', 'WITSML_SERVER_KEY', 'WITSML_SERVER_CA')


def refresh_settings_from_config(path):
    """Reload only WITSML settings for a launcher-managed backend restart."""
    config = Path(path)
    if not config.is_file():
        return
    values = dotenv_values(config)
    for key in WITSML_SETTINGS:
        value = values.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def database_url():
    url = os.getenv('DATABASE_URL', '')
    if not url or url == DEV_DB:
        raise RuntimeError('Production WITSML cannot use the development database')
    if os.getenv('WITSML_SERVICE_CONTEXT') == 'disposable-test':
        if url != COPY_DB or os.getenv('DRILLBIT_TEST_NO_PLC') != '1':
            raise RuntimeError('Disposable WITSML test requires the isolated rig copy and no-PLC flag')
    elif os.getenv('WITSML_SERVICE_CONTEXT') == 'production':
        if os.getenv('ENV') != 'production' or '127.0.0.1:15432/' not in url:
            raise RuntimeError('Production WITSML requires the launcher database and production environment')
    else:
        raise RuntimeError('WITSML service context is not configured')
    return url


def engine_for_service():
    return create_engine(database_url(), pool_size=2, max_overflow=0, pool_pre_ping=True)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS).hex()


def set_client(conn, username, password):
    if not username or len(password) < 16:
        raise ValueError('Username and password of at least 16 characters are required')
    salt = os.urandom(16).hex()
    conn.execute(text('''INSERT INTO witsml_dev_clients(username,salt,password_hash,active)
        VALUES (:u,:s,:p,true) ON CONFLICT(username) DO UPDATE
        SET salt=:s,password_hash=:p,active=true'''),
        {'u': username, 's': salt, 'p': password_hash(password, salt)})


def authenticate(engine, header):
    try:
        scheme, encoded = header.split(' ', 1)
        if scheme.lower() != 'basic':
            return None
        user, password = base64.b64decode(encoded, validate=True).decode().split(':', 1)
    except (ValueError, UnicodeDecodeError):
        return None
    with engine.connect() as conn:
        row = conn.execute(text('SELECT salt,password_hash,active FROM witsml_dev_clients WHERE username=:u'),
                           {'u': user}).mappings().first()
    if not row or not row['active']:
        return None
    return user if hmac.compare_digest(password_hash(password, row['salt']), row['password_hash']) else None


def allowed_wells(engine, user):
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(text('''SELECT wr.well_id FROM witsml_dev_well_rigs wr
            JOIN witsml_dev_grants g ON g.rig_id=wr.rig_id
            JOIN witsml_dev_clients c ON c.username=g.username AND c.active=true
            WHERE g.username=:u'''), {'u': user})}
