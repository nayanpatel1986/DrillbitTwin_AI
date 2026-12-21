"""Review or provision one isolated, rig-scoped read-only trial client."""
import argparse
import getpass
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.witsml_dev_access import DEV_DB, set_client

parser = argparse.ArgumentParser()
actions = parser.add_mutually_exclusive_group()
actions.add_argument('--create', action='store_true')
actions.add_argument('--revoke', action='store_true')
args = parser.parse_args()
if os.getenv('WITSML_DEV_DATABASE_URL') != DEV_DB:
    raise SystemExit('Disposable development database URL is required')

username, rig = 'slb-trial-synthetic', 'rig-b'
engine = create_engine(DEV_DB)
with engine.begin() as conn:
    wells = conn.execute(text('''SELECT w.id,w.name FROM witsml_dev_well_rigs wr
        JOIN wells w ON w.id=wr.well_id WHERE wr.rig_id=:rig'''), {'rig': rig}).all()
    if len(wells) != 1 or wells[0][1] != 'Synthetic Second Well':
        raise SystemExit('Trial rig does not contain exactly the expected synthetic well')
    existing = conn.execute(text('SELECT active FROM witsml_dev_clients WHERE username=:user'),
                            {'user': username}).first()
    if args.create:
        if existing:
            raise SystemExit('Client already exists; rotate/revoke through administrator controls')
        password = getpass.getpass('New synthetic SLB trial password (minimum 16 characters): ')
        confirm = getpass.getpass('Repeat password: ')
        if password != confirm:
            raise SystemExit('Passwords did not match')
        set_client(conn, username, password)
        conn.execute(text('INSERT INTO witsml_dev_grants(username,rig_id) VALUES (:user,:rig)'),
                     {'user': username, 'rig': rig})
        print(f'Created {username}: only {rig}/well-{wells[0][0]}. Password was not printed.')
    elif args.revoke:
        if not existing:
            raise SystemExit('Client does not exist')
        conn.execute(text('UPDATE witsml_dev_clients SET active=false WHERE username=:user'),
                     {'user': username})
        print(f'Revoked {username}; stored audit rows and configuration were preserved.')
    else:
        print(f'Review: {rig} contains only well-{wells[0][0]} ({wells[0][1]}).')
        print(f'Client {username}: {"active" if existing and existing[0] else "revoked" if existing else "not created"}.')
engine.dispose()
