# WITSML remaining work (isolated development)

Current priority (2026-12-14): WITSML 2.1 development was RESUMED at the user's
request; the ChannelSubscribe live-data path is implemented and isolated-tested
(see the first item below). It remains disabled for normal use.

Earlier note (2026-12-10): WITSML 2.1 development is paused at the user's
request. Focus on the isolated WITSML 1.4.1.1 controlled SLB trial; see
[WITSML_1411_SLB_TRIAL.md](WITSML_1411_SLB_TRIAL.md). The 2.1 items below are
not current work or operational claims.

Do not deploy, restart monitoring, poll a PLC, or publish unverified rig data.
Passing synthetic tests is not production readiness or SLB interoperability.

- [x] Isolated WITSML 2.1 experiment: ChannelSet and Channel identities, explicitly reviewed synthetic references, lifecycle and rig-scoped Discovery/Store, with XSD checks. Real reference resolution remains unverified.
- [x] Isolated WITSML 2.1 experiment: ChannelSubscribe GetChannelMetadata and GetRanges return bounded, assignment-filtered synthetic raw history with null gaps and session-scoped IDs. The full protocol is NOT complete or available for normal use.
- [~] ETP 1.2 ChannelSubscribe (2026-12-14): SubscribeChannels, UnsubscribeChannels,
  ChannelData, RangeReplaced, SubscriptionsStopped and GetChangeAnnotations are implemented in
  `witsml_dev_etp12.py`. New samples are found by READING the historian on a timer - no database
  trigger is installed, so a subscriber cannot slow acquisition - and the poll period is advertised
  as `ChangeDetectionPeriod`. Each subscription sends at most one 256-item page per poll, so a slow
  client falls behind rather than growing a server buffer. Corrections are detected only inside a
  trailing 300 s window and reported as RangeReplaced; an older correction is NOT delivered and
  no lossless change stream is claimed. `requestLatestIndexCount` is refused rather than
  approximated. Access is re-checked on every poll, so revocation stops a silent subscriber.
  Covered by `tests/check_etp12_subscribe_dev.py` (18 checks, synthetic, no database): delivery,
  frame correlation, cursor advance, correction, annotation, refusals, unsubscribe, revocation and
  a guard that a range request still leaves the session receiving. STILL OPEN before 2.1 could be
  enabled: an unrelated Protocol 21 client implementation, a database-backed run of this path, a
  real million-record workload, and full Discovery/Store query coverage.
- [ ] ETP 1.2 conformance: test Protocol 21 data with an unrelated client implementation, and resolve full Discovery/Store query coverage. The range capability value and bounded multipart transport are tested only at development scale.
- [~] Newly arriving and late/corrected data: appended samples and corrections inside a 300 s
  window are delivered as ChannelData and RangeReplaced, with the limits stated above. Recovery of
  arbitrarily late or older corrected data is still NOT implemented and must not be claimed.
- [x] WITSML 2.0 / ETP 1.1: removed from scope by user; keep unavailable.
- [ ] WITSML 1.4.1.1: finish read semantics, hardened security, lifecycle and independent-client/schema tests.
- [ ] Integrate actual independent version controls, endpoints and runtime status into Edge Sync.
- [ ] Complete verified per-installation configuration, migrations, grants, audit retention and secure transport.
- [ ] Browser-test administration and lifecycle; test TLS/WSS, security, isolation, concurrency, rollback and restart.
- [ ] Run relevant application and Edge Sync regressions and document installation, recovery and rollback.
- [ ] Real-rig engineering verification and actual SLB interoperability remain separate external acceptance steps.

Current baseline: experimental 1.4.1.1 SOAP and opt-in 2.1 ETP
Well/Wellbore/Log/ChannelSet/Channel Discovery and Store, plus a partial
ChannelSubscribe read path, have isolated synthetic tests. The managed 2.1
service remains Core-only and unavailable for normal use. Inbound WITSML 2.0
is not implemented and was explicitly removed from scope.

## Current checkpoint

- The supplied 2.1 XSD and Common 2.3 schemas are extracted under
  `%TEMP%/drillbit-witsml-dev/witsml21-official`. The official ETP 1.2 Avro
  package remains in Downloads. The 2.0/1.1 packages are no longer required.
- `witsml21_dev_channels.py` persists synthetic ChannelSet/Channel UUIDs and
  lifecycle with publication review. The opt-in server validates returned XML
  with the supplied XSD and enforces rig grants. Verified synthetic mappings
  are NOT evidence for real rig units or external reference objects.
