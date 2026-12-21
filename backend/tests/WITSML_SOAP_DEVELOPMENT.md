# Isolated SOAP development test

For the current 1.4.1.1 synthetic trial status, polling limits and SLB
connection checklist, use [WITSML_1411_SLB_TRIAL.md](WITSML_1411_SLB_TRIAL.md).
The older status notes below predate the tested log capability and Edge Sync
administration UI.

This is an experimental well-discovery transport, not a production or SLB-ready
WITSML server. It only binds to `127.0.0.1`, and hard-requires the dedicated
development database URL. Do not forward it to a network or use real credentials.
The following PowerShell commands assume the repository root is the current
directory and the bundled PostgreSQL is not already using port 25432.

The official schema files carry the Energistics license; review the license
before acquiring or using them. Obtain the developer kit in an isolated temp
folder (the sparse checkout contains the 1.4.1 API and 1.4.1.1 data schemas):

```powershell
git clone --depth 1 --filter=blob:none --sparse https://github.com/pds-technology/devkit-c.git "$env:TEMP\drillbit-witsml-dev\official-devkit"
git -C "$env:TEMP\drillbit-witsml-dev\official-devkit" sparse-checkout set doc/Standards/energyml/api/witsml/v1.4.1 doc/Standards/energyml/data/witsml/v1.4.1.1
```

Create a disposable PostgreSQL cluster once, then start it. Trust authentication
below is for an isolated local test database only; stop it after testing.

```powershell
runtime\pgsql\bin\initdb.exe -D "$env:TEMP\drillbit-witsml-dev\pgdata" -U witsmltest --auth-local=trust --auth-host=trust
runtime\pgsql\bin\pg_ctl.exe -D "$env:TEMP\drillbit-witsml-dev\pgdata" -l "$env:TEMP\drillbit-witsml-dev\postgres.log" -o "-h 127.0.0.1 -p 25432 -c shared_preload_libraries=timescaledb" start
$env:DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
runtime\python\python.exe -I backend\tests\init_witsml_dev_db.py
runtime\python\python.exe -I backend\tests\seed_witsml_soap_dev.py
```

In a separate PowerShell window, start the service from the application root:

```powershell
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:WITSML_DEV_USER='testclient'
$env:WITSML_DEV_PASSWORD='isolated-development-only'
$env:WITSML_DEV_WSDL="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\api\witsml\v1.4.1\witsml_v1.4.1.1_api\WMLS.WSDL"
Set-Location backend
..\runtime\python\python.exe -I -c "import sys; sys.path.insert(0,'.'); import uvicorn; uvicorn.run('services.witsml_dev_soap:app',host='127.0.0.1',port=18081)"
```

Run the independent Zeep client from the application root in another window:

```powershell
$env:WITSML_DEV_USER='testclient'
$env:WITSML_DEV_PASSWORD='isolated-development-only'
$env:WITSML_DEV_WELL_XSD="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_well.xsd"
$env:WITSML_DEV_WELLBORE_XSD="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_wellbore.xsd"
$env:WITSML_DEV_LOG_XSD="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_log.xsd"
$env:WITSML_DEV_CAP_XSD="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\api\witsml\v1.4.1\witsml_v1.4.1.1_api\xsd_schemas\obj_capServer.xsd"
runtime\python\python.exe -I backend\tests\check_witsml_soap_dev.py
```

The tested local endpoint is `http://127.0.0.1:18081/witsml?wsdl`, protected by
HTTP Basic authentication. Stop the service with Ctrl+C, then stop the database:

```powershell
runtime\pgsql\bin\pg_ctl.exe -D "$env:TEMP\drillbit-witsml-dev\pgdata" -m fast stop
```

