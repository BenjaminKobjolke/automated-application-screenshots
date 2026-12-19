# iOS store media on macOS

`screenshot-ios-media` captures App Store screenshots and walkthrough videos of a Flutter app
on dedicated iOS Simulators, checks them, writes a review gallery and exports a folder the
Apple App Store updater (`apple-updater`) reads. It never uploads, publishes, signs or records
an owner approval.

Requirements: macOS with Xcode (`xcrun simctl`), a Debug **simulator** build of the app that
connects to the automation connector (`AUTOMATION_HOST=127.0.0.1:<port>`), and `ffprobe` on
PATH for videos. Install the tool with `uv sync` in this repository (macOS skips the Windows-only
dependencies).

## Profile

One JSON file per app, kept in the app repository. Paths are relative to the profile; no
machine paths, simulator UDIDs or credentials belong in it.

```json
{
  "schema": 1,
  "app": {
    "bundle_id": "com.example.app",
    "app_bundle": "../../build/ios/iphonesimulator/Runner.app",
    "app_settings": {"keep_session": "true"},
    "connect_timeout": 240
  },
  "version": "1.0.0",
  "port": 8767,
  "dedicated_simulator_prefix": "Example Media ",
  "status_bar_time": "9:41",
  "appearance": "light",
  "locales": {
    "en-US": {"language": "en", "region": "en_US"},
    "de-DE": {"language": "de", "region": "de_DE"}
  },
  "devices": {
    "APP_IPHONE_61": {"simulator": "Example Media iPhone 17 Pro"},
    "APP_IPAD_PRO_3GEN_129": {"simulator": "Example Media iPad Pro 13-inch (M5)"}
  },
  "scenes": [
    {"name": "01-home", "screen": "home",
     "expected_text": {"en-US": ["Morning walk"], "de-DE": ["Morgenspaziergang"]}}
  ]
}
```

