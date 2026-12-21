# Isolated ETP 1.2 experiment

The managed Edge Sync process is localhost-only, WSS-only and Core-only. A
separate, explicitly opt-in development process can advertise a limited
synthetic Discovery/Store/ChannelSubscribe read subset. Neither process is a
conformant 2.1 data server for real rig data, SLB trials or normal operation.
The Edge Sync version indicator correctly keeps WITSML 2.1 unavailable.

The codec uses `etp12_schemas.json`, which records that its Avro definitions
were extracted from Geosiris `etptypes` 1.2.0. The downloaded 2.1 WITSML XSD
package is available locally; independent verification of its download provenance
and the codec definitions remains necessary. No 2.0 schemas have been
substituted. Authentication uses the disposable development client
database. The opt-in synthetic Discovery/Store/data tests recheck per-rig
grants and revocation. Mutation protocol messages are not negotiated;
after an open Core session, a request using an unnegotiated protocol returns
ETP error 4 (`EUNSUPPORTED_PROTOCOL`) without closing the session.

From `backend`, with the disposable database running:

```powershell
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:PYTHONPATH='.'
..\runtime\python\python.exe tests/check_etp12_core_dev.py
```

The test creates a temporary CA and localhost server certificate, starts the
service at `wss://localhost:18444/etp12`, and checks a Core session with a
separate client process, invalid credentials, revoked/no-grant clients,
closure, reconnect, malformed messages, idle timeout, a modification request
and a hostname mismatch. The client uses an independent Avro serialization path but
the same bundled schema definitions, so this is not an independent standards
conformance or interoperability test. The test certificate and server are
removed/stopped afterward. No PLC or central sync is involved.

To use the isolated Edge Sync lifecycle controls, set `WITSML_DEV_ETP_CERT`,
`WITSML_DEV_ETP_KEY` and `WITSML_DEV_ETP_CA` to the localhost test certificate,
private key and trusted CA paths before starting the isolated app. The private
health probe verifies the CA and hostname. `check_etp12_lifecycle_dev.py`
generates temporary certificates and tests the managed processes independently.

The official WITSML v2.1 package is Open Group product V230:
https://publications.opengroup.org/standards/energistics-standards/current-versions/v230
The page identifies WITSML 2.1 XSDs and its Energistics common dependency; the
Energistics developer page identifies that dependency as common 2.3. The product
page displays `Login to Download` and requires agreement to the Energistics
Product License. The user must sign in and personally review/accept any terms;
the user has supplied a package with WITSML 2.1 and Common 2.3 schemas.
The local archive is `C:\Users\Kanak\Downloads\witsml_v2.1.zip` with SHA-256
`63F62DD979F201DBD6D8D84FB11072074A8DE35EBE03A585B247F2840533568B`.
Its schema headers identify Energistics and version 2.1, but the download source
and file hash have not been independently authenticated against an official hash.
ETP 1.2 is listed separately as product V234:
https://publications.opengroup.org/standards/energistics-standards/current-versions/v234

After extracting the package outside application and production directories,
run `..\runtime\python\python.exe tests/check_witsml21_schemas.py <package-root>`.
The schema resolves Common 2.3 locally, accepts a synthetic Well and rejects an
invalid attribute. On 2026-12-09, independently supplied XML examples in Downloads
validated for Well but failed for Wellbore, Log, ChannelSet and RigUtilization.
They must not be treated as schema-valid server responses. This check does not
implement ETP discovery, Store or channel protocols.

## Object diagnosis and isolated building blocks

The existing downloaded examples fail validation as follows: Wellbore is missing
its required `Well` reference; Log has a `Channel` where the schema requires a
`ChannelSet`; ChannelSet's nested Channel fails before `Mnemonic` because its
inherited `ActiveStatus` is missing; RigUtilization is missing required content.
These are validation errors in the existing examples, not proof that correcting
only the first error will make them valid. RigUtilization is outside the initial
read workflow and remains deferred.

`services/witsml21_dev_objects.py` builds isolated Wellbore, Log and ChannelSet
headers with explicit UUIDs and well/wellbore references. The schema test validates
these synthetic headers and rejects a missing reference. The opt-in ETP process
uses these builders for schema-validated Store responses. The official Channel schema
requires `GlobalMnemonic`, `ChannelPropertyKind`, `LoggingCompany` and `Index`
in addition to mnemonic, data kind and unit. The isolated development schema's
version 3 adds explicit per-curve property-kind and logging-company references,
global mnemonic, review evidence and verification status. Existing references
are not inferred. The development Edge Sync section can save and review them;
an explicit synthetic publication step connects reviewed records to the opt-in
Channel registry and reads, not to the managed normal-use process.
Referenced objects are not resolved or semantically verified by the form.
By default the service advertises only ETP Core and remains unavailable for normal use.

