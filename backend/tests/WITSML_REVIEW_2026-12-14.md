# WITSML server - review and finish state (2026-12-14)

Scope of this review: the WITSML server work in DrillbitTwin_Windows_Offline.
Nothing was enabled, started, deployed or sent to anyone while writing it.
PLC access is unchanged and remains read-only.

## One-line answer

The 1.4.1.1 read-only server is built and tested as far as it can be tested on
this laptop. It is switched off. Everything that remains is either an external
approval, a site input, or a test that needs the SLB client - none of which can
be produced from here.

## What exists today

Code: 21 modules under `backend/services/witsml*.py` plus the ETP 1.2
development modules (4,272 lines in total).

**1.4.1.1 SOAP read service** (`witsml_prod_soap.py`)
- `WMLS_GetVersion`, `WMLS_GetCap`, `WMLS_GetFromStore` for well, wellbore and
  log; `maxDataNodes` 100 advertised in the capability document.
- `WMLS_AddToStore`, `WMLS_UpdateInStore`, `WMLS_DeleteFromStore` are refused.
  The server is read-only by construction, not by configuration.
- Every request is audited through middleware; a SOAP HTTP 200 carrying a
  negative WITSML result is recorded as such.

**Administration** (`witsml_prod_admin.py`, 25 routes)
- Clients, per-rig grants, rotation and revocation; publication tree down to
  well / wellbore / log / curve; runtime start and stop; audit retention and
  cleanup; client-activity records.

**Transport safety** (`witsml_prod_lifecycle.py`)
- Before the HTTPS child starts, the preflight requires: an exact
  `https://host:port/witsml` endpoint with an explicit port, a non-loopback
  host in production, existing certificate / key / CA files, a certificate that
  is currently valid, the endpoint present in the certificate SAN (an IP
  endpoint needs an IP SAN, not a DNS SAN), and a key that matches the
  certificate.

**Separation and failure behaviour**
- Development administration requires the isolated development database and
  refuses to run alongside production administration.
- A WITSML configuration fault can never stop rig monitoring: the enablement is
  wrapped so the application starts with WITSML off and logs why. Re-verified
  today against the `main.py` now installed on this laptop - all seven wiring
  checks pass.

## Test evidence

Re-run today, after today's backend changes: 14 passed, 2 skipped
(`test_witsml_logic`, `test_witsml_history`, `test_witsml_profiles`,
`test_witsml_publishing`, `test_witsml_dev_changefeed`). The database-backed
suites need the isolated PostgreSQL instance, which is not running on this
machine today; they passed on 9-10 December and that evidence is recorded in
`WITSML_REMAINING_CHECKLIST.md` and `WITSML_1411_NETWORK_TRIAL_REVIEW.md`.

Previously evidenced (isolated, synthetic data only): Zeep SOAP client against
official Well/Wellbore/Log XSDs, 102 timestamps over two pages, sample gaps,
cross-rig denial, revoked credentials, modification rejection, admin and viewer
enforcement, credential rotation, versioned migrations with guarded rollback,
certificate IP-SAN preflight, and a managed lifecycle start/stop.

None of this is conformance certification, production readiness or SLB
interoperability. It is synthetic testing against a disposable database.

## What is not finished

1. **The service is off.** Disabled in the database; nothing is listening.
2. **No endpoint or certificate is configured.** `config.env` sets only
   `WITSML_SERVER_WSDL`. `WITSML_SERVER_PUBLIC_ENDPOINT`, `WITSML_SERVER_CERT`,
   `WITSML_SERVER_KEY` and `WITSML_SERVER_CA` are absent, so the preflight
   would refuse to start - correctly.
3. **Edge Sync does not monitor a separately started trial listener.** Its
   indicator can read "stopped" while a foreground trial service is running.
   Known gap, documented in the trial review; fixable here once a trial is
   actually planned.
4. **Browser workflow not re-run** since 10 December.
5. **2.1 / ETP 1.2 is paused** at your request, and 2.0 was removed from scope.
   Protocol 21 `SubscribeChannels`, `ChannelData`, `RangeReplaced` and change
   annotations are absent. It must stay unavailable.
6. **External acceptance** - real-rig engineering verification of mappings and
   units, and SLB's own client test - cannot be done from this side at all.

## What is needed to finish, from you or the site

- The trial host and its fixed IP or DNS name, reachable from the SLB client.
  The laptop's current Wi-Fi address is not a stable answer.
- The SLB client's source IP address, for a source-limited firewall rule.
- A CA-issued server certificate, private key and CA bundle for that exact
  address, with Server Authentication EKU and the address in the SAN, stored
  outside the application folder. SLB gets the CA chain only, never the key.
- Approval to open TCP 18443 from that one source, and the agreed test window.
- A decision to create the dedicated trial account (the password is typed by
  you; it is never placed in code, logs, command history or a URL).
- SLB's agreement to the replay rule: poll every 15 s, re-query the last 5 min,
  paginate to completion. A correction older than five minutes is not
  guaranteed to appear; there is no lossless change stream.

## What I will do when those arrive

Set the four configuration values, run the certificate and firewall preflight,
start the service in a foreground console, and work through the five SLB
acceptance steps in `WITSML_1411_NETWORK_TRIAL_REVIEW.md`, recording the result
codes, UIDs, timestamps, units and certificate validation as evidence. Until
then the version stays marked not implemented / not tested, and SLB
interoperability stays marked pending.
