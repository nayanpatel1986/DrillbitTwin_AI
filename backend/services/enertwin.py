"""Read-only EnerTwin dashboard API. Influx evaluates only audited catalog queries."""
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener, Request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.router import get_current_user, role_of
from services.enertwin_dgb import DGB_UID, dgb_query

UTC = timezone.utc
MAX_BYTES = 6 * 1024 * 1024
MAX_POINTS = 1200
MAX_RUN = 25000
pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="enertwin")
gate = threading.BoundedSemaphore(2)
lock = threading.Lock()
cache = OrderedDict()
pending = {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_access(user=Depends(get_current_user)):
    if not user.is_active or role_of(user) not in {"admin", "viewer"}:
        raise HTTPException(403, "EnerTwin access denied")


router = APIRouter(prefix="/enertwin", dependencies=[Depends(read_access)])


class Selection(BaseModel):
    start: datetime
    stop: datetime
    pixels: int = Field(1000, ge=100, le=1800)
    variables: dict[str, str | list[str]] = Field(default_factory=dict, max_length=38)
    panels: list[int] = Field(max_length=24, min_length=1)


def load_catalog():
    with Path(__file__).with_name("enertwin_catalog.json").open(encoding="utf-8") as stream:
        return json.load(stream)


CATALOG = load_catalog()
DASH = {d["uid"]: d for d in CATALOG["dashboards"]}
EQUIPMENT = {"ETD-Monitoring": ["Top Drive"], "MP-Monitoring": ["Mud Pump 1", "Mud Pump 2"],
             "DW-Monitoring": ["Drawworks"]}


def dashboard(uid):
    if uid not in DASH:
        raise HTTPException(404, "Dashboard not found")
    return DASH[uid]


def options(doc, variable):
    if variable["type"] == "query":
        return sorted({f for equipment in EQUIPMENT.get(doc["uid"], [])
                       for f in CATALOG["equipment"][equipment]})
    return list(dict.fromkeys(str(opt["value"]) for opt in variable.get("options", [])
                              if opt["value"] != "$__all"))


def selection(doc, supplied):
    variables = {}
    for var in doc.get("templating", {}).get("list", []):
        name = var["name"]
        defaults = var.get("current", {}).get("value") or ""
        value = supplied.get(name, defaults)
        values = value if isinstance(value, list) else [value]
        if len(values) > 400:
            raise HTTPException(422, "Too many field selections")
        if var["type"] == "query":
            valid = set(options(doc, var))
            # Grafana can have a saved field which is not in the mounted mapping.
            if name in supplied and any(v not in valid for v in values):
                raise HTTPException(422, "Unknown historian field")
            variables[name] = values
        else:
            if len(values) != 1:
                raise HTTPException(422, "Expected one variable value")
            if name in supplied and values[0] not in options(doc, var) and values[0] != defaults:
                raise HTTPException(422, "Unknown dashboard variable value")
            variables[name] = values[0]
    if supplied.keys() - variables.keys():
        raise HTTPException(422, "Unknown dashboard variable")
    return variables


@router.get("/dashboards")
def list_dashboards():
    return [{k: d[k] for k in ("uid", "title", "folder")} for d in DASH.values()]


@router.get("/dashboards/{uid}")
def get_dashboard(uid: str):
    doc = dashboard(uid)
    variables = []
    token = os.getenv("ENERTWIN_QUERY_TOKEN") if os.getenv("ENERTWIN_ENABLED") == "1" else None
    for var in doc.get("templating", {}).get("list", []):
        choices = options(doc, var)
        basis = "catalog"
        if token and var["type"] == "query" and gate.acquire(blocking=False):
            try:
                lookup = var.get("query", {}).get("query")
                if lookup:
                    status, fields = get_results([lookup], token)[lookup]
                    observed = {r.get("_value") for f in fields for r in f["rows"]}
                    present = [field for field in choices if field in observed]
                    if status == "ok" and present:
                        choices, basis = present, "recent"
            finally:
                gate.release()
        variables.append({**{k: v for k, v in var.items() if k not in {"query", "datasource"}},
                          "choices": choices, "basis": basis})
    return {
        **{k: doc.get(k) for k in ("uid", "title", "folder", "time", "refresh", "timepicker", "timezone", "links")},
        "variables": variables,
        "panels": [{**p, "targets": [{"refId": t["refId"], "hide": t.get("hide", False)}
                                      for t in p.get("targets", [])]} for p in doc["panels"]],
    }


def instant(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def render_query(query, variables, start, stop, pixels):
    def substitute(match):
        name, mode = match[1], match[2]
        value = variables[name]
        if mode == "regex" and isinstance(value, list):
            return "|".join(re.sub(r"([\\.^$|?*+()\[\]{}/])", r"\\\1", v) for v in value) or r"\b\B"
        value = str(value).strip()
        if mode or not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
            raise ValueError("Unsupported Flux variable")
        return value

    query = re.sub(r"\$\{(\w+)(?::(\w+))?\}", substitute, query)
    width = max(1, math.ceil((stop - start).total_seconds() / pixels))
    # Grafana supplies this prelude to Flux; define the same record explicitly.
    return insert_after_imports(query, f'v = {{timeRangeStart: time(v: "{instant(start)}"), '
                                f'timeRangeStop: time(v: "{instant(stop)}"), windowPeriod: {width}s}}\n')


def insert_after_imports(query, prelude):
    imports = list(re.finditer(r'(?m)^\s*import\s+"[^"]+"[ \t]*\r?$', query))
    if not imports:
        return prelude + query
    end = imports[-1].end()
    return query[:end] + "\n" + prelude + query[end:]


def native_query(query, token):
    request = Request("http://127.0.0.1:18087/api/v2/query?org=EnerTwin",
                      data=json.dumps({"query": query, "type": "flux",
                                       "dialect": {"annotations": ["datatype", "group", "default"]}}).encode(),
                      headers={"Authorization": "Token " + token, "Content-Type": "application/json",
                               "Accept": "application/csv"}, method="POST")
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8) as response:
        result = response.read(MAX_BYTES + 1)
    if len(result) > MAX_BYTES:
        raise OverflowError("Historian result too large")
    return result.decode("utf-8")


def value(raw, dtype):
    if raw == "":
        return None
    if dtype == "boolean":
        return raw == "true"
    if dtype in {"double", "long", "unsignedLong"}:
        parsed = float(raw) if dtype == "double" else int(raw)
        return parsed if math.isfinite(parsed) else None
    return raw


def frames(raw):
    tables = OrderedDict()
    types, defaults, columns, groups = [], [], [], []
    for n, row in enumerate(csv.reader(io.StringIO(raw))):
        if n > MAX_RUN:
            raise OverflowError("Historian row limit")
        if not row:
            columns = []
            continue
        if row[0] == "#datatype":
            types = row
            columns = []
        elif row[0] == "#group":
            groups = row
        elif row[0] == "#default":
            defaults = row
        elif not columns:
            columns = row
            if "error" in columns:
                raise ValueError("Historian query returned an error")
        else:
            if not (len(columns) == len(row) == len(types) == len(groups) == len(defaults)):
                raise ValueError("Invalid historian frame")
            record = {k: value(v or defaults[i], types[i]) for i, (k, v) in enumerate(zip(columns, row)) if k}
            key = (tuple(columns), record["result"], record["table"])
            if key not in tables:
                tables[key] = {"name": record["result"], "labels": {
                    k: record[k] for k, flag in zip(columns, groups)
                    if k and flag == "true" and not k.startswith("_") and k not in {"result", "table"}},
                    "rows": []}
            tables[key]["rows"].append({k: v for k, v in record.items()
                                        if k not in {"result", "table", "_start", "_stop", "_measurement"}})
    return list(tables.values())


def downsample(rows):
    if len(rows) <= MAX_POINTS:
        return rows, False
    if not all("_time" in row for row in rows):
        raise OverflowError("Historian table limit")
    rows = sorted(rows, key=lambda row: row["_time"] or "")
    # Keep first/last and original min/max points per bucket without inventing values.
    result = [rows[0]]
    width = math.ceil((len(rows) - 2) / ((MAX_POINTS - 2) // 2))
    for i in range(1, len(rows) - 1, width):
        chunk = rows[i:min(i + width, len(rows) - 1)]
        numeric = [j for j, r in enumerate(chunk) if type(r.get("_value")) in (int, float)]
        missing = [j for j, r in enumerate(chunk) if r.get("_value") is None]
        indices = ({missing[0], numeric[-1]} if missing and numeric else
                   {min(numeric, key=lambda j: chunk[j]["_value"]),
                    max(numeric, key=lambda j: chunk[j]["_value"])} if numeric else {0, len(chunk) - 1})
        result.extend(chunk[j] for j in sorted(indices))
    return [*result, rows[-1]], True


def execute(query, token):
    try:
        result = frames(native_query(query, token))
        if sum(len(f["rows"]) for f in result) > MAX_RUN:
            raise OverflowError
        return "ok", result
    except OverflowError:
        return "range_too_large", []
    except HTTPError as exc:
        return ("query_failed" if exc.code in {400, 422} else "unavailable"), []
    except (ValueError, KeyError):
        return "query_failed", []
    except OSError:
        return "unavailable", []


def get_results(queries, token):
    futures, ready = {}, {}
    with lock:
        now = time.monotonic()
        for query in list(pending):
            if pending[query].done() and query not in queries:
                del pending[query]
        for query in queries:
            cached = cache.get(query)
            if cached and now < cached[0]:
                ready[query] = cached[1]
                continue
            if query not in pending:
                if len(pending) >= 100:
                    ready[query] = ("unavailable", [])
                    continue
                pending[query] = pool.submit(execute, query, token)
            futures[query] = pending[query]
    deadline = time.monotonic() + 20
    for query, future in futures.items():
        try:
            ready[query] = future.result(timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            ready[query] = ("unavailable", [])
            if not future.cancel() and not future.done():
                continue
        with lock:
            if pending.get(query) is future:
                del pending[query]
                if ready[query][0] == "ok" and sum(len(f["rows"]) for f in ready[query][1]) <= 2000:
                    cache[query] = (time.monotonic() + 8, ready[query])
                    if len(cache) > 48:
                        cache.popitem(last=False)
    return ready


@router.post("/dashboards/{uid}/data")
def get_data(uid: str, body: Selection):
    doc = dashboard(uid)
    start, stop = body.start, body.stop
    if (not start.utcoffset() == timedelta(0) or not stop.utcoffset() == timedelta(0)
            or not timedelta(0) < stop - start <= timedelta(days=31)
            or stop > datetime.now(UTC) + timedelta(minutes=2)):
        raise HTTPException(422, "Choose an absolute UTC range of up to 31 days")
    variables = selection(doc, body.variables)
    wanted = set(body.panels)
    panels = {p["id"]: p for p in doc["panels"] if p["id"] in wanted}
    if panels.keys() != wanted:
        raise HTTPException(404, "Unknown panel")
    token = os.getenv("ENERTWIN_QUERY_TOKEN")
    if not token or os.getenv("ENERTWIN_ENABLED") != "1":
        return {"status": "disconnected", "panels": {}}
    if not gate.acquire(blocking=False):
        raise HTTPException(503, "EnerTwin historian busy; retry shortly")
    try:
        data = prepare_data(panels, variables, start, stop, body.pixels, token, uid=uid)
        if uid == DGB_UID:
            data["gasSkidQueryVersion"] = 1
        return data
    finally:
        gate.release()


def prepare_data(panels, variables, start, stop, width, token, uid=None):
    requests, queries = {}, set()
    for panel_id, panel in panels.items():
        requests[panel_id] = {}
        for target in panel.get("targets", []):
            if target.get("hide") or not target.get("query", "").strip():
                continue
            try:
                source = target["query"]
                if uid == DGB_UID:
                    source = dgb_query(panel_id, target["refId"], source)
                if not source:
                    continue
                query = render_query(runtime_flux(source), variables, start, stop, width)
            except (ValueError, KeyError):
                query = None
            requests[panel_id][target["refId"]] = query
            if query:
                queries.add(query)
    # Count recent raw values separately; a calculation containing now() is not freshness evidence.
    health = ('from(bucket: "rigdata") |> range(start: -2m) |> last() '
              '|> keep(columns: ["_time"]) |> group() |> sort(columns: ["_time"], desc: true) |> limit(n: 1)')
    ready = get_results([health, *sorted(queries)], token)
    health_status, recent = ready[health]
    out = {}
    remaining = 18000
    for panel_id, targets in requests.items():
        data, results = [], {}
        panel = panels[panel_id]
        for ref, query in targets.items():
            status, result = ready.get(query, ("query_failed", []))
            try:
                for frame in result:
                    rows = frame["rows"]
                    if panel["type"] in {"timeseries", "stat"}:
                        rows, sampled = downsample(rows)
                    else:
                        sampled = False
                    if len(rows) > remaining:
                        raise OverflowError
                    remaining -= len(rows)
                    data.append({**frame, "rows": rows, "ref": ref, "sampled": sampled,
                                 "summaries": summarize(frame)})
                results[ref] = status
            except OverflowError:
                data = [f for f in data if f["ref"] != ref]
                results[ref] = "range_too_large"
        table = prepare_table(panel, data) if panel["type"] == "table" else None
        out[panel_id] = {"frames": [] if table is not None else data, "targets": results, "table": table}
    recent_time = max((r["_time"] for f in recent for r in f["rows"] if r.get("_time")), default=None)
    return {"status": ("disconnected" if health_status != "ok" else
                       "recent" if any(f["rows"] for f in recent) else "not_recent"),
            "panels": out, "recentSample": recent_time}


def runtime_flux(source):
    # Source versions have used numeric and Boolean forms of the online flag.
    if 'yield(name: "Power Packs 1-4")' in source and '"ON" else "OFF"' in source:
        return source.replace('if r._value == 1 then "ON"',
                              'if string(v: r._value) == "true" or string(v: r._value) == "1" then "ON"')
    return source


def summarize(frame):
    fields = {}
    for row in frame["rows"]:
        items = {row.get("_field") or frame["name"] or "_value": row["_value"]} if "_value" in row else {
            k: v for k, v in row.items() if not k.startswith("_") and k not in frame["labels"]
        }
        for key, val in items.items():
            aggregate = fields.setdefault(key, {"last": None, "lastNotNull": None})
            aggregate["last"] = val
            if val is not None:
                aggregate["lastNotNull"] = val
    return fields


def prepare_table(panel, frames):
    transforms = {t["id"]: t.get("options", {}) for t in panel.get("transformations", [])}
    if "transpose" not in transforms:
        return None
    organize = transforms.get("organize", {})
    excluded = organize.get("excludeByName", {})
    order = organize.get("indexByName", {})
    names = organize.get("renameByName", {})
    items = OrderedDict()
    for frame in frames:
        for row in frame["rows"]:
            timestamp = row.get("_time")
            fields = (
                {row.get("_field") or frame["name"]: row["_value"]}
                if "_value" in row else {
                    k: v for k, v in row.items() if not k.startswith("_") and k not in frame["labels"]
                })
            for field, val in fields.items():
                if field and not excluded.get(field):
                    items.setdefault((frame["ref"], field), {"name": field, "label": names.get(field) or field,
                        "ref": frame["ref"], "labels": frame["labels"], "values": OrderedDict()})
                    items[(frame["ref"], field)]["values"][timestamp] = val
    headers = (transforms["transpose"].get("firstFieldName") or "Parameter",
               transforms["transpose"].get("restFieldsName") or "Value")
    return {"headers": headers,
            "items": sorted(items.values(), key=lambda item: order.get(item["name"], 999))}