The isolated builder also constructs a Channel when explicit property-kind and
logging-company UUIDs, qualified types and titles are supplied, along with the
required global mnemonic, data kind, unit and index kind/unit/direction/mnemonic.
Synthetic fixtures validate against the supplied XSD; missing property-kind
references are rejected. XSD validation does not prove the referenced objects
exist or that their meanings are correct. No real company or property kind is
inferred, persisted, or published by this experiment.

`services/witsml21_dev_catalog.py` provides explicit identity registration in
the disposable development database. It does not automatically install tables,
register application data, or enable ETP Discovery/Store. The standalone
`tests/check_witsml21_catalog_dev.py` creates a temporary database schema, verifies
stable UUIDs after reconnect, isolation for two wells, and rejection of an
unconfigured log, then removes that temporary schema.

The official ETP 1.2 specification, section 8.2.1-8.2.2, requires graph-aware
discovery, canonical URIs, resource change timestamps and tombstone retention.
The opt-in publication catalog now has stable UUIDs, transactional revisions,
change timestamps and deletion tombstones. Existing objects begin tracking at
explicit publication time; earlier history is not invented.
Store remains unadvertised by default. An explicitly enabled, isolated experiment supports
only default-dataspace Well `GetResources`, with no edges, object counts or
secondary expansion. It returns an explicit error for unsupported query shapes.
It is not full Discovery: deleted-resource retrieval, graph traversal, paging,
and independent interoperability testing remain incomplete. Do not use it for
normal operation or real-rig publication.

The isolated test additionally enables `WITSML_DEV_ETP_WELL_STORE=1` and sets
`WITSML21_SCHEMA_ROOT` to the extracted WITSML 2.1 package. Store negotiation
then supports only read-only `GetDataObjects` for explicitly published Well
UUIDs, with a maximum of 20 URIs per request. Each returned XML document is
validated against the supplied WITSML 2.1/Common 2.3 schema before sending.
Malformed Well URIs return EINVALID_URI (9); unknown, deleted, and unauthorized
Well UUIDs return ENOT_FOUND (11), without revealing cross-rig existence. Put and
delete requests are denied. Store and Discovery can be enabled separately;
neither is enabled for normal use.

With `WITSML_DEV_ETP_WELLBORE=1` explicitly set as well, the isolated service
can negotiate `witsml21.Wellbore`. Publish a parent Well first, then explicitly
publish its configured Wellbore with the development catalog. The supported
discovery query starts at the canonical parent Well URI, uses `scope=sources`,
`depth=1`, `navigableEdges=Both`, and does not request edges, counts or secondary
expansion. Store retrieves a Wellbore by its canonical URI and validates the XML;
the parent Well reference is included. Both operations recheck the rig grant.
Other traversal forms, deleted-resource retrieval and full Discovery remain
unsupported. Setting `WITSML_TEST_BORE=1` when running
`tests/check_etp12_well_discovery.py` exercises this Wellbore path, including
schema validation, cross-rig denial, unknown/deleted Wellbores, updates, rollback
and service restart. The client is a separate TLS-verifying process but shares
the bundled Avro schema definitions; this is not independent interoperability
or SLB testing. The later opt-in ChannelSet/Channel and partial data path is
described below; it remains unavailable in the managed normal-use process.

With `WITSML_DEV_ETP_LOG=1` explicitly set alongside the Wellbore flag, the
isolated service can negotiate `witsml21.Log`. Publish its configured parent
Wellbore first, then explicitly publish the Log in the development catalog.
The supported discovery query starts at that canonical Wellbore URI, with
`scope=sources`, `depth=1`, `navigableEdges=Both` and no edge/count/secondary
expansion. Store returns a schema-validated Log header with its Wellbore
reference. ChannelSet is optional in the supplied Log schema and is not
fabricated. This header contains no drilling readings. Other graph traversals,
deleted-resource retrieval and full protocol conformance remain unsupported.

Set `WITSML_TEST_LOG=1` when running `tests/check_etp12_well_discovery.py` to
exercise the synthetic Well-to-Wellbore-to-Log chain through a separate
TLS-verifying client. It validates the Log schema and parent UUID and tests
cross-rig denial, unknown/deleted Logs, updates, rollback and service restart.
The client shares bundled Avro definitions, so this is not independent
interoperability or SLB validation. The test uses a disposable database schema.