- `locales` keys are App Store Connect locale ids (the updater's list); `language`/`region`
  become `-AppleLanguages (<language>) -AppleLocale <region>` at launch.
- `devices` maps App Store display types (`APP_IPHONE_61`, `APP_IPHONE_67`,
  `APP_IPAD_PRO_3GEN_129`) to a simulator by exact name or UDID; `--simulator SLOT=NAME`
  overrides one for a run. `booted`, unknown, unavailable or duplicate names are refused.
- **Every simulator must be dedicated to media**: its name must start with
  `dedicated_simulator_prefix` (at least 4 characters and not a prefix of default `iPhone…`/`iPad…`
  names). Each locale uninstalls and reinstalls the app, which deletes
  its data on that simulator, so the tool refuses any other simulator (and `doctor` reports it).
- Every scene needs `expected_text` per locale. Frame agreement alone cannot tell a red Flutter
  error screen from the real screen, because both frames show the same error.
- `version` is the app version (`1.0.0`); it names the export folder.

## Commands

| Command | What it does |
|---|---|
| `doctor` | Read-only: macOS, `xcrun`, `ffprobe`, app bundle (bundle id, simulator build, version, content hash of the whole bundle), port free, simulators resolve and are dedicated. |
| `plan` | Lists every shot (slot, locale, scene, expected text). No side effects. |
| `capture` | Captures into a new run, or `--resume RUN_ID`; `--slot` / `--locale` filter (unknown values are errors). Exit 0: every profile shot captured; 1: a capture failed; 3: everything requested was captured but shots outside the filter are still missing (incomplete, not an error). |
| `run` | `capture`, then `validate` and the review gallery. |
| `validate` | Checks a run (see below); exit 1 lists every problem. |
| `review` | Rewrites `review.html` for a run. |
| `export` | Writes `<export>/media/<version>/sets.json` and the files from a validated run, plus the private candidate record `<export>/candidate-<version>.json`; prints the `mediaDigest`. |
| `verify` | `--run R --export E`: every exported file must be the reviewed capture (hash), `sets.json` must be exactly what the profile exports (sets, order, fields), no extra files, and the digest must match the candidate record; prints `mediaDigest`. |
| `record` | Records a walkthrough video for one `--slot` and `--locale` (`--dwell` seconds per scene); with `--app-preview`, records the profile's `app_preview` interaction as an App Store app preview candidate. |
| `check-preview` | `--file F --slot S`: checks any video against the App Preview rules below. |

`plan`, `validate`, `verify` and `check-preview` never run `simctl` (tested). `capture`/`run`
(120 min) and `record` (30 min) stop at an overall deadline (`--deadline-minutes`), which
unwinds like Ctrl-C: settings restored, lock released, app stopped.

```bash
uv run --project <tool> screenshot-ios-media doctor --profile <profile.json>
uv run --project <tool> screenshot-ios-media run --profile <profile.json> --out <build/media>
uv run --project <tool> screenshot-ios-media export --profile <profile.json> --run <run dir> --export <build/media/export>
```

## How a shot is taken

Per device: the simulator must be the run's exact UDID, have the profile prefix and, when the
profile names them, the device type and runtime; it is locked exclusively for the run
(a lock file in `SCREENSHOT_TOOL_SIMULATOR_LOCKS` or `~/.cache/screenshot-tool/simulator-locks`,
released by the operating system even if the process is killed; every run on a machine must use the same
lock folder, since runs with different folders cannot see each other). Boot when shut down (only a
simulator the run booted is shut down again, also by the next run when this one was killed), remember appearance, Dynamic Type size and system
language/region, then set the profile's appearance and `content_size`. Per locale: set the
simulator's system language and region to the store locale and reboot it when they change
(the status bar's date and 12/24-hour clock follow the system locale, and only a full reboot
applies the hour format), then the status bar (`9:41` on the run's date, 100 % charged, full
Wi-Fi and cellular bars; with Xcode 26.2 the iOS 16.4 runtime accepts and lists the override
but does not draw it, so check the status bar in the gallery on an older runtime); terminate, uninstall, install, launch with the locale arguments, wait
for the app to connect and for its diagnostics log to show `fixture-start <fixture_revision>`.
Per scene:

1. connector `navigate` with the profile's `app_settings`;
2. `read_text` must contain every expected string (from the semantics tree, so off-stage
   routes do not count);
3. the connector renders its own frame;
4. `xcrun simctl io <UDID> screenshot --type=png --mask=ignored` into a hidden sibling file;
5. the native capture must agree with the app frame (status bar and home indicator bands
   excluded): mean difference ≤ 12 and worst grid cell ≤ 40, so a system alert, a banner or
   another app fails the shot;
6. the capture is converted to opaque RGB (refused if any pixel is transparent), its size must
   be an accepted size of the slot, and it replaces the target atomically;
7. the app's diagnostics log must show no new Flutter error (a red error box, a layout
   overflow, an uncaught exception); otherwise the shot is deleted and fails. Refused network
   attempts are recorded per locale and slot in `run.json` (`network_refused`).

A failing scene ends that locale on that device (the app state is no longer known); other
locales and devices still run. A device set-up failure is recorded and the next device runs.
Appearance, Dynamic Type size and the system language/region are restored (with a reboot when
the run did not boot the simulator itself), and the status bar is cleared (simctl cannot read
overrides back; the simulator is dedicated, so nobody else's overrides are lost). Each restore
step runs even if an earlier one fails or is interrupted (Ctrl-C, the deadline); the
interruption is re-raised after the last step. Restore first boots the device if a failed
reboot left it shut down; keys that were absent before are deleted again. The original
settings are also saved next to the simulator's lock (`<udid>.display.json`) before anything
changes: a run killed outright leaves that file, and the next run on that simulator restores
from it instead of mistaking the media settings for the original ones.

## Runs, resume and validation

`<out>/runs/<run-id>/run.json` (written atomically after every scene) holds one receipt per
shot: file, sha256, size, frame agreement, matched text, simulator and runtime. The run (schema 3) also records the capture environment (tool and profile
source revisions (`<commit>` or `<commit>+dirty-<hash>`, the hash covering the uncommitted
diff and untracked files, so further edits refuse a resume), Xcode version and build, fixture revision, app settings, appearance, Dynamic
Type size, status bar and date) and each slot's simulator (name, device type, runtime and
runtime build); `--resume` refuses any change to them. The run is
bound to the profile file (sha256), the app build (version, build number and a hash of every bundle file except the code
signature; a Flutter debug `Runner` is only a stub, so Dart-only rebuilds must change it too)
and one simulator UDID per slot. `--resume RUN_ID` captures only shots whose receipt is missing
or whose file no longer has the recorded hash; it refuses a changed profile, a rebuilt app or
another simulator for a slot, keeps failures outside its `--slot`/`--locale` filter and removes
the tool's own leftover temporary captures from a killed run.

