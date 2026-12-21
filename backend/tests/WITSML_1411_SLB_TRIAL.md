# WITSML 1.4.1.1 controlled SLB trial (not deployed)

For the candidate non-loopback SLB URL, persistent TLS/firewall configuration,
credential provisioning and activation/rollback commands, review
[WITSML_1411_NETWORK_TRIAL_REVIEW.md](WITSML_1411_NETWORK_TRIAL_REVIEW.md).

This guide covers the **isolated synthetic** SOAP Store subset. It does not
authorize production migration, a network listener, PLC access or an SLB
compatibility claim. The application hosts the server; no upstream WITSML
server or duplicate PLC poller is involved. WITSML 2.1 work is paused.

## Observed local endpoints and status

- Synthetic HTTP SOAP/WSDL: `http://127.0.0.1:18081/witsml` and
  `http://127.0.0.1:18081/witsml?wsdl`. HTTP is restricted to loopback.
- A **temporary** direct-TLS test used `https://localhost:18443/witsml?wsdl`.
  Its disposable CA and certificate were deleted after the test. It is not an
  SLB-reachable address or a persistent service.
- No externally reachable HTTPS URL, production certificate, real-rig mapping
  or SLB account is configured. Do not give SLB a localhost URL. The final URL
  must be selected and tested on the intended isolated network with a DNS name
  covered by the certificate's SAN.
- Edge Sync > **WITSML Server** shows managed SOAP state, advertised endpoint,
  latest verified/assigned mapped sample time, freshness, PLC state (unknown
  without connection evidence), saved configuration and **Client activity**.
  Client activity shows no requests, recently active, inactive with last
  successful request time, or recent authentication failure; its timeout is
  administrator-configurable (5-86400 seconds, default 300). It also shows
  each client's last SOAP operation/result and most recent successful log-data
  response time/sample count. It describes individual requests, not a
  permanent connection or proof of SLB connectivity.
  An independently started SOAP process is not tracked by that *managed*
  process state.

## Reproduce the synthetic test

From `DrillbitTwin_Windows_Offline`, prepare the dedicated database and
official kit as described in [WITSML_SOAP_DEVELOPMENT.md](WITSML_SOAP_DEVELOPMENT.md).
Never point these commands at the rig database. With the isolated PostgreSQL
cluster running on `127.0.0.1:25432`, set the following in a PowerShell window:

```powershell
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:DATABASE_URL=$env:WITSML_DEV_DATABASE_URL
$env:JWT_SECRET='synthetic-test-only-secret'
$root="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml"
$env:WITSML_DEV_WSDL="$root\api\witsml\v1.4.1\witsml_v1.4.1.1_api\WMLS.WSDL"
Set-Location backend
..\runtime\python\python.exe -m uvicorn services.witsml_dev_soap:app --host 127.0.0.1 --port 18081 --no-proxy-headers
```

In a second PowerShell window at the application root, run the independent
Zeep tests with *synthetic credentials only*:

```powershell
$env:DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:WITSML_DEV_USER='testclient'
$env:WITSML_DEV_PASSWORD='isolated-development-only'
$root="$env:TEMP\drillbit-witsml-dev\official-devkit\doc\Standards\energyml"
$env:WITSML_DEV_WELL_XSD="$root\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_well.xsd"
$env:WITSML_DEV_WELLBORE_XSD="$root\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_wellbore.xsd"
$env:WITSML_DEV_LOG_XSD="$root\data\witsml\v1.4.1.1\witsml_v1.4.1.1_data\xsd_schemas\obj_log.xsd"
$env:WITSML_DEV_CAP_XSD="$root\api\witsml\v1.4.1\witsml_v1.4.1.1_api\xsd_schemas\obj_capServer.xsd"
runtime\python\python.exe -I backend\tests\check_witsml_soap_dev.py
runtime\python\python.exe -I backend\tests\check_witsml_incremental_dev.py
```

For the HTTPS test, set `WITSML_DEV_DATABASE_URL` and `WITSML_DEV_WSDL` as
above, then run `..\runtime\python\python.exe -I tests\check_witsml_tls_dev.py`
from `backend`. The test makes a one-day disposable CA and server certificate,
loads the HTTPS WSDL with a separate Zeep process, checks its advertised
`soap:address`, rejects an incorrect hostname and spoofed proxy headers, and
removes the keys afterward. It does not test an SLB trust store or a production
reverse proxy.

## Edge Sync configuration review

