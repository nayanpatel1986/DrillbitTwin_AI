"""File-import review workflow. This module never opens equipment connections."""
import csv
import io
import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from auth.router import get_current_user, require_operator_or_admin

FIELDS = {
    "cementing": ("pressure_psi", "rate_lpm", "density_g_cm3", "volume_m3", "water_lpm", "additive_lpm", "additive_l", "strokes", "rpm", "temperature_c"),
    "wireline": ("depth_m", "speed_m_min", "surface_kn", "downhole_kn", "gamma_api", "resistivity_ohm_m", "density_g_cm3", "porosity_pct", "caliper_in", "sp_mv", "sonic_us_ft", "ccl", "cbl", "temperature_c", "pressure_psi"),
}
STAGES = ("Pre-flush", "Spacer", "Lead slurry", "Tail slurry", "Displacement", "Plug bump", "Job completion")
router = APIRouter(prefix="/specialized", dependencies=[Depends(get_current_user)])


class Job(BaseModel):
    kind: Literal["cementing", "wireline"]
    rig: str = Field(min_length=1, max_length=100)
    well: str = Field(min_length=1, max_length=100)
    wellbore: str = Field(min_length=1, max_length=100)
    provider: str = Field(min_length=1, max_length=100)
    device: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    pass_number: int = Field(default=1, ge=1, le=1000)
    direction: Literal["Up", "Down", "Not recorded"] = "Not recorded"


class Import(BaseModel):
    csv_text: str = Field(min_length=1, max_length=2_000_000)


class Annotation(BaseModel):
    time: str
    stage: str = ""
    note: str = Field(default="", max_length=1000)


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError()
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError, AttributeError):
        raise HTTPException(422, "Supply ISO timestamps with an explicit timezone")


def read_csv(kind, source):
    reader = csv.DictReader(io.StringIO(source))
    fields = reader.fieldnames or []
    allowed = set(FIELDS[kind]) | {"time", "quality"}
    if "time" not in fields or not set(fields) & set(FIELDS[kind]) or len(fields) != len(set(fields)) or set(fields) - allowed:
        raise HTTPException(422, "Use the channel names and units shown on the dashboard")
    rows = {}
    try:
        for raw in reader:
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError()
            t = timestamp(raw["time"])
            quality = raw.get("quality", "unverified").strip().lower() or "unverified"
            if quality not in {"good", "bad", "missing", "unverified"}:
                raise ValueError()
            values = {k: float(raw[k]) for k in FIELDS[kind] if raw.get(k, "").strip()}
            if not all(math.isfinite(v) for v in values.values()) or t in rows:
                raise ValueError()
            rows[t] = {"time": t, "quality": quality, **values}
            if len(rows) > 10000:
                raise HTTPException(413, "At most 10,000 samples per import")
    except (ValueError, csv.Error):
        raise HTTPException(422, "Invalid sample, quality or duplicate timestamp")
    if not rows:
        raise HTTPException(422, "No data rows")
    return rows


