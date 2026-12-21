# WITSML development handover

This is an isolated, synthetic development implementation, not a deployable
production server. No actual SLB interoperability or conformance is claimed.
The WITSML section is inside Edge Sync and is independent of central sync.
In isolated test mode it can start/stop its own 1.4.1.1 child and reports that
child's probe-based lifecycle; independently launched servers are not monitored.
This is not a production lifecycle manager.

The isolated browser exercised stopped, starting, healthy, forced-process
failure, restart recovery and stop. During the test the separately reported
data freshness was missing and PLC connection status was unknown; neither was
inferred from the WITSML process health.

## Implemented and observed

The experimental 1.4.1.1 RPC/encoded SOAP endpoint supports version and
capability queries, read-only client authentication, rig-scoped discovery and
an unadvertised subset of log history/metadata. Synthetic Zeep tests validate
well, wellbore, log and capability XML against official schemas. The Edge Sync
development section manages explicit rigs, wellbores, logs, reviewed curves,
assignments, client grants and credential lifecycle. Atomic changeover, browser
timeout/retry, persistence and boundary ownership have been exercised using
synthetic data. Audit retention is configured in days and cleanup is explicit.

## Startup and configuration

Follow `ISOLATED_APP_MODE.md` for the isolated database, app and Vite setup and
`WITSML_SOAP_DEVELOPMENT.md` for the separate localhost SOAP process and client.
Apply the development-only migration before using its admin API. The default
SOAP WSDL is `http://127.0.0.1:18081/witsml?wsdl` only while that separate
development process is running. `WITSML_DEV_PUBLIC_ENDPOINT` explicitly sets
the WSDL address; HTTPS and client certificate/hostname checks were tested
with a temporary development CA. Forwarded headers are not trusted or used.
Never expose the development process as a real service or reuse test credentials.

## Limitations and SLB prerequisites

Only well and wellbore discovery are advertised; log reads remain experimental.
The development server, configuration migration, security, query option/error
semantics and operational lifecycle need production engineering and review.
Reads can lock assignments; representative load, timeout and recovery testing
remain. An authenticated user may configure a curve as verified, so real rig
units, conversions, source fields, identities and well intervals require an
independent engineering review before any real data is published. No current
live PLC or real-rig freshness was validated.

Late/corrected data can be missed by timestamp polling. A replay overlap and
deduplication/correction strategy must be agreed with the actual client; no
finite overlap guarantees arbitrary lateness. The detailed per-installation
mapping review and controlled trial prerequisites are in
`WITSML_CONTROLLED_TRIAL.md`. An actual SLB test must use its real client and
approved endpoints, CA, credentials and network controls before compatibility
can be claimed.

## 2.x versions

WITSML 2.1 requires ETP 1.2. The user has removed WITSML 2.0 / ETP 1.1 from
scope. The 2.1 experimental inbound service has limited synthetic Well,
Wellbore and Log Discovery/Store tests, but no working ChannelSet/Channel
retrieval or channel data reads. The existing outbound ETP agent is a client
publisher, not proof of an inbound data server. WITSML 2.1 remains unavailable
for normal use in the UI.
References: https://docs.energistics.opengroup.org/WITSML/WITSML_TOPICS/WITSML-000-000-titlepage.html
and https://energistics.org/witsml-developers-users .
