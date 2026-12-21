# Review package: synthetic WITSML 1.4.1.1 SLB connection

**Prepared, not activated (2026-12-10).** Do not run the activation steps until
the site/SLB network and security owners approve them. The current SOAP service
is experimental, uses only `postgresql://witsmltest@127.0.0.1:25432/postgres`,
and cannot be pointed at the rig database. PLC acquisition is unchanged.
WITSML 2.1 work is paused. See [WITSML_1411_SLB_TRIAL.md](WITSML_1411_SLB_TRIAL.md)
for the synthetic protocol test and limitations.

## Exact candidate address and decisions

Observed on this host (`LAPTOP-R29849PF`): Wi-Fi `172.20.10.3/28` is the only
usable non-loopback IPv4 address. WSL `172.25.96.1` is not an SLB endpoint;
VPN/link-local interfaces have no usable routed address. No DNS suffix, route
from SLB, inbound trial firewall rule, or persistent trial certificate was
verified. Wi-Fi may change. **Candidate only:**

```
SOAP: https://172.20.10.3:18443/witsml
WSDL: https://172.20.10.3:18443/witsml?wsdl
```

This is not a currently running URL and must not be sent to SLB yet. If SLB
cannot reach this Wi-Fi address, select the actual trial host's fixed rig-network
IP or approved DNS name, issue a matching certificate, and update the startup
script's SAN check/endpoint before activation. An IP URL requires an **IP SAN**,
not merely a DNS SAN or CN. The exact SLB source IP and network route must be
confirmed; do not open this port to `Any` or the whole subnet.

Review/approve these changes before any activation:

1. Isolated test host and fixed target IP/DNS reachable from the SLB client;
   SLB source IPv4 address, routing, Wi-Fi stability and approved test window.
2. TCP 18443 inbound, limited to that source and local trial IP, with no
   broader overlapping allow rule or network ACL. No other app ports are needed.
3. Organization-approved CA-issued persistent PEM server certificate, private
   key and CA bundle in a restricted directory **outside the repository**, for
   example `C:\ProgramData\DrillbitTwin\witsml-trial\tls`. The certificate must
   have Server Authentication EKU, the exact trial IP in IP SAN, a valid chain,
   and a renewal owner/date. Give SLB only the public CA chain, never the key.
4. A dedicated `slb-trial-synthetic` HTTP Basic account, granted only `rig-b`.
   The disposable catalog currently has exactly one rig-b well: `well-6`
   (Synthetic Second Well), `synthetic-bore`, `synthetic-log`, `HKLD` from
   synthetic `LOAD_KN` in kN. If this cardinality changes, provisioning refuses.
   The password is entered interactively and never appears in command history,
   code, URL or access logs. This account is **not created yet**.
5. Agree the finite 5-minute synthetic replay window and correction procedure
   below. Decide separately whether the SLB client's query subset matches the
   experimental server. No real engineering mappings are approved.

## Certificate and firewall preparation (after approval)

Have the approved CA issue `fullchain.pem` and `server.key` for the selected
trial IP, and supply `ca.pem` for the client trust chain. Store them in the
restricted directory. Grant read permission on the key only to the account
running the trial process and site administrators; do not put keys in this
repository or transfer them to SLB. Have the SLB team import/trust `ca.pem`.
The certificate preflight checks IP SAN, current validity, Server Auth EKU,
key match and parseable CA. It does **not** replace remote chain and hostname
verification.

From an elevated PowerShell console, after confirming the actual source IP and
Windows network profile, create the source-limited rule (replace the two
bracketed values with reviewed values):

```powershell
$trialIp='172.20.10.3'
$slbIp='<APPROVED_SLB_SOURCE_IP>'
New-NetFirewallRule -DisplayName 'WITSML 1411 SLB synthetic trial' `
  -Direction Inbound -Action Allow -Enabled True -Profile <APPROVED_PROFILE> `
  -Protocol TCP -LocalAddress $trialIp -LocalPort 18443 -RemoteAddress $slbIp
```

Review the resulting address and port filters and check for other rules that
allow TCP 18443 more broadly. The [Microsoft firewall cmdlet](https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallrule?view=win10-ps)
supports `LocalAddress`, `LocalPort` and `RemoteAddress` restrictions. Network
firewall/ACL changes, if required, are a separate site-owner action.

## Credential and startup (after approval)

From `DrillbitTwin_Windows_Offline\backend`, review scope without writes:

```powershell
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
..\runtime\python\python.exe -c 'from sqlalchemy import create_engine; from services.witsml_dev_access import DEV_DB,install_dev_access; install_dev_access(create_engine(DEV_DB))'
..\runtime\python\python.exe -I tests\manage_witsml_slb_synthetic_client.py
```

The first command applies the tested version-4 client-activity migration only
to the disposable database. Do not run it against the rig database.

After approval, run with `--create`. It prompts twice for a new password of at
least 16 characters and grants only `rig-b` in one transaction. Deliver the
password through the approved secret channel, not email/chat or a URL.

In a dedicated **foreground** PowerShell console from the application root:

```powershell
.\backend\tests\Start-Witsml1411SyntheticTrial.ps1 `
  -TrialIp 172.20.10.3 -SlbSourceIp <APPROVED_SLB_SOURCE_IP> `
  -ServerCertPem 'C:\ProgramData\DrillbitTwin\witsml-trial\tls\fullchain.pem' `
  -ServerKeyPem 'C:\ProgramData\DrillbitTwin\witsml-trial\tls\server.key' `
  -CaPem 'C:\ProgramData\DrillbitTwin\witsml-trial\tls\ca.pem'
```

