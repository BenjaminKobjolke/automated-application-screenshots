# Recovering an owned Android live session

For durable failed-start evidence, original-attempt replay and the separately authorized legacy
retirement command, see the [owned startup and retirement contract](LIVE_OWNED_START.md). Machine-readable
examples of a complete restoration request and its completed reply are
`docs/contract-fixtures/recovery-request.json` and
`docs/contract-fixtures/recovery-reply-restoration-complete.json`.

`--live-recover-owned` and the compatible `--live-stop-owned` entry point can recover a shared Android live session whose reservation is in `error`. They let the same authorized caller restore the app and device state recorded in its durable journal, even when the emulator must be cold-booted. The reservation remains held until every requested restoration and owned-resource shutdown has been confirmed.

This operation is for a trusted adapter that already owns the session. It does not discover or grant ownership, infer authority from a status response, or take over another caller's session.

For ordinary owned cleanup when no restoration is required, `--live-stop-owned` accepts the
original owner and exact upstream generation without `--restore-request`. Its compatibility
reply has the four fields `schema_version`, `ok`, `action` and `reason`; it does not carry the
recovery reply's `released` and `restoration_complete` flags. A `stopped/owned_resources_cleaned`
result is emitted only after recorded server and launcher shutdown, attributable unchanged
session and owner metadata removal, and matching reservation release are confirmed. If any
identity or metadata evidence is uncertain, cleanup fails and preserves ownership evidence.
Exit code zero or reservation absence without that evidence is not release proof. Keep the
adapter journal on every refusal or failure and retry only with the same owner and generation.

## Discover support

Before relying on recovery, call the read-only status command and check the returned capabilities and schema version:

```text
uv run screenshot-tool --live-status path/to/session
```

The response advertises:

```json
{
  "capabilities": {
    "stop_owned_error_recovery": true,
    "recover_owned": true,
    "adapter_restoration": true
  },
  "recovery_schema_version": 1
}
```

The actual response also contains the existing status fields. A caller choosing stop-command compatibility must require `stop_owned_error_recovery: true`; a caller using the dedicated command must require `recover_owned: true`. Both require `adapter_restoration: true` and a supported `recovery_schema_version`. Status is read-only evidence: it does not authorize recovery or takeover. Recovery progress is returned only when the status caller matches the recorded owner.

Status never returns the session control token, process ids, ports, credentials, or raw logs. Reservation generation and serial details are included only for the matching owner.

## Command and authority

The recovery command is a one-shot command and does not load the screenshot configuration or start Flutter:

```text
TICKETS_SHARED_DRIVER_OWNER=<original-owner> uv run screenshot-tool --live-recover-owned path/to/session --expected-generation <upstream-generation> --restore-request path/to/request.json
```

On PowerShell, set the same environment variable for the command:

```powershell
$env:TICKETS_SHARED_DRIVER_OWNER = "<original-owner>"
uv run screenshot-tool --live-recover-owned path/to/session --expected-generation <upstream-generation> --restore-request path/to/request.json
```

The owner is the original non-secret caller id authorized to operate the session. Use the same value as for owned startup; it must contain 1–128 ASCII letters, digits, `.`, `_` or `-`. The expected generation is the upstream generation returned by this tool when the adapter started the session. It is required and is never read from status or inferred from the folder. The adapter's own app generation is a separate value and must not be passed in its place.

The caller supplies the original reservation folder and the exact expected upstream generation. The request names the same AVD as that reservation. Missing, unreadable, mismatched, or replaced ownership evidence is not permission to clean up another generation. Ordinary sessions remain outside this recovery operation.

### Historical ownerless session records

Ordinary `--live-stop-owned` cannot verify the historical #21179 session records. Their owner
markers are absent, the reservation is no longer present, and the retained session metadata
reports an ordinary session rather than a live owner binding. The old attempt's journaled
generation does not recreate the missing provider-side proof of which server process published
that metadata. Do not retry with another owner, infer ownership from a zero exit or absent
reservation, or remove the files manually. Keep those records untouched unless a separate,
explicitly authorized recovery path can bind the original durable request, exact folder and
provider evidence and prove resource shutdown. If those bindings are unavailable, the missing
evidence must be resolved through separately authorized recovery; this command cannot adopt the
records.

For callers that need to keep the existing stop entry point, provide the complete request on its first recovery call:

```text
TICKETS_SHARED_DRIVER_OWNER=<original-owner> TICKETS_SHARED_DRIVER_GENERATION=<upstream-generation> uv run screenshot-tool --live-stop-owned path/to/session --expected-generation <upstream-generation> --restore-request path/to/request.json
```

`--expected-generation` is optional for `--live-stop-owned` when `TICKETS_SHARED_DRIVER_GENERATION` is set. If both are supplied, they must be valid and identical; empty, malformed or conflicting values fail before effects. The generation is still required to recover an `error` reservation. It is also applied to ordinary cleanup when supplied. Calls without a generation retain their legacy non-recovery behavior, including partial-start cleanup.