- `WITSML_TEST_DATA=1 tests/check_etp12_well_discovery.py` runs a separate
  CA/hostname-verifying client through discovery, Store, metadata, actual
  synthetic historian values, null gaps, bounds, revocation and restart. The
  two processes share the bundled ETP Avro definitions, so this is not
  independent interoperability evidence.
- `check_witsml21_channel_registry.py` checks a Channel with no samples,
  null metadata bounds, an empty range, and two assignment intervals using
  different synthetic devices without publishing the intervening gap.
- The opt-in Protocol 21 path now advertises the official minimum
  `MaxRangeDataItemCount=1,000,000` (DataItem records per complete multipart
  response), streams 256-record pages from a repeatable-read snapshot, and
  rejects client limits below that minimum. A 600-record response was tested
  in three frames; a million-record response was not. Subscriptions, change
  notifications and arbitrary late/corrected-data recovery are not implemented,
  so this experiment MUST NOT be exposed as a normal 2.1 service.
- Next: correct those protocol gaps before enabling 2.1; complete service/UI
  integration and controlled external-client testing. Do not install the
  experimental historian change journal on the rig.
- Existing test entry points: `tests/check_witsml21_schemas.py`,
  `tests/check_etp12_well_discovery.py` with `WITSML_TEST_LOG=1`, and
  `tests/check_etp12_core_dev.py`. These share bundled Avro definitions and do
  not establish independent interoperability or SLB compatibility.
- The separate 1.4.1.1 Zeep test was rerun successfully against the isolated
  localhost service after removing its brittle exact fixture-count assumption.
  It validated capability, well, wellbore and log XML, 102-timestamp paging,
  sample gaps, direct cross-rig denial and revoked credentials. The managed
  lifecycle test also passed when supplied the isolated JWT secret. These
  checks do not establish production readiness, conformance or SLB compatibility.

## 2026-12-09 isolated continuation results

- `WITSML_TEST_DATA=1 tests/check_etp12_well_discovery.py`: passed twice per
  run, including restart, synthetic history, null gaps, exact boundary,
  cross-rig and revoked access, malformed/empty requests and write rejection.
  WSS certificate and hostname verification were enabled. Test processes
  stopped and disposable fixtures were cleaned.
- `tests/check_witsml21_channel_registry.py`: passed no-sample Channel
  metadata (including Avro round-trip with null index bounds), empty range,
  per-field bounds, two assignment intervals, rollback and invalidation.
- `tests/check_etp12_core_dev.py`, `tests/check_etp12_well_discovery.py` with
  `WITSML_TEST_LOG=1`, `tests/check_witsml21_schemas.py`, and the managed
  SOAP/Core lifecycle test passed. The lifecycle test requires an isolated
  `DATABASE_URL`, `DRILLBIT_ISOLATED_TEST=1`, a temporary data directory,
  official WSDL path, and a synthetic `JWT_SECRET`; omitting the secret causes
  the SOAP child to exit at import, as intended by authentication hardening.
- The separate Zeep SOAP regression passed capability and Well/Wellbore/Log
  XSD checks, two bounded history pages, gaps, credential/rig isolation and
  modification rejection. `check_witsml_admin_dev.py` passed credential
  rotation/revocation and admin enforcement. The versioned migration and
  mocked Edge Sync regression tests passed without external sync traffic.
- Browser workflow was not rerun in this continuation. Independent ETP
  interoperability, protocol conformance, real rig mappings and SLB trial
  remain unverified. Normal 2.1 availability remains disabled.

## 2026-12-10 isolated range continuation

- Official ETP 1.2 section 19.2.3 defines `MaxRangeDataItemCount` as the
  maximum number of DataItem records in one complete multipart range response,
  with a minimum of 1,000,000. The experiment advertises that minimum, keeps
  only two pages queued, and applies a 120-second response deadline. It does
  not claim that a million-record response can be delivered within that time.
- `WITSML_TEST_DATA=1 tests/check_etp12_well_discovery.py` passed WSS with
  certificate/hostname verification, 600 synthetic records in frames of
  256/256/88, cancellation followed by a usable session, gap and boundary
  checks, rig isolation, revocation and restart persistence. Three separate
  processes using the same bundled Avro definitions completed in 21.16 s;
  server RSS peaked at 93,073,408 bytes and the assignment update reported
  0.0 ms. The direct range worker limit/timeout test observed 576,993 bytes
  Python allocation peak and 1,589,248 bytes RSS delta. These are small
  synthetic workloads, not capacity or independent interoperability proof.
