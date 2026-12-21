# WITSML 1.4.1.1 controlled-trial preparation

This is a preparation checklist, not authorization to deploy. The current
service is a localhost-only experimental development server. Actual SLB
interoperability and full WITSML conformance are unverified.

## Protocol support

| Operation | Development status |
| --- | --- |
| GetVersion and GetCap | Tested through a separate Zeep client. |
| Well and wellbore discovery | Advertised, synthetic tests and schema validation passed. |
| Log headers and bounded time reads | Experimental, synthetic/schema tests passed for the implemented subset; not advertised in capabilities. |
| Create, update, delete | Rejected by the read-only development service. |
| WITSML 2.0 and 2.1 | Not implemented as servers; pending. |

## Software trial blockers

Unsupported options and incomplete discovery/error semantics remain protocol
limitations. The development endpoint is localhost-only and not deployment
ready. Concurrent SOAP load and changeover tests and a security review remain.

## Late or corrected data

Sample-time pagination is bounded and does not form a durable
change stream. Late inserts and corrections older than the client's replay
window can be missed; no finite overlap guarantees arbitrary lateness. Before
testing, client and operator must agree a replay interval, maximum expected
lateness, duplicate handling by well/wellbore/log/curve/sample time, and how
corrections and conflicting values are reconciled. These are not yet agreed.
The isolated browser accepted adjacent synthetic well assignments and rejected
an overlap by one second. A database check found only the two intended rows.
The atomic-changeover control was then exercised with separately labelled
synthetic wells: an invalid wellbore and an overlapping target were rejected;
the original remained open. A held shared lock produced the displayed message
`Assignment is busy; retry the changeover`. After the lock was released, the
retry created one adjacent replacement; repeating the request reported that
the original was no longer open. After an isolated app restart, the API returned
exactly two adjacent assignments. A separate Zeep client read synthetic values
10 in the first well and 20, 30 in the second, with boundary value 20 only in
the second. The page stated that WITSML runtime was not monitored and showed
data freshness/PLC observations separately; it did not establish PLC state.
Synthetic historian tests placed a sample at the boundary in the later well
only. PostgreSQL tests showed that a writer timed out, rollback allowed a
retry, rollback of the retry preserved the assignment, and an unrelated insert
succeeded.

An isolated end-to-end run used three separate Zeep processes, three SOAP
workers, 150 synthetic timestamps and pages of 50, with a deliberately injected
800 ms lock hold and a test-only 200 ms administrator lock timeout. Acceptance:
exact values and ownership, each initial read under 5 s, timeout and retry
under 2 s, and unrelated telemetry insert under 1 s. Observed: reads 1.016,
1.046 and 1.062 s; timeout 0.234 s with retryable HTTP 503; subsequent close
and new assignment 0.094 s; insert 0.031 s; 75 readings per well and the
boundary value in the later well. One timeout was deliberately induced; no
unexpected errors occurred. Post-changeover reads took 0.953-1.000 s. A later
rerun using the atomic endpoint measured three reads at 1.000-1.016 s, an
induced 503 timeout at 0.234 s, retry at 0.062 s, and 75 correctly owned
samples per well. Invalid wellbore, target overlap, lock timeout and an explicit
rollback after flush all left the original state unchanged. The unrelated
telemetry insert succeeded. These small synthetic tests with injected delay are
not capacity results. Test timeout and delay are development-only; long reads
still hold locks. Production timeout policy and representative load tests remain.

## Real-rig mapping review

Complete one row per proposed curve, with rig and well ownership established
from explicit assignments. Leave publication disabled until an authorized
engineer verifies every value against the installation's source documentation.
Existing conversion is provenance only: historian values must not be scaled a
second time. Never infer a unit or fill a missing source value.

| Rig / device | Source tag and address | Raw type/unit | Existing conversion | Historian field/unit | Proposed mnemonic/unit | Evidence / verifier / date | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| To be reviewed | To be reviewed | To be reviewed | To be reviewed | To be reviewed | To be reviewed | To be reviewed | Unverified; disabled |

## SLB client and trial prerequisites

1. The isolated browser covered synthetic rotation, grant removal, revocation,
   and adjacent/overlapping assignment checks. Complete representative load,
   timeout-policy, protocol/error and deployment/security
   reviews. Do not run the development server as a production service.
2. Verify real installation mappings, stable well/wellbore/log identifiers,
   assignment boundaries, units and data quality with the rig engineer.
3. Agree TLS termination, trusted CA and DNS hostname, client authentication,
   rig grants, firewall access, logging and retention with the site operator.
   Configure the exact public HTTPS URL; forwarded headers are ignored.
4. Agree the finite overlap/replay and reconciliation procedure above; document
   residual missed-late-data risk and do not promise lossless delivery.
5. With SLB, agree test window and scope. Provide their client with the approved
   HTTPS WSDL, CA chain and a separately provisioned read-only credential via
   an approved secure channel. Do not put credentials in URLs, screenshots or logs.
6. Check authenticated discovery and an agreed historical interval against
   verified source values; then inspect newly arriving readings and boundaries.
   Record client/version, requests, timestamps, observed results and errors.
7. Mark interoperability verified only after SLB's actual client has passed
   the agreed test. Stop and investigate missing, stale or incorrect readings.
