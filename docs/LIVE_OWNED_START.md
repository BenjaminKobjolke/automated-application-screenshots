# Owned live startup and retirement contract

This document is the provider contract for the Tickets App adapter. The App must keep its own
slot lock for every command below. App generations and Screenshot Tool generations belong to
different systems and must never be substituted for one another.

## Capability discovery

Run the read-only status command and require the capabilities needed by the operation:

```powershell
uv run screenshot-tool --live-status path/to/session
```

The provider advertises `owned_start_receipts: 1` for durable owned-start receipts and
`legacy_owned_retirement: 1` for the separately guarded legacy path. A status response never
grants ownership or permits adoption.

## Start and replay

The App creates one immutable request for its original attempt and persists those exact bytes
before calling the provider. Example `owned-start-request.json`:

```json
{"schema_version":1,"attempt_id":"attempt-42","app_generation":"8e7d6b2c1aa54b2b84563466e726baa1","slot":1,"expected_avd":"Pixel_9_Demos"}
```

The command folder is canonicalized by the provider. The owner is supplied through
`TICKETS_SHARED_DRIVER_OWNER` and must remain the original owner on every retry:

```powershell
$env:TICKETS_SHARED_DRIVER_OWNER = "tickets-app"
uv run screenshot-tool --config config.json --live-start path/to/session --owned-start-request owned-start-request.json
```

The provider durably records intent and the selected upstream generation before launch effects.
An identical retry reconciles that attempt; it never creates another generation. A different
request for the same owner and attempt is refused. Keep the request and its App journal until
the provider has returned terminal evidence.

If stdout is lost or the adapter restarts, query the same request without config or startup:

```powershell
uv run screenshot-tool --live-owned-start-result path/to/session --owned-start-request owned-start-request.json
```

A missing record is `unknown` (exit 3), not proof that no resource was acquired. Replay never
starts a process and never infers an owner from status.

The acquisition envelope is versioned and includes the original request binding, canonical
folder plus filesystem identity, expected AVD, upstream generation when known, optional serial,
acquisition state and cleanup evidence. States distinguish `unknown`, `intent`,
`acquired_unresolved`, `shutdown_proven`, `upstream_released` and `no_acquisition`. A failed
startup remains `ok: false` even when cleanup is confirmed. Cleanup scope is either `upstream`
or `restoration`; only the latter can discharge the exact complete restoration request. Each
restoration receipt binds its request digest and per-obligation progress.

Example acquisition envelope after a failed start whose upstream resources were confirmed
released (the full reply is `docs/contract-fixtures/owned-start-reply-failed-upstream-released.json`):

```json
{"schema_version":1,"operation":"owned_start","recorded":true,"owner":"tickets-app","request":{"schema_version":1,"attempt_id":"attempt-42","app_generation":"8e7d6b2c1aa54b2b84563466e726baa1","slot":1,"expected_avd":"Pixel_9_Demos"},"folder":{"path":"C:\\sessions\\attempt-42","device":1234567890,"inode":281474976710700},"avd":"Pixel_9_Demos","upstream_generation":"3f1c9a7e5b2d4c6e8a0b1d3f5e7c9a1b3d5f7e9c1a3b5d7f","serial":null,"state":"upstream_released","cleanup_scope":"upstream","released":true,"restoration_complete":false,"restoration":null}
```

The envelope always carries `schema_version`, `operation`, `recorded`, `owner`, the original
`request`, `folder`, `avd`, `upstream_generation`, `serial`, `state`, `cleanup_scope`,
`released`, `restoration_complete` and `restoration`. Without a record, `folder` and
`upstream_generation` are null and nothing is implied. Consumers must validate the schema and
required fields and must not infer restoration completion from upstream release.

Exit codes for `--live-start` with `--owned-start-request`: `0` ready, `1` startup or cleanup
failure (inspect the envelope), `4` refused (`reserved`, `folder_in_use`, `avd_required`,
`attempt_already_started`, `attempt_binding_conflict`, `folder_instance_conflict` or a request
validation reason). Exit codes for `--live-owned-start-result`: `0` replayed
(`attempt_result_replayed`), `3` unknown (`attempt_result_unknown`), `4` refused. A lifecycle
lock that cannot be taken in time answers `acquisition_evidence_unavailable` with
`recorded: false`; retry the same request rather than starting a new attempt.

## Exact-generation cleanup

For a known upstream generation, use the owned recovery contract in [LIVE_RECOVERY.md](LIVE_RECOVERY.md):

```powershell
$env:TICKETS_SHARED_DRIVER_OWNER = "tickets-app"
uv run screenshot-tool --live-recover-owned path/to/session --expected-generation <upstream-generation> --restore-request complete-restore-request.json
```