- `check_witsml_dev_migrations.py` passed clean install, upgrade, guarded
  rollback and retention; `check_edge_sync_mocked.py` passed without external
  network traffic. A localhost-only SOAP development service was then started
  on port 18081: `check_witsml_admin_dev.py` passed admin/viewer enforcement,
  client rotation/revocation and redacted audit; the separate Zeep client
  passed official Well/Wellbore/Log XSD checks, 102 timestamps over two pages,
  null gaps, rig isolation, revoked access and modification rejection. That
  service was stopped after testing.
- `check_etp12_range_limit.py` passed a synthetic producer-only test of exactly
  1,000,000 lightweight items before the range-limit signal in 0.09 s, with
  135,168 bytes measured process RSS increase. These items were not real Avro
  DataItem records and did not traverse SQL or WSS; this is only a bounded
  queue/count check, not a million-reading interoperability or capacity test.
  The WSS range test passed again after a per-frame send deadline: three
  clients completed in 26.23 s, the assignment update took 15.0 ms and server
  RSS peaked at 92,930,048 bytes. Only 600 readings per client were exercised.
- Full browser workflow tests, an unrelated Protocol 21 data client, full
  subscriptions/change annotations, and a million-record end-to-end test
  remain open. The managed 2.1 option stays unavailable.
- Isolated browser test on a separate Vite port with the guarded full-app mode:
  a synthetic admin signed in, saved a synthetic rig profile, reloaded Edge
  Sync and observed it persisted; management audit recorded the save. The
  panel showed 1.4.1.1 stopped, 2.1 unavailable, stale data, and PLC status
  unknown as separate states. Starting the Core-only test without TLS files
  produced a visible failed status naming the missing certificate/key/CA;
  Stop returned it to stopped. After applying migration version 3 only to the
  disposable database, Load Configuration removed the channel-reference
  migration warning. This did not browser-test a 2.1 data service, assignment
  editing, verified Channel references, or live readings.
- Equinor `pyetp` 1.1.0 was installed only under `%TEMP%/drillbit-witsml-dev/pyetp-client`.
  Its Windows CPU-affinity call needed a client-process-only shim. This
  unrelated client exposed two server handshake/discovery incompatibilities:
  missing advertised XML format and rejection of valid Primary navigation.
  Both were corrected. With `WITSML_TEST_CHANNEL=1 WITSML_TEST_PYETP=1`, it
  passed verified-WSS Discovery and official-XSD Store retrieval of synthetic
  Well, Wellbore, Log, ChannelSet and Channel. `pyetp` does not implement
  Protocol 21, so its success does NOT validate GetChannelMetadata/GetRanges.
- A combined `WITSML_TEST_DATA=1 WITSML_TEST_PYETP=1` run initially failed
  the 60-second concurrent workload threshold at 78.20 s (server RSS peak
  93,863,936 bytes). The ETP server had re-run PBKDF2 on every frame. It now
  authenticates at connection and checks an in-memory credential stamp against
  the active stored hash plus current rig grants on every request, preserving
  rotation/revocation invalidation without repeating PBKDF2. After this change
  the same combined synthetic workload passed: three clients in 8.30 s,
  assignment update 16.0 ms, server RSS peak 93,192,192 bytes. One additional
  pre-fix run without `pyetp` took 59.17 s, showing the old variability.
  No production-capacity claim follows from these small tests.
- Final combined rerun after adding active credential-rotation coverage passed:
  three synthetic clients in 10.31 s, assignment update reported 0.0 ms,
  server RSS peak 94,011,392 bytes. The rotated client's existing WSS session
  closed with code 1008 on its next request; the separate existing test also
  exercises live revocation. The `pyetp` object graph and the shared-definition
  ChannelSubscribe range tests both passed in that run. A 0.0-ms changeover
  measurement is timer-resolution/timing dependent, not proof of zero wait.
- Protocol 21 `SubscribeChannels`, `UnsubscribeChannels`, `ChannelData`,
  `RangeReplaced`, `SubscriptionsStopped`, and `GetChangeAnnotations` are still
  absent. `witsml_dev_changefeed.py` is a disposable-database experiment only:
  its telemetry trigger takes an advisory transaction lock on writes and does
  not yet supply an ETP-compliant monotonic change time. Installing it on the
  rig would risk slowing acquisition. Timestamp-only overlap/replay cannot
  recover arbitrarily late or corrected samples; no lossless delivery is
  claimed. An independent Protocol 21 client and real million-record WSS
  workload remain required before 2.1 can be enabled normally.