def connect():
    path = os.getenv("SPECIALIZED_DB_PATH")
    if not path or not Path(path).is_absolute():
        raise HTTPException(503, "Specialized Services storage is not configured")
    db = sqlite3.connect(Path(path), timeout=4, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            db.executescript("""BEGIN IMMEDIATE;
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, metadata TEXT NOT NULL, state TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS samples(job TEXT NOT NULL, time TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(job,time));
              CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, job TEXT NOT NULL, time TEXT NOT NULL, payload TEXT NOT NULL);
              PRAGMA user_version=1; COMMIT;""")
        elif version != 1:
            raise HTTPException(503, "Unsupported Specialized Services database version")
        return db
    except BaseException:
        db.close()
        raise


def job_row(db, job):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    return {"id": row["id"], "kind": row["kind"], "state": row["state"], **json.loads(row["metadata"])}


@router.get("/jobs")
def jobs(kind: Literal["cementing", "wireline"], well: str = ""):
    with closing(connect()) as db:
        rows = db.execute("""SELECT id FROM jobs WHERE kind=? AND (?='' OR json_extract(metadata,'$.well')=?)
                            ORDER BY rowid DESC LIMIT 100""", (kind, well, well)).fetchall()
        return [job_row(db, row["id"]) for row in rows]


@router.post("/jobs", dependencies=[Depends(require_operator_or_admin)])
def create(body: Job):
    meta = body.model_dump()
    if any(isinstance(v, str) and not v.strip() for v in meta.values()):
        raise HTTPException(422, "Job identity fields cannot be blank")
    key = str(uuid4())
    with closing(connect()) as db:
        db.execute("INSERT INTO jobs VALUES(?,?,?,?)", (key, body.kind, json.dumps(meta), "draft"))
        return job_row(db, key)


@router.post("/jobs/{job}/{action}", dependencies=[Depends(require_operator_or_admin)])
def transition(job: str, action: Literal["start", "complete"]):
    before, after = ("draft", "recording") if action == "start" else ("recording", "complete")
    with closing(connect()) as db:
        if not db.execute("UPDATE jobs SET state=? WHERE id=? AND state=?", (after, job, before)).rowcount:
            job_row(db, job)
            raise HTTPException(409, "Job state does not permit this action")
        return job_row(db, job)


@router.post("/imports/{job}", dependencies=[Depends(require_operator_or_admin)])
def import_samples(job: str, body: Import):
    with closing(connect()) as db:
        samples = read_csv(job_row(db, job)["kind"], body.csv_text)
        db.execute("BEGIN IMMEDIATE")
        if job_row(db, job)["state"] != "recording":
            raise HTTPException(409, "Start the job before importing readings")
        existing = db.execute("SELECT COUNT(*) FROM samples WHERE job=?", (job,)).fetchone()[0]
        added = 0
        for t, sample in samples.items():
            payload = json.dumps(sample, sort_keys=True)
            prior = db.execute("SELECT payload FROM samples WHERE job=? AND time=?", (job, t)).fetchone()
            if prior:
                if prior[0] != payload:
                    raise HTTPException(409, "Conflicting sample at an existing timestamp; import rolled back")
            else:
                added += 1
                if existing + added > 100000:
                    raise HTTPException(413, "Job sample limit exceeded")
                db.execute("INSERT INTO samples VALUES(?,?,?)", (job, t, payload))
        db.commit()
        return {"added": added}


@router.post("/annotations/{job}", dependencies=[Depends(require_operator_or_admin)])
def annotate(job: str, body: Annotation):
    with closing(connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        row = job_row(db, job)
        if row["state"] != "recording":
            raise HTTPException(409, "Annotations require an open recording")
        if body.stage and (row["kind"] != "cementing" or body.stage not in STAGES):
            raise HTTPException(422, "Invalid stage")
        if not body.stage and not body.note.strip():
            raise HTTPException(422, "Enter a stage or remark")
        t = timestamp(body.time)
        db.execute("INSERT INTO notes VALUES(?,?,?,?)", (str(uuid4()), job, t, json.dumps({**body.model_dump(), "time": t})))
        db.commit()
        return {"saved": True}


def load_samples(db, job):
    return [json.loads(r[0]) for r in db.execute("SELECT payload FROM samples WHERE job=? ORDER BY time", (job,))]


@router.get("/jobs/{job}")
def detail(job: str):
    with closing(connect()) as db:
        db.execute("BEGIN")
        row = job_row(db, job)
        samples = load_samples(db, job)
        notes = [json.loads(r[0]) for r in db.execute("SELECT payload FROM notes WHERE job=? ORDER BY time,rowid LIMIT 1000", (job,))]
    fields = FIELDS[row["kind"]]
    good = [sample for sample in samples if sample["quality"] == "good"]
    summary = {}
    for field in fields:
        values = [s[field] for s in good if field in s]
        if values:
            summary[field] = {"min": min(values), "max": max(values), "average": math.fsum(v / len(values) for v in values)}
    stride = max(1, math.ceil(len(samples) / 1200))
    plot = []
    for i in range(0, len(samples), stride):
        bucket = samples[i:i + stride]
        last = bucket[-1]
        plot.append({**last, **{k: None for k in fields if any(s["quality"] != "good" or k not in s for s in bucket)}})
    duration = (datetime.fromisoformat(good[-1]["time"]) - datetime.fromisoformat(good[0]["time"])).total_seconds() if len(good) > 1 else None
    depth = summary.get("depth_m")
    return {"job": row, "samples": plot, "latest": good[-1] if good else {}, "summary": summary, "notes": notes,
            "count": len(samples), "duration": duration,
            "logged_interval": depth["max"] - depth["min"] if depth else None}


@router.get("/exports/{job}.csv")
def export_csv(job: str):
    with closing(connect()) as db:
        row = job_row(db, job)
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=("time", "quality", *FIELDS[row["kind"]]))
        writer.writeheader()
        writer.writerows(load_samples(db, job))
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{row["id"]}.csv"'})
