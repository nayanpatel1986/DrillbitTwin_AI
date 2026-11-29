"""One-time importer for legacy InfluxDB telemetry into TimescaleDB."""

import json
import os

import pandas as pd
import psycopg2
from influxdb_client import InfluxDBClient
from psycopg2.extras import execute_values

from database import ensure_timescale_schema


MEASUREMENTS = ("modbus", "realtime_drilling", "witsml")
TAG_COLUMNS = {"device_name", "device_type", "host", "name", "rig_id", "slave_id", "type"}
INTERNAL_COLUMNS = {"result", "table", "_start", "_stop", "_measurement"}


def _native(value):
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    return value


def migrate():
    ensure_timescale_schema()
    influx_url = os.getenv("LEGACY_INFLUX_URL", "http://127.0.0.1:18086")
    token = os.environ["INFLUXDB_TOKEN"]
    org = os.getenv("INFLUXDB_ORG", "nov_rig")
    bucket = os.getenv("INFLUXDB_BUCKET", "rig_data")
    database_url = os.environ["DATABASE_URL"]
    total = 0

    with InfluxDBClient(url=influx_url, token=token, org=org, timeout=300_000) as influx:
        with psycopg2.connect(database_url) as postgres:
            for measurement in MEASUREMENTS:
                query = f'''
                    from(bucket: "{bucket}")
                    |> range(start: 0)
                    |> filter(fn: (r) => r._measurement == "{measurement}")
                    |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
                    |> sort(columns: ["_time"])
                '''
                frames = influx.query_api().query_data_frame(query=query, org=org)
                if not isinstance(frames, list):
                    frames = [frames]
                values = []
                for frame in frames:
                    if frame is None or frame.empty:
                        continue
                    for row in frame.to_dict(orient="records"):
                        timestamp = row.pop("_time", None)
                        if timestamp is None:
                            continue
                        tags = {key: _native(row.pop(key)) for key in list(row) if key in TAG_COLUMNS and not pd.isna(row[key])}
                        fields = {
                            key: _native(value) for key, value in row.items()
                            if key not in INTERNAL_COLUMNS and not key.startswith("_") and not pd.isna(value)
                        }
                        if fields:
                            values.append((timestamp, json.dumps(tags), json.dumps(fields)))
                if values:
                    with postgres.cursor() as cursor:
                        execute_values(
                            cursor,
                            f"INSERT INTO telemetry.{measurement} (time, tags, fields) VALUES %s",
                            values,
                            template="(%s, %s::jsonb, %s::jsonb)",
                            page_size=1000,
                        )
                    postgres.commit()
                total += len(values)
                print(f"TIMESCALE MIGRATION: {measurement}: {len(values)} rows", flush=True)
    print(f"TIMESCALE MIGRATION: imported {total} legacy rows", flush=True)
    return total


if __name__ == "__main__":
    migrate()