Only assigned wells with an explicit development well-settings record are
returned. Wellbores and logs require corresponding development table records.
This
prototype has not passed WITSML conformance or SLB testing. Query
projection/options, empty results and error codes need full specification
testing. A development-only log query implementation is present but deliberately
not advertised in capabilities: it has only synthetic mapping tests, accepts
only a small subset of options, and some errors are proprietary rather than
fully specified WITSML codes. Multiple non-overlapping assignment intervals
for one well/wellbore are combined under the explicitly configured stable log
UID; overlapping intervals are rejected. It can
read a single open assignment while its well is active; share locks protect the
assignment while the read is in progress. Do not use it for interoperability testing.
It does not provide production-ready log discovery, telemetry,
TLS, production credential administration or a durable audit-log facility.

Development log reads require explicit rig, well, wellbore, log and enabled
curve records with unit and evidence fields. These development tables are not
an admin configuration interface or a production migration. The isolated database stores test client hashes and
per-rig grants, and the dev SOAP service filters access against those grants.
The fixture provisions these test-only accounts; there is no management UI,
production migration, or production-ready authentication. Two synthetic well fixtures use
different rig IDs, historian fields (`WOH` and `LOAD_KN`) and units (`t` and
`kN`); the client checks their readings and units. No real mapping is approved.
The separate client test also exercises per-rig discovery, direct cross-rig log
denial, a revoked account and service restart without reseeding. Basic access
events are stored in the isolated database without request headers or passwords;
SOAP result-level auditing, retention and tamper resistance are not implemented.

When the development service is started with `DATABASE_URL` set to the dedicated
development database and a test-only `JWT_SECRET`, its `/witsml-dev-admin`
routes use the application's existing admin authentication. They currently
support rig list/save, client list/create/rotate/revoke, and audit review only.
They are not registered in the production application and are not connected to
the Edge Sync page. `check_witsml_admin_dev.py` tests unauthorized and viewer
rejection, credential rotation/revocation and redacted audit records. This is
not a complete administration workflow or a production security review.

The raw historian adapter's `after` cursor is based on acquisition time, not
insertion order. A PostgreSQL regression test demonstrates that a sample
inserted late with an older timestamp is missed by the next cursor-only poll.
Do not advertise incremental log reads as lossless until an ordered ingestion
cursor or a documented, enforceable replay/watermark contract is implemented.

An experimental change journal exists only for the disposable development
database (`services/witsml_dev_changefeed.py`). A transaction-level advisory
lock serializes writers before change IDs are allocated, and rollback discards
the corresponding records. It records before/after samples but is not exposed
as a WITSML changeLog, has no retention or authorization policy, and has not
been tested against real acquisition load. It can block or deadlock writers;
never install it on the rig database. A reconnect test is not proof of recovery
after a database crash. The official Store API changeLog mechanism would need
to map affected index ranges and client queries explicitly; merely exposing the
internal journal cursor would not make timestamp-only client polling lossless.

Observed synthetic-client check: two wells sharing one device were separated at
the exact assignment boundary; a missing value remained blank; both log XML
responses validated against `obj_log.xsd`; header-only omitted log data. A
102-timestamp request returned result +2 for the first 100 timestamps; a second
query starting at the last returned index recovered the rest after deduplicating
the repeated boundary. Invalid `maxReturnNodes=0` returned -402 and an empty
query returned -408. The experimental log path is still not advertised.
Another Zeep test crossed two assigned intervals separated by an unassigned gap,
validated the XML, excluded the gap and paged across the boundary.

The current reader holds share locks on assignment and well rows during history
retrieval. An isolated PostgreSQL test confirmed a concurrent assignment update
was blocked while an unrelated telemetry insert succeeded. This is not a load
test or proof that well completion cannot be delayed; it must be redesigned or
bounded and load-tested before deployment.

The project's Telegraf config names the hookload source `DAQ10_WOH_FLOAT32`,
while the synthetic fixture uses `WOH`; a default register definition includes a
scale and ton unit. This is not proof that a deployed rig's actual sensor and
historian unit are engineering-verified. No real curve is published here.