After the first successful claim persists the request, retry with the same owner and generation and no `--restore-request`:

```text
TICKETS_SHARED_DRIVER_OWNER=<original-owner> TICKETS_SHARED_DRIVER_GENERATION=<upstream-generation> uv run screenshot-tool --live-stop-owned path/to/session
```

The stop command loads and validates the exact saved request and progress. If both a saved request and a new request are present, they must match. A matching `error` reservation without either request source returns `restoration_request_required` and leaves its evidence unchanged. A matching completed receipt is reported as a successful `noop`; the stop command keeps its legacy four-field JSON response and exit codes, while `--live-recover-owned` keeps its richer recovery response.

## Request schema

Write the complete request from the adapter's durable restoration journal before invoking the command. The request is a strict, versioned JSON object limited to 64 KiB. Every field is required; `null` explicitly means the journal has no obligation of that kind:

```json
{
  "schema_version": 1,
  "avd": "Example_Reserved_AVD",
  "restoration": {
    "uninstall_package": "com.example.validation",
    "rotation": {
      "accelerometer_rotation": "1",
      "user_rotation": "0"
    },
    "network_enabled": true
  }
}
```

`uninstall_package` is an Android application identifier or `null`. `rotation` is an object containing both saved Android string values, or `null`; `accelerometer_rotation` accepts `"0"`, `"1"` or `"null"`, and `user_rotation` accepts `"0"` through `"3"` or `"null"`. A value of `"null"` deletes that setting and recovery verifies that it is absent. `network_enabled` is a JSON boolean or `null`.

Unknown fields, missing fields, duplicate JSON keys, type coercions, malformed JSON, unsupported schema versions, invalid package or AVD names, and requests over the size limit are rejected before device effects. Invalid request details and raw input are not included in the public reply or logs.

The adapter must not omit an obligation to make recovery easier. A canonical SHA-256 digest binds the complete request to the owner, expected upstream generation, canonical session folder, and AVD. Recovery persists the request before device changes. Every retry must use the same request; a retry cannot clear a pending obligation, change a package, or replace a saved baseline.

## Recovery behavior

A retry recognises a recovery-launched emulator that outlived its launcher when it has the same
AVD, the recorded launcher as its parent, a later start time and (when known) the recorded port.
It records that child and reuses it under the normal identity checks. A recorded launcher that is
gone with no surviving child no longer blocks recovery. A failed cold boot stops the launcher's
whole process tree. A new device's transient `offline` state is tolerated until the 180-second
boot limit. Unreadable identities and same-AVD or same-serial devices the tool cannot prove it
started are still refused and never killed.

Recovery serializes against owned cleanup for the whole device lifecycle. It first verifies the exact owner, upstream generation, folder, AVD and error reservation, then fences the reservation as not ready. The persisted recovery record blocks ordinary startup, stop and cleanup paths from bypassing pending work.

If the recorded emulator is still present, recovery reuses it only when its saved process identity, serial, and AVD association can all be proved. Otherwise it may cold-boot the same reserved AVD only after proving the old resources are gone and checking that no unowned or ambiguous same-AVD occupant exists. A device that is offline, unreadable, reused, or occupied by another process is not adopted or killed.

Cold boot uses the existing writable AVD data. It does not wipe or clone the AVD, load or save emulator snapshots, launch the app, start Flutter, or perform account activity. The original process and serial evidence remain separate from any recovery-launched process and serial so an interrupted retry can identify only resources this reservation owns.

Recovery applies only the obligations in the immutable request:

- Uninstalls only the named package, then confirms its absence with a successful package-manager query.
- Restores both saved rotation settings, deleting and verifying keys whose saved value is `"null"`.
- Restores network state through Android airplane-mode controls and reads the resulting state back.
- Persists each obligation as `done` only after its postcondition is confirmed; unrequested obligations are `not_requested`.
- Flushes device data and records `restoration_flushed` only after the device sync succeeds. It then confirms shutdown of the proven owned resources, writes a completion receipt, removes only matching live-session and owner metadata, and releases the exact reservation last.

During shutdown, the tool waits up to 15 seconds through ADB's transient `offline` state or an emulator that remains listed but no longer answers its AVD-name query. If the serial is not confirmed gone, guarded process-tree cleanup follows only after the saved process identity, AVD and port still match. The serial must then disappear from a fully readable ADB inventory within 10 seconds; inventory that remains unreadable keeps the reservation held. Recovery also stops qemu children proven to have been launched by its recorded emulator process. Offline or unreadable inventory is not treated as proof that the serial is gone.

The version-1 recovery sidecar accepts the original fields and two additional fields: `restoration_flushed` (false for older sidecars) and `shutdown_failure` (a sanitized stopper reason or `null`). The reason vocabulary is `process_identity_unreadable`, `server_kill_failed`, `server_kill_unconfirmed`, `emulator_kill_failed`, `emulator_kill_unconfirmed`, `serial_process_unconfirmed`, `emulator_shutdown_unconfirmed`, `device_offline`, `device_inventory_unreadable`, and `avd_identity_unconfirmed`.