`validate` requires: no recorded failures, the same profile and version, every
locale × slot × scene captured with an intact file, PNG, RGB, at most 30 MB, an accepted slot
size, one size per slot, one simulator per slot, no two identical images in a set, and no
stray files. Failure lines in `run.json` carry no machine paths.

## Review and export

`review.html` shows every capture with its metadata and the line "Owner approval: not recorded
by the tool". Export is a separate command for after the owner's review:

- validates the run first, stages into a hidden sibling folder, re-hashes every copy against
  its receipt, writes `sets.json` and swaps the folder in;
- an existing export is refused unless `--replace`, which moves it aside to
  `<version>.replaced-<stamp>` (never deleted);
- `run/export.json` records relative files and hashes only;
- `<export>/candidate-<version>.json`, beside (never inside) the media folder: run id, profile
  hash, app build, environment, simulators, ordered sets, file hashes and the `mediaDigest`,
  with the status "candidate: technically validated, owner approval not recorded". A replaced
  export keeps its record as `<version>.replaced-<stamp>.candidate.json`.

`sets.json` (schema 1): `{"schema":1,"lookupVersion":"2026-12-18","version":"1.0.0","sets":[{"locale":"en-US","displayType":"APP_IPHONE_61","operation":"replace","files":["en-US/APP_IPHONE_61/01-home.png", …]}]}`,
one set per locale and slot, files relative to `sets.json` in the profile's scene order.

### Checking an export with the updater (offline)

```bash
"$UPDATER/.venv/bin/apple-updater" lint --media <export>/media/1.0.0/sets.json --json
"$UPDATER/.venv/bin/apple-updater" store simulate --manifest <app>/store/ios/manifest.json \
  --media <export>/media/1.0.0/sets.json --fixture first-release --state-dir <scratch> --json
```