The script validates local IP, official WSDL, a free port, the exact firewall
source/destination/port and certificate preflight before starting direct HTTPS.
It deliberately removes `DATABASE_URL` from the child environment so the
development administrator routes are **not** exposed on the SLB listener.
Only `/witsml` and the private health route remain; no real PLC or production
database is used. `WITSML_DEV_PUBLIC_ENDPOINT` matches the HTTPS address in
the WSDL. The child ignores forwarded host/protocol headers. No reverse proxy
is required for this direct-TLS synthetic trial.

The Edge Sync **managed** process indicator does not monitor this separately
started foreground network trial and may say `stopped`. For actual trial
runtime status, check its foreground console, `Get-NetTCPConnection -LocalPort
18443 -State Listen`, and a verified authenticated HTTPS WSDL request **from
the SLB host**. Edge Sync's latest mapped sample and recent client-request
records still read the same isolated database; they are not proof of a healthy
network listener. This monitoring gap is a trial limitation, not production
service-lifecycle integration.

To create an actual new synthetic reading between SLB polls, from another
backend PowerShell console with the same `WITSML_DEV_DATABASE_URL`:

```powershell
..\runtime\python\python.exe -I tests\inject_witsml_slb_synthetic.py `
  --value 42.5 --confirm-synthetic
```

Run again with a newly chosen test value, e.g. `43.0`. The injector records
the current UTC acquisition-test time and `trial_source=slb-synthetic-manual`;
it does not copy stale readings, poll a PLC, or touch the real historian.

## SLB acceptance test

1. From the **actual SLB client host**, confirm route to TCP 18443 and load
   the HTTPS WSDL with `ca.pem` trusted and hostname/IP verification enabled.
   Confirm its `soap:address` is the same HTTPS URL. An untrusted/wrong-host
   certificate must fail. Use the dedicated Basic account, not the application
   administrator or the existing synthetic fixture accounts.
2. Call `WMLS_GetVersion` (`1.4.1.1`) and `WMLS_GetCap`, then discover wells.
   The account should see only `well-6`; direct `well-5` or other-rig log
   requests must not disclose data. Discover `synthetic-bore` and
   `synthetic-log`; check `TIME` and `HKLD`/kN metadata.
3. Read the known synthetic historical interval starting
   `2026-01-01T00:00:02Z`, with `returnElements=all;maxReturnNodes=100`.
   Verify 140 kN at the boundary, later fixture points and `+2` pagination.
   Start each next page at the last returned TIME and deduplicate the repeated
   boundary sample by `(well UID, wellbore UID, log UID, TIME)`.
4. Poll a bounded window ending at current UTC time, inject a **new** labelled
   synthetic sample, poll again, disconnect/reconnect the SLB client, and poll
   again. Verify exactly one logical reading per timestamp after deduplication.
   Check the Edge Sync WITSML section for latest mapped sample time and recent
   client requests. PLC state remains unknown/disconnected independently.
5. Exercise a blank gap and the `well-5` to `well-6` boundary. Record client
   version, request XML/options, result codes, returned UIDs/timestamps/units,
   certificate validation and any errors. A SOAP HTTP 200 can contain a
   negative WITSML Result; post-migration activity records show both HTTP and
   WITSML results plus the returned log-data sample count. Older audit rows
   remain unclassified.

For this **sparse synthetic trial only**, propose polling every 15 seconds and
re-querying the previous **5 minutes** on each poll, paginating every response
until complete. Reconcile changed values by object IDs and TIME. A late insert
or correction older than five minutes is not guaranteed to appear; request an
explicit wider historical backfill after any outage or discrepancy. There is
no lossless change stream, no agreed real-rig lateness bound and no guarantee
for arbitrarily old corrections. This replay choice requires SLB agreement
before testing; it is not a production delivery guarantee.

## Shutdown and rollback

1. Press `Ctrl+C` in the foreground SOAP console. Verify no TCP 18443 listener.
2. Revoke the synthetic SLB client from the backend console with
   `..\runtime\python\python.exe -I tests\manage_witsml_slb_synthetic_client.py --revoke`
   while the exact `WITSML_DEV_DATABASE_URL` remains set. The hashed record and
   audit history remain for review.
3. With the exact disposable DB URL set, remove **only** explicitly labelled
   manual trial samples if required:
   `..\runtime\python\python.exe -I tests\inject_witsml_slb_synthetic.py --purge-trial-samples --confirm-synthetic`.
4. In elevated PowerShell remove only the trial firewall rule:
   `Remove-NetFirewallRule -DisplayName 'WITSML 1411 SLB synthetic trial'`.
5. Retain certificates and audit evidence under the site retention policy or
   revoke the certificate through the issuing CA. Do not delete unrelated
   certs, app data, rig database records or monitoring services.

## Evidence already observed / still missing

Observed: the account dry-run confirmed rig-b has only well-6 and the account
is absent; the startup script parsed and refused to launch without its reviewed
firewall rule; an ephemeral certificate passed IP-SAN/key preflight; a separate
Zeep process loaded and called a verified local HTTPS WSDL; synthetic injection
and targeted purge each operated on one labelled row. Prior SOAP tests covered
schemas, gaps, pagination, boundary, reconnect and rig isolation.

**Missing before activation:** approved target host/IP route and SLB source IP,
persistent CA-issued cert/key/trust, source-limited firewall/network ACL,
interactive credential creation and secure handoff, remote HTTPS client test,
and SLB's agreement on replay. Real rig mappings/ownership and actual SLB
interoperability remain unverified. This is not production readiness.
