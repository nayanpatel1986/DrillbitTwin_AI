"""Manual, explicitly labelled synthetic readings for the isolated SLB trial."""
import argparse
import json
import math
import os
from datetime import datetime, timezone

from sqlalchemy import create_engine, text

DB = 'postgresql://witsmltest@127.0.0.1:25432/postgres'
parser = argparse.ArgumentParser()
parser.add_argument('--value', type=float)
parser.add_argument('--confirm-synthetic', action='store_true')
parser.add_argument('--purge-trial-samples', action='store_true')
args = parser.parse_args()
if os.getenv('WITSML_DEV_DATABASE_URL') != DB or not args.confirm_synthetic:
    raise SystemExit('Explicit synthetic confirmation and disposable DB URL are required')
if args.purge_trial_samples == (args.value is not None):
    raise SystemExit('Supply exactly one of --value or --purge-trial-samples')
if args.value is not None and not math.isfinite(args.value):
    raise SystemExit('A finite numeric test value is required')

engine = create_engine(DB)
with engine.begin() as conn:
    if args.purge_trial_samples:
        count = conn.execute(text("DELETE FROM telemetry.modbus WHERE tags->>'trial_source'='slb-synthetic-manual'"))
        print(f'Removed {count.rowcount} explicitly labelled synthetic trial rows')
    else:
        instant = datetime.now(timezone.utc)
        tags = {'device_name': 'synthetic-device', 'trial_source': 'slb-synthetic-manual'}
        fields = {'LOAD_KN': args.value}
        conn.execute(text('''INSERT INTO telemetry.modbus(time,tags,fields)
            VALUES (:instant, CAST(:tags AS jsonb), CAST(:fields AS jsonb))'''),
            {'instant': instant, 'tags': json.dumps(tags), 'fields': json.dumps(fields)})
        print(f'Inserted SYNTHETIC LOAD_KN={args.value} kN at {instant.isoformat()}')
engine.dispose()
