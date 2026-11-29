import json
import math
import re
from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from database import engine, ensure_timescale_schema
from services.telemetry_contract import DISCRETE_FIELDS, finite, record_quality


import threading
_LATEST_STATE = {}
_LATEST_LOCK = threading.Lock()


class TimescaleWrapper:
    """TimescaleDB-backed telemetry store with the application's existing API shape."""

    STALE_AFTER_SECONDS = 10
    MEASUREMENTS = {"realtime_drilling", "modbus", "witsml"}

    def __init__(self):
        self.extension_ready = ensure_timescale_schema()

    @staticmethod
    def _measurement(value):
        return value if value in TimescaleWrapper.MEASUREMENTS else "realtime_drilling"

    @staticmethod
    def _utc(value):
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Telemetry timestamps must include a timezone")
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _range_start(range_str):
        match = re.fullmatch(r"-?([0-9]+)([smhdwy])", str(range_str))
        if not match:
            match = re.fullmatch(r"([0-9]+)([smhdwy])", "5m")
        value, unit = int(match.group(1)), match.group(2)
        seconds = value * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}[unit]
        return datetime.now(timezone.utc) - timedelta(seconds=seconds)

    @staticmethod
    def _bucket_seconds(duration_seconds):
        if duration_seconds <= 5 * 60:
            return 0
        if duration_seconds <= 15 * 60:
            return 3
        if duration_seconds <= 60 * 60:
            return 10
        if duration_seconds <= 6 * 60 * 60:
            return 30
        if duration_seconds <= 24 * 60 * 60:
            return 120
        if duration_seconds <= 3 * 24 * 60 * 60:
            return 600
        if duration_seconds <= 7 * 24 * 60 * 60:
            return 1800
        if duration_seconds <= 30 * 24 * 60 * 60:
            return 7200
        if duration_seconds <= 90 * 24 * 60 * 60:
            return 21600
        return 43200

    @staticmethod
    def _append_latest_metadata(result, now, freshest_dt):
        result["_server_time"] = now.isoformat()
        result["_source_time"] = freshest_dt.isoformat() if freshest_dt else None
        statuses = [item["quality"] for item in result.get("_quality", {}).values()]
        result["_stale"] = not any(status == "LIVE" for status in statuses)
        result["_quality_state"] = (
            "LIVE" if statuses and all(status == "LIVE" for status in statuses)
            else "PARTIAL" if not result["_stale"]
            else "STALE" if statuses else "MISSING"
        )
        return result

    def _latest(self, measurement, device_name=None):
        measurement = self._measurement(measurement)
        where = "WHERE time >= now() - interval '365 days'"
        params = {}
        if device_name is not None:
            where += " AND tags->>'device_name' = :device_name"
            params["device_name"] = str(device_name)
        # Newest value of every field within the latest 5000 samples, picked inside PostgreSQL (one row per field) instead
        # of sending 5000 JSON rows to Python on every call. Same result; the old query remains as a fallback.
        try:
            rows = self._latest_rows_incremental(measurement, where, params, device_name)
        except Exception:
            statement = text(
                f"SELECT time, fields FROM telemetry.{measurement} {where} "
                "ORDER BY time DESC LIMIT 5000"
            )
            with engine.connect() as connection:
                rows = connection.execute(statement, params).mappings().all()

        result, freshest = {}, None
        now = datetime.now(timezone.utc)
        for row in rows:
            timestamp = self._utc(row["time"])
            freshest = max(freshest, timestamp) if freshest else timestamp
            fields = row["fields"] if isinstance(row["fields"], dict) else json.loads(row["fields"] or "{}")
            for field, value in fields.items():
                if field in result.get("_quality", {}):
                    continue
                status = record_quality(value, timestamp, now)
                result.setdefault("_quality", {})[field] = status
                if status["quality"] == "LIVE":
                    result[field] = value
                else:
                    status["last_value"] = value if finite(value) else None
                    result[field] = None
        if freshest:
            result["_time"] = freshest.isoformat()
        return self._append_latest_metadata(result, now, freshest)

    def _latest_rows_incremental(self, measurement, where, params, device_name):
        """Newest value of every field. A full scan of the latest 5000 samples (done inside PostgreSQL, one row per field) at
        most every 5 minutes; in between only the samples newer than the previous call are read. Read-only."""
        key = (measurement, device_name)
        with _LATEST_LOCK:
            st = _LATEST_STATE.get(key)
            now_s = datetime.now(timezone.utc)
            if st is None or (now_s - st["full_at"]).total_seconds() > 300:
                fast = text(
                    f"SELECT DISTINCT ON (item.key) t.time, item.key, item.value FROM "
                    f"(SELECT time, fields FROM telemetry.{measurement} {where} ORDER BY time DESC LIMIT 5000) t "
                    "CROSS JOIN LATERAL jsonb_each(t.fields::jsonb) AS item ORDER BY item.key, t.time DESC"
                )
                with engine.connect() as connection:
                    per_field = connection.execute(fast, params).mappings().all()
                per = {r["key"]: (r["value"], r["time"]) for r in per_field}
                st = {"per": per, "upto": max((t for _v, t in per.values()), default=None), "full_at": now_s}
            elif st["upto"] is not None:
                newer = text(
                    f"SELECT time, fields FROM telemetry.{measurement} {where} AND time > :upto ORDER BY time DESC LIMIT 5000"
                )
                with engine.connect() as connection:
                    recs = connection.execute(newer, dict(params, upto=st["upto"])).mappings().all()
                for rec in reversed(recs):                       # oldest first, so the newest value wins
                    vals = rec["fields"] if isinstance(rec["fields"], dict) else json.loads(rec["fields"] or "{}")
                    for k, v in vals.items():
                        st["per"][k] = (v, rec["time"])
                if recs:
                    st["upto"] = max(st["upto"], recs[0]["time"])
            _LATEST_STATE[key] = st
            return sorted(({"time": t, "fields": {k: v}} for k, (v, t) in st["per"].items()), key=lambda r: r["time"], reverse=True)

    def query_latest(self, measurement="realtime_drilling"):
        return self._latest(measurement)

    def query_sensors_latest(self, measurement="modbus"):
        return self._latest(measurement)

    def query_device_latest(self, device_name, measurement="modbus"):
        return self._latest(measurement, device_name)

    def _query_window(self, start, stop, measurement, fields=None, device_name=None):
        measurement = self._measurement(measurement)
        start, stop = self._utc(start), self._utc(stop)
        if stop <= start:
            raise ValueError("History requires start before stop")
        bucket = self._bucket_seconds((stop - start).total_seconds())
        params = {"start": start, "stop": stop}
        device_clause = ""
        if device_name is not None:
            device_clause = " AND tags->>'device_name' = :device_name"
            params["device_name"] = str(device_name)

        if not bucket:
            statement = text(
                f"SELECT time, fields FROM telemetry.{measurement} "
                "WHERE time >= :start AND time <= :stop" + device_clause + " ORDER BY time"
            )
            with engine.connect() as connection:
                records = connection.execute(statement, params).mappings().all()
            rows = []
            allowed = set(fields or [])
            for record in records:
                values = record["fields"] if isinstance(record["fields"], dict) else json.loads(record["fields"] or "{}")
                row = {"time": self._utc(record["time"]).isoformat(), "_sample_interval_ms": 0}
                row.update({key: value for key, value in values.items() if not allowed or key in allowed})
                rows.append(row)
            return rows

        params["bucket"] = f"{bucket} seconds"
        params["last_fields"] = list(DISCRETE_FIELDS)
        field_clause = ""
        if fields:
            field_clause = " AND item.key = ANY(:fields)"
            params["fields"] = list(fields)
        statement = text(
            f"SELECT date_bin(CAST(:bucket AS interval), time, TIMESTAMPTZ '1970-01-01') AS bucket, "
            "item.key, CASE WHEN item.key = ANY(:last_fields) THEN "
            "(array_agg(CASE WHEN item.value ~ '^-?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$' "
            "THEN item.value::double precision END ORDER BY time DESC))[1] ELSE "
            "AVG(CASE WHEN item.value ~ '^-?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$' "
            "THEN item.value::double precision END) END AS value "
            f"FROM telemetry.{measurement} CROSS JOIN LATERAL jsonb_each_text(fields) AS item "
            "WHERE time >= :start AND time <= :stop" + device_clause + field_clause +
            " GROUP BY bucket, item.key ORDER BY bucket"
        )
        with engine.connect() as connection:
            records = connection.execute(statement, params).mappings().all()
        merged = {}
        for record in records:
            if record["value"] is None:
                continue
            stamp = self._utc(record["bucket"]).isoformat()
            row = merged.setdefault(stamp, {"time": stamp, "_sample_interval_ms": bucket * 1000})
            row[record["key"]] = round(float(record["value"]), 2)
        return list(merged.values())

    def query_range(self, range_str="-5m", measurement="realtime_drilling", fields=None):
        stop = datetime.now(timezone.utc)
        return self._query_window(self._range_start(range_str), stop, measurement, fields)

    def query_custom_range(self, start_iso, stop_iso, measurement="realtime_drilling", fields=None):
        return self._query_window(start_iso, stop_iso, measurement, fields)

    def query_device_range(self, device_name, range_str="-1h", measurement="modbus", fields=None):
        stop = datetime.now(timezone.utc)
        return self._query_window(self._range_start(range_str), stop, measurement, fields, device_name)

    def query_data_frame(self, start, stop, measurement, fields=None):
        rows = self.query_custom_range(start, stop, measurement, fields)
        frame = pd.DataFrame(rows)
        if not frame.empty:
            frame.rename(columns={"time": "_time"}, inplace=True)
            frame.drop(columns=["_sample_interval_ms"], inplace=True, errors="ignore")
        return frame

    def delete_measurement_data(self, start_iso, stop_iso, measurement):
        measurement = self._measurement(measurement)
        with engine.begin() as connection:
            connection.execute(
                text(f"DELETE FROM telemetry.{measurement} WHERE time >= :start AND time < :stop"),
                {"start": self._utc(start_iso), "stop": self._utc(stop_iso)},
            )

    def delete_all_well_data(self, start_iso, stop_iso):
        for measurement in ("realtime_drilling", "modbus"):
            self.delete_measurement_data(start_iso, stop_iso, measurement)

    def write_values(self, measurement, timestamp, fields, tags=None):
        measurement = self._measurement(measurement)
        clean = {key: value for key, value in dict(fields).items() if value is not None and not (isinstance(value, float) and not math.isfinite(value))}
        with engine.begin() as connection:
            connection.execute(
                text(f"INSERT INTO telemetry.{measurement} (time, tags, fields) "
                     "VALUES (:time, CAST(:tags AS jsonb), CAST(:fields AS jsonb))"),
                {"time": self._utc(timestamp), "tags": json.dumps(tags or {}), "fields": json.dumps(clean)},
            )

    def write_dataframe(self, frame, measurement_name, tag_columns=None):
        tags_set = set(tag_columns or [])
        for timestamp, row in frame.iterrows():
            values = row.to_dict()
            tags = {key: values.pop(key) for key in list(values) if key in tags_set}
            self.write_values(measurement_name, timestamp, values, tags)