The complete immutable request must match the original App obligations. Keep the journal and
slot lock until `released` and `restoration_complete` are both true. Serial is optional evidence;
its absence is never proof of cleanup. Unknown or generic no-op results do not discharge work.

## Guarded legacy retirement

For a session that does not need app or device restoration, use the public owned-stop command
with the same owner and the exact upstream generation returned by start:

```powershell
$env:TICKETS_SHARED_DRIVER_OWNER = "tickets-app"
uv run screenshot-tool --live-stop-owned path/to/session --expected-generation <upstream-generation>
```

This command returns the legacy stop-owned reply (`schema_version`, `ok`, `action`, `reason`);
it does not return the acquisition envelope's `released` or `restoration_complete` fields. A
successful `stopped/owned_resources_cleaned` reply is based on the provider confirming shutdown
of the recorded server and launcher identities, removal of unchanged session and owner metadata
attributable to that server, and release of the matching reservation. A refusal or failure is
unresolved; retain the adapter journal. Do not treat exit code zero or reservation absence alone
as proof, because neither establishes that session metadata belonged to the stopped server or
that a replacement session was preserved.

If the session has an error reservation or app/device restoration obligations, use the recovery
command above instead. It binds the complete immutable restoration request and reports `released`
separately from `restoration_complete`.

This operation is restricted to the human-authorized tuple from Tickets App #21172, session
4170, question Q5173, decision `Authorize guarded recovery`: slot 1, App owner
`4ffc5552d0d74cc2a2114636ceab398d`, App generation
`8e7d6b2c1aa54b2b84563466e726baa1`, folder
`D:/CodexTemp/tickets-watcher/temp/tickets-mobile-ui-driver`, AVD `Pixel_9_Demos`. The
provider independently verifies the pinned App journal and its own metadata and proves absence
under lifecycle fences. The adapter must hold its slot lock and build the request from current
durable evidence; it must not guess an upstream generation or use ordinary stop.

The request is a strict JSON object, maximum 16 KiB, with duplicate keys and unknown fields
rejected. Its top-level shape is:

```json
{"schema_version":1,"request":{"schema_version":1,"owner":"4ffc5552d0d74cc2a2114636ceab398d","app_generation":"8e7d6b2c1aa54b2b84563466e726baa1","slot":1,"folder":"D:/CodexTemp/tickets-watcher/temp/tickets-mobile-ui-driver","avd":"Pixel_9_Demos","authorization":"session-4170-Q5173"},"attempt_ended":true,"restoration":{"complete":true,"app_was_installed":null,"network_enabled":null,"rotation":null},"journal":{"sha256":"<64 lowercase hex characters>","schema_version":1,"state":"error","upstream_handle":null,"acquired_resources":[]},"provider_metadata_sha256":"<64 lowercase hex characters>"}
```

Both digest placeholders must be replaced with SHA-256 values from the exact current App
journal bytes and provider metadata bytes. Null or empty obligations are accepted only
when supported journal evidence and the complete declaration agree. `attempt_ended` alone is
not proof that resources are gone.

For this authorized case, supported source evidence must describe schema version 1, the exact
owner, App generation, slot, folder and AVD above, journal state `error`, a null unknown upstream
handle and an empty acquired-resource list. The request's journal digest is over the exact
journal bytes, not normalized JSON. After authorization, the provider makes a read-only
preliminary check before taking the lifecycle or receipt lock. If that check fails, the provider
refuses without writing a receipt or removing metadata. Preliminary evidence alone gives the
provider no authority to retire the session.

With both locks held, the provider reads the current receipt and repeats the full evidence
collection. It rechecks both snapshots and the folder identity, and rejects owner markers, recovery
sidecars, reservations, a live session PID, matching ADB devices, or same-AVD processes. An
unreadable or ambiguous inventory is a refusal. To prepare a new receipt, the provider requires
the metadata to be present and the evidence to match the preliminary observation. A retry uses
the saved receipt and the fresh evidence collected under both locks. The locks stay held through
receipt writes and any metadata removal.

A slow final scan can still consume the existing five-second wait budget for owned start.
Repeated race tests under load measure whether moving the first scan outside the locks is
enough.

```powershell
$env:TICKETS_SHARED_DRIVER_OWNER = "4ffc5552d0d74cc2a2114636ceab398d"
uv run screenshot-tool --live-retire-legacy-owned D:/CodexTemp/tickets-watcher/temp/tickets-mobile-ui-driver --retirement-request retirement-request.json
```