Use the updater's prepared executable; `uv run` may create or sync an environment. `lint`
reports `facts.mediaDigest` (`gr-media-digest-1`: length-framed sha256 over `sets.json` and every
listed file, see the updater's `MEDIA_CONTRACT.md`); quote that digest when handing an export
over. `store simulate` must report no blockers, `requiredScreenshots.missing: []` and
`rerunMediaChanges: 0`. The updater, not this tool, owns the Apple schema, the required sets and
the upload.

## Walkthrough videos

`record --slot APP_IPHONE_61 --locale de-DE --dwell 3` installs and launches the app like a
capture, waits on the settled first scene, starts `simctl io <UDID> recordVideo --codec=h264`,
shows each scene (text checked) for `--dwell` seconds and stops the recorder with SIGINT so the
file is finalized. Output: `<out>/videos/<id>/<locale>/<slot>/`

- `raw.mov` — simctl's file, unchanged. simctl writes a frame only when the display changes, so
  its own duration ends at the last change (a still screen gives a one-frame file).
- `preview.mp4` — holds the last frame until the measured wall-clock length; H.264 High,
  yuv420p, constant 30 fps, silent stereo AAC, even size, faststart, never upscaled; ffprobe
  checks codecs, size and duration (±0.5 s).
- `web-720.mp4`, `web-480.mp4` — smaller H.264 without audio; a preset wider than the recording
  is skipped.
- `video.json` — locale, slot, scenes, wall-clock length, app build, simulator, and per file
  sha256, bytes and ffprobe facts; no machine paths; owner approval not recorded.

These walkthroughs are local review and web material, not App Store app previews.

## App Store app previews

`record --app-preview --slot S --locale L` plays the profile's `app_preview` script while the
simulator records: a start screen, then only real inputs (`tap_text` with `exact`/`contains`
and `index`, one number or one per locale when a label repeats in only one language,
`tap_key`, `type_text`, `press_key`) and `wait`s; a step may list text that must
then be visible, so a tap that leads nowhere fails. A script of only waits is refused. Output
in `<out>/app-previews/<id>/<locale>/<slot>/`: `raw.mov`, `app-preview.mp4`, first/middle/last
frames, `frame-poster.png` (suggested poster at `poster_seconds`, default 5 s) and
`app-preview.json` (timeline, checks, environment, hashes).

Checked locally (Apple's App Preview specifications, read 2026-12-18): 886×1920 for iPhones
with Dynamic Island, 1200×1600 for 13-inch iPads; 15–30 s; ≤ 500 MB; H.264 High Profile ≤ 4.0
at 10–12 Mbps (encoded at 11 Mbps CBR); constant ≤ 30 fps; stereo AAC 256 kbps at 44.1/48 kHz;
.mov/.m4v/.mp4. The recording is cover-scaled and centre-cropped by at most 2 % (more is
refused: wrong device class), never upscaled; a real interaction shorter than 15 s is refused,
never padded, and so is a raw recording whose frames end earlier than the script's closing
wait explains (lost frames). One video and one audio track. An error the app logged before
recording starts fails the preview (it would be visible throughout). Only H.264 is produced;
ProRes 422 HQ, which Apple also accepts, is neither written nor validated. Previews are optional
for submission; Apple's acceptance stays unverified because nothing is uploaded.

## Live iteration

See [LIVE.md](LIVE.md#ios-simulator-sessions): `target: "ios_simulator"` runs
`flutter run -d <UDID>` and supports `screens`, `shot` (native display capture with the same
frame check), `reload`, `reset`, `read_text` and `stop`. `flutter run` and `flutter build`
rewrite the app's `ios/Flutter/Generated.xcconfig` (target and `DART_DEFINES`); afterwards run
`flutter build ios --config-only --no-codesign --debug` in the app so a later Xcode build uses
`lib/main.dart` without capture defines.

## Recovery

| Symptom | Action |
|---|---|
| `capture` exit 1 with failures | Fix the cause (see the failure line), then `capture --resume <run-id>`. |
| `capture` exit 3 "partial run" | Nothing failed; capture the remaining locales/slots with `capture --resume <run-id>`. |
| "is in use by pid N" | Another run holds the simulator; wait for it. A killed run's lock is released automatically. |
| "the capture environment changed" on resume | Xcode, the runtime, a revision, a setting or the date changed: start a new run. |
| "exceeded its N-minute deadline" | Everything was restored; find the stuck step, or raise `--deadline-minutes`. |
| "a killed run left this simulator changed" (warning) | Nothing to do: the saved original settings are restored at the end of this run. |
| "unreadable saved simulator settings" | Check the simulator's language, region and display by hand, then delete the named file in the lock folder. |
| "the app reported errors" | A Flutter error during the shot; see the summary and the app's diagnostics log. |
| "the app was rebuilt since this run started" | Start a new run; captures of two builds never mix. |
| "is not dedicated to media" | Create a simulator whose name has the profile prefix (`xcrun simctl create "<prefix>…" <device type>`). |
| "does not show expected text" | The app showed another screen or an error; look at the visible text in the message. |
| "native capture … does not show the app frame" | A system alert or another app was in front; dismiss it and resume. |
| "unexpected file" after a killed run | `capture --resume` removes the tool's own leftovers; remove anything else by hand. |
| Export refused: exists | Re-run with `--replace` (the old export is kept aside). |