With `WITSML_DEV_ETP_CHANNEL_METADATA=1`, the opt-in process negotiates
ChannelSet/Channel Discovery and Store only after Well/Wellbore/Log are enabled.
The registry publishes only explicit, enabled and verified synthetic mappings
whose historian/output units match and whose required references have review
evidence. Returned Log/ChannelSet/Channel XML validates against the supplied
WITSML 2.1/Common 2.3 XSD. Discovery supports only Log -> ChannelSet and
ChannelSet -> Channel targets at depth 1 with Primary edges and no expansions
(the earlier synthetic client's Both value is still accepted for compatibility).
Direct cross-rig Store and Discovery requests return not found.

With `WITSML_DEV_ETP_CHANNEL_DATA=1`, Protocol 21 additionally handles
`GetChannelMetadata` and bounded `GetRanges` from the assignment-filtered raw
historian. It returns original synthetic values, null gaps and timestamps,
without new PLC polling or duplicate conversion. Range reads use a
repeatable-read snapshot and bounded 256-record pages; a closed interval excludes its end timestamp, so
the boundary sample belongs to the next Well. Newly inserted samples can be
obtained by another bounded read. A verified Channel with no samples still
has metadata, with null index bounds. This is NOT live subscription, change
notification, or lossless recovery of arbitrary late/corrected samples.

**ETP conformance blocker:** the [official ETP 1.2 specification](https://docs.energistics.org/EO_Resources/ETP_Specification_v1.2_Doc_v1.1.pdf)
section 19.2.3 requires `MaxRangeDataItemCount` of at least 1,000,000 DataItem
records per complete multipart response. The experimental server now
advertises that minimum and streams bounded pages, but has only tested 600
records in one response. Protocol 21 subscriptions, change annotations and
other required behavior are absent. Do not expose
the experimental data flags through managed Edge Sync or claim conformance.

Reproduce the synthetic read test from `backend` with the disposable database
on localhost port 25432 and official extracted XSD package under `%TEMP%`:

```powershell
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:WITSML_TEST_DATA='1'
$env:PYTHONPATH='.'
..\runtime\python\python.exe tests/check_etp12_well_discovery.py
```

Observed on 2026-12-10: the separate CA/hostname-verifying client discovered
Well, Wellbore, Log, ChannelSet and two Channels; retrieved schema-valid XML;
obtained two channels' synthetic historian readings (including a null gap);
rejected cross-rig access, a revoked client and modification requests; put
the exact boundary sample only in the later Well; and repeated the flow after
service restart. `check_witsml21_channel_registry.py` additionally checked
stable identities, rollback, mapping invalidation, empty index bounds and
bounded reads across two assignment intervals with different synthetic devices.
The client and server share bundled Avro definitions, so this is not
independent interoperability or full protocol validation.

For independent Discovery/Store validation, install `pyetp` 1.1.0 into the
temporary test folder and set `WITSML_TEST_PYETP=1` when running the script:

```powershell
..\runtime\python\python.exe -m pip install --target "$env:TEMP\drillbit-witsml-dev\pyetp-client" pyetp==1.1.0
$env:WITSML_DEV_DATABASE_URL='postgresql://witsmltest@127.0.0.1:25432/postgres'
$env:WITSML_TEST_DATA='1'
$env:WITSML_TEST_PYETP='1'
$env:PYTHONPATH='.'
..\runtime\python\python.exe tests/check_etp12_well_discovery.py
```

The separate Equinor client verified WSS and retrieved schema-valid Well,
Wellbore, Log, ChannelSet and Channel XML. Its Windows-only CPU-affinity shim
is confined to `tests/check_etp12_pyetp_client.py`. That library has no
Protocol 21 classes, so Channel metadata/range readings remain tested only by
the project's separate, shared-definition client. Neither test is SLB client
interoperability evidence.

The range producer has a separate lightweight one-million-item queue/count
test (`tests/check_etp12_range_limit.py`). It does not encode those items as
Avro records or send them over WSS. The 600-reading WSS test uses three
multipart frames of 256/256/88, with a bounded two-page queue and a per-frame
send deadline. Normal 2.1 service remains unavailable because subscriptions
and change annotations are not implemented and the full advertised-capability
workload has not passed an independent client test.

`tests/check_etp12_well_discovery.py` creates a disposable database schema,
installs the experimental publication registry and starts a WSS process with
`WITSML_DEV_ETP_WELL_DISCOVERY=1`. A separate client verifies its TLS certificate,
negotiates Discovery and Store, retrieves the Well, and validates its XML. It
checks cross-rig, malformed and unknown URI requests, denied writes, deletion,
live revocation, updates, rollback, and service restart persistence. It also
checks a binding-deletion tombstone. Publication timestamps start when
an existing object is explicitly published, not at an invented past change.
The test shares the bundled Avro definitions and is not independent conformance
or SLB interoperability evidence. No PLC or central sync is used.