Exit codes are `0` retired or same-receipt retry completed, `1` operational failure, `2` invalid
request, and `4` refused or absence unproven. Replies use operation `legacy_owned_retirement`.
Success returns a durable receipt bound to the exact App tuple, authorization, folder instance,
journal and metadata snapshots, and restoration declaration. Its `upstream_generation` is
explicitly null. It is not an ordinary ownership handle. Refusal leaves the App journal and
folder intact and never kills resources. Stable refusal reasons include
`legacy_authorization_refused`, `legacy_evidence_corrupt`, `legacy_attempt_active`,
`legacy_ownership_conflict`, `legacy_restoration_pending`, `legacy_snapshot_changed`,
`legacy_folder_mismatch`, `legacy_metadata_absent`, and `legacy_receipt_stale`.

## Storage and safety

Acquisition records and retirement receipts live in the reservation store, outside the session
folder: `SCREENSHOT_TOOL_RESERVATION_DIR` when set, otherwise
`~/.screenshot-tool/live-reservations`. Owned-start records are
`acquisitions/acquisition-<sha256(owner NUL attempt_id)>.json`; legacy receipts are under
`acquisitions/legacy-retirements/`. Every command of one adapter must see the same store.
Records are durable and unresolved evidence does not expire automatically.
The provider serializes lifecycle operations, checks folder identity and source snapshots again
before committing proof, and fails closed on uncertain inventories or replacement state. The
adapter must retain its journal on every failure, refusal, unknown result or incomplete receipt.

Owned cleanup removes metadata only when the current session snapshot is attributable to the
recorded server and remains unchanged through removal. Missing metadata is distinct from
unreadable, malformed, or replaced metadata. Uncertain metadata keeps the owner marker and
reservation available for a supported retry or recovery. A process exit, a missing reservation,
or a successful generic stop response on its own does not prove that release completed.

No command in this contract should be run against the real legacy folder as part of provider
contract verification. Tickets App #21172 owns integration and the authorized real retirement.

## Adapter duties

- Persist the exact request bytes in the App journal before the first start call, and send the
  same bytes, folder and owner on every start retry and replay. A new attempt id is only allowed
  after the old attempt has terminal evidence (`no_acquisition` or `upstream_released`).
- Keep App generations and provider generations apart. The provider generation comes only from
  `acquisition.upstream_generation` of a recorded envelope; never take it from status.
- Treat `serial` as optional evidence. Exact-generation cleanup works without it.
- Match receipts before clearing anything: the envelope `owner`, `request` and `folder` must equal
  the journal entry, and `restoration.request_digest` must belong to the complete restoration
  request the journal still holds. Hold the App slot lock, re-read the current journal
  obligations, and clear only those the receipt proves (`released` and `restoration_complete`).
- A refusal, `unknown`, `acquisition_evidence_unavailable` or `folder_instance_conflict` never
  clears the journal. A replaced or recreated session folder is a different instance; the
  original evidence stays readable only through the original folder identity.
- Use legacy retirement only for the tuple named above, with request values copied from the
  current journal and provider metadata bytes. Its receipt never becomes an upstream generation.

## Machine-readable fixtures

`docs/contract-fixtures/` holds one example per case. Request files are exact command input;
each reply file is `{"command", "exit_code", "reply"}`. The unit test
`tests/unit/test_live_contract_fixtures.py` parses them with the provider's own parsers and
rebuilds every acquisition envelope, so a contract change that is not reflected here fails.

| Case | Fixture |
| --- | --- |
| Owned-start request | `owned-start-request.json` |
| Refusal before acquisition | `owned-start-reply-refused-before-acquisition.json` |
| Acquired, cleanup unresolved | `owned-start-reply-acquired-unresolved.json` |
| Failed start, upstream cleanup confirmed | `owned-start-reply-failed-upstream-released.json` |
| Replay without a record | `owned-start-result-reply-unknown.json` |
| Complete restoration request | `recovery-request.json` |
| Completed restoration reply | `recovery-reply-restoration-complete.json` |
| Replay after completed restoration | `owned-start-result-reply-restoration-complete.json` |
| Legacy retirement request | `legacy-retirement-request.json` |
| Legacy retirement success | `legacy-retirement-reply-retired.json` |
| Legacy retirement refusal | `legacy-retirement-reply-refused.json` |

Race and interruption behavior behind these replies is exercised by the fake-SDK subprocess
suites `tests/integration/test_live_owned_start_receipts.py`,
`tests/integration/test_live_owned_recovery_receipts.py`,
`tests/integration/test_live_legacy_retirement_refusals.py` and
`tests/integration/test_live_owned_cross_operation_races.py` (replaced, renamed or junctioned
folders, late readiness after a fencing stop, replacement generations queued behind the lifecycle
lock, and owned start racing legacy retirement).