A retry with all requested work complete and `restoration_flushed=true` checks and resumes shutdown and release without booting. A complete but unflushed legacy sidecar boots once to recheck and flush the saved restoration before shutdown.

The attempt budget is 300 seconds, including a 30-second shutdown reserve. Cold boot is limited to 180 seconds, each ADB call to 30 seconds or the remaining usable budget, and recovery-lock acquisition to 5 seconds. Waits are bounded; recovery does not use a timeout-based release or host-wide ADB restart.

If recovery stops partway through, it keeps the reservation, request and unconfirmed obligations for a retry. The reservation returns to `error` with `ready=false`, its recovery digest and recorded identities intact; interrupted `stopping` claims can also be resumed. Confirmed work is recorded and checked again on retry. A matching completion receipt plus confirmed reservation absence makes a repeated call a successful `noop` with reason `already_recovered`. A matching error record without a saved request returns `restoration_request_required` and remains unchanged until the caller supplies the complete journal request. A missing serial by itself never proves that restoration succeeded.

## Reply and exit codes

The command writes one compact JSON object followed by a newline. All replies include `schema_version`, `operation`, `ok`, `action`, `reason`, `restoration_complete` and `released`. When ownership has been verified, the reply also includes `matched_generation`, `avd` and `request_digest`. When available, `restoration` contains `uninstall_package`, `rotation` and `network_enabled`, each with `pending`, `done` or `not_requested` status.

Successful cleanup returns exit code `0`, `action: "stopped"`, and `reason: "owned_resources_cleaned"`; `restoration_complete` and `released` are both true. An already completed retry returns exit code `0`, `action: "noop"`, and `reason: "already_recovered"` with the same completion flags.

An invalid request returns exit code `2`, `action: "refused"`, and `reason: "invalid_request"`. Invalid command arguments are rejected by the CLI before recovery runs.

An authority or safety refusal returns exit code `4`, `action: "refused"`, with both completion flags false. Stable refusal reasons are `missing_owner`, `invalid_owner`, `not_owner`, `stale_generation`, `ordinary_session`, `ownership_unverifiable`, `request_mismatch`, and `occupied`. Refusals do not authorize a fallback cleanup.

An operational failure returns exit code `1`, `action: "failed"`, and `released: false`. Stable reasons include `process_identity_unreadable`, `device_inventory_unreadable`, `device_offline`, `avd_identity_unconfirmed`, `boot_timeout`, `restoration_failed`, `shutdown_unconfirmed`, and `ownership_unverifiable`. `restoration_complete` and per-obligation progress report what was actually confirmed. Unconfirmed work and the reservation remain available for a safe retry.

Examples below omit optional matched identity and progress fields for readability.

Successful restoration and release:

```json
{"schema_version":1,"operation":"recover_owned","ok":true,"action":"stopped","reason":"owned_resources_cleaned","restoration_complete":true,"released":true}
```

Refused because the generation no longer matches:

```json
{"schema_version":1,"operation":"recover_owned","ok":false,"action":"refused","reason":"stale_generation","restoration_complete":false,"released":false}
```

Failed because the device could not be brought online; the reservation remains held:

```json
{"schema_version":1,"operation":"recover_owned","ok":false,"action":"failed","reason":"device_offline","restoration_complete":false,"released":false}
```

## Caller responsibilities

The adapter must:

1. Hold its own slot lock for the entire recovery attempt so another app run cannot change the journal or use the slot concurrently.
2. Compare the app's authorized generation with its own journal and compare the journaled upstream generation with the session it intends to recover. These generations belong to different systems and are not interchangeable.
3. Check `--live-status` capabilities and schema support before calling recovery. A status response never grants authority.
4. Translate the entire durable app journal into the immutable request, including the AVD, installed package, saved rotation values, and optional network baseline; pass the original owner and upstream generation through the command environment and argument.
5. Call recovery with the exact original owner and upstream generation. On any refusal or failure, retain the app journal and its obligations; do not call ordinary stop as a substitute for restoration.
6. Clear the app's obligations and remove its session folder only after a matching reply confirms `restoration_complete: true` and `released: true`.
7. If the reply is lost, retry the same owner, upstream generation, folder and complete request values. Do not construct a new request from current device state. The durable receipt lets recovery safely finish or confirm the same operation.

A missing capability, incompatible request/reply schema, changed generation, request mismatch, or uncertain ownership must fail closed and keep the app journal intact. The status command is for capability discovery and observation only; it is not a takeover token.

## Relationship to Tickets App integration

Tickets App todo #20259 consumes this contract and performs the specifically approved failed-session retirement and fresh-session lifecycle. This prerequisite implements and tests the screenshot tool's provider operation only. It does not invoke the app driver's cleanup adapter, retire its pinned live session, or perform that real retirement on the caller's behalf.