In the isolated full-app mode only, an administrator opens **Edge Sync > WITSML
Server**. Save a rig ID/name/type, bind each well to one rig and explicit time
zone, save its wellbore and log UIDs/names, then add an assignment with device
and UTC-offset timestamps. Intervals are `[start, end)`; an active well may be
open-ended. Use atomic changeover to close one interval and open the next at
the same boundary. The boundary sample belongs only to the later well.

For each curve, enter the **existing historian field**, source unit, acquisition
conversion *as evidence*, historian unit, output unit, and verification evidence.
Only enabled, verified curves with identical historian/output units are exposed.
The service does not scale the historian reading again. The included `WOH`/`t`
and `LOAD_KN`/`kN` examples are synthetic, not approved rig mappings. Review
the real tag/address, source sensor calibration, acquisition conversion,
historian field/unit and intended mnemonic/unit with rig engineering before
publishing any real curve. Do not infer unit or ownership from a tag name.

Create a separate read-only SLB client account and grant only the intended rig.
Credential hashes are stored, while the password must be conveyed to the SLB
operator through a secure channel; it is not displayed again. Rotation
invalidates the old credential; revocation denies the WSDL and data requests.
Keep the separate application administrator login out of SLB configuration.

For secure network exposure, bind the SOAP process to localhost behind an
approved HTTPS reverse proxy, or use reviewed direct TLS. Configure
`WITSML_DEV_PUBLIC_ENDPOINT=https://<approved-dns-name>/witsml` so the WSDL
`soap:address` advertises the exact client URL. The SOAP code does not trust
forwarded host/proto headers. Use a CA-issued certificate with the approved DNS
name in SAN, install the issuing CA chain in the SLB client trust store, verify
hostname and certificate (never disable verification), allow only the agreed
SLB source hosts, and protect Basic credentials with TLS. This deployment
configuration has **not** been applied to the rig or tested with SLB.

## SLB operator connection sequence (pending controlled trial)

1. Obtain the approved HTTPS WSDL URL and a rig-scoped read-only account from
   the site administrator. Import the approved issuing CA if not already
   trusted. Do not use the synthetic credentials above.
2. Load `https://<approved-dns-name>/witsml?wsdl` in the SLB 1.4.1.1 SOAP
   Store client using HTTP Basic over verified TLS. Confirm WMLS_GetVersion
   returns `1.4.1.1` and WMLS_GetCap advertises only well, wellbore and log
   GetFromStore reads.
3. Discover well, then wellbore, then log UID; request the log header to review
   `TIME` and only approved mnemonics/units. Confirm an ungranted rig is absent.
4. Request a bounded historical interval with `returnElements=all` and
   `maxReturnNodes` no greater than 100. When Result is `+2`, query again from
   the **last returned TIME** (inclusive) and deduplicate the repeated boundary
   timestamp. Preserve blank values as gaps. Compare boundary rows with the
   assignment ledger.
5. For new data, repeat a bounded time query up to the current time. Persist
   the last index locally, reconnect, replay from that index and deduplicate.
   Agree a finite replay window for late inserts/corrections; the client must
   reconcile changed values by well/log UID and timestamp. Escalate missing
   data or an unexpected clock jump rather than fabricating samples.
6. Verify a newly acquired reading **after** PLC reconnection against the raw
   historian and the SOAP result. Record SLB client version, certificate check,
   UIDs, unit checks, sample timestamps, response codes and connection logs.

## Evidence and limits

Observed on the disposable database: separate Zeep client passed authenticated
well/wellbore/log discovery, official XSD validation, two-rig access isolation,
revocation, blank gaps, exact changeover boundary, a 102-timestamp retrieval in
two bounded pages, repeated polling and reconnect. A late insert and an older
correction were **missed** by timestamp-only polling and recovered only when
the test explicitly replayed a sufficiently wide historical window. A finite
overlap cannot guarantee recovery of arbitrarily late changes. There is no
standard-client lossless delivery claim, production capacity benchmark, full
conformance result, or SLB interoperability result. Unsupported query modes
and some proprietary development errors remain; validate the SLB client's
actual query shape during the controlled trial before deployment.

Newly recorded client requests include both HTTP status and the WITSML Result
inside a 200 SOAP response, plus returned log-data row count. Pre-migration
audit rows cannot be retroactively classified. Authentication failures are
shown as unauthenticated attempts, not attributed to a client account. Audit
retention requires explicit administrator cleanup.
Service health is not evidence of fresh data or a connected PLC.
