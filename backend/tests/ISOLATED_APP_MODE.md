# Isolated full-app development mode

This mode is for disposable WITSML UI development only. It requires the exact
development database URL `postgresql://witsmltest@127.0.0.1:25432/postgres`
and a dedicated directory beneath the system temporary directory. It must not
be used with production data. It does not start collectors, synchronization,
ETP, central messaging or the analytics engine; the analytics router is not
mounted. WebSockets and HTTP routes outside the test allowlist are denied.
Ordinary Python outbound socket connections are blocked except to the test
database and localhost managed SOAP health port 18081; this is defense in
depth, not an operating-system network sandbox.
Native extensions, UDP, child processes and unrelated processes are not covered
by this socket guard. Do not use untrusted code or expose this process publicly.

From `backend`, using PowerShell and an already-running disposable database:

```powershell
$env:DRILLBIT_ISOLATED_TEST='1'
$env:DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:DRILLBIT_TEST_DATA_DIR="$env:TEMP\drillbit-witsml-dev\app-data"
$env:JWT_SECRET='isolated-test-secret-not-for-production-567890'
$env:WITSML_DEV_ADMIN_ENABLED='1'
$env:WITSML_DEV_WSDL="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml\api\witsml\v1.4.1\witsml_v1.4.1.1_api\WMLS.WSDL"
$env:PYTHONPATH='.'
..\runtime\python\python.exe -c "from database import engine; from services.witsml_dev_access import install_dev_access; install_dev_access(engine)"
..\runtime\python\python.exe tests/check_isolated_app_mode.py
..\runtime\python\python.exe -m uvicorn main:app --host 127.0.0.1 --port 18082
```

The guard is opt-in; normal startup is unchanged when the variable is absent.
The Edge Sync development panel can start and stop its own localhost SOAP
child. Its status describes only that managed child; an independently started
server is not monitored. Healthy means the process answered a private HTTP
health probe, not that historian data is fresh or PLC connectivity is known.
The app stops its managed child during normal shutdown; abrupt termination may
require separate cleanup. This process is not exposed as a production service.
Test mode deliberately blocks sync configuration and flush, rather than
simulating success. Mocked sync regression tests remain to be implemented.
The mode is not a production WITSML deployment and does not establish SLB
compatibility or lossless recovery of late/corrected readings.

The development migration records versions 1 and 2; revision 1 adopts the
existing development tables and revision 2 adds the audit-retention policy.
`rollback_dev_retention(engine)` removes revision 2 only when its policy is
the default (90 days); it never removes configuration or audit records.
Baseline rollback is intentionally unsupported. Run
`tests/check_witsml_dev_migrations.py` with the development database settings
to check an isolated temporary-schema install, upgrade, rollback and cutoff.
Retention cleanup is explicit through the administrator API; no background
cleanup task runs. The TLS test verifies certificates and hostnames using a
temporary CA. Set `WITSML_DEV_PUBLIC_ENDPOINT` to the exact externally visible
HTTPS service URL when serving the experimental WSDL through TLS or a proxy.
Forwarded headers are ignored, so an untrusted proxy cannot change that URL.
This localhost-only development server is not a deployment-ready service.
