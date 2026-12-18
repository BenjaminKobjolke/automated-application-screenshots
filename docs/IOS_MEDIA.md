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
| `capture` | Captures into a new run, or `--resume RUN_ID`; `--slot` / `--locale` filter (unknown values are errors). Exit 0 only when every profile shot is captured. |
| `run` | `capture`, then `validate` and the review gallery. |
| `validate` | Checks a run (see below); exit 1 lists every problem. |
| `review` | Rewrites `review.html` for a run. |
| `export` | Writes `<export>/media/<version>/sets.json` and the files from a validated run. |
| `record` | Records a walkthrough video for one `--slot` and `--locale` (`--dwell` seconds per scene). |

```bash
uv run --project <tool> screenshot-ios-media doctor --profile <profile.json>
uv run --project <tool> screenshot-ios-media run --profile <profile.json> --out <build/media>
uv run --project <tool> screenshot-ios-media export --profile <profile.json> --run <run dir> --export <build/media/export>
```

## How a shot is taken

Per device: boot when shut down (only a simulator the run booted is shut down again), remember
the appearance, set the profile appearance and status bar (`9:41`, 100 % charged, full Wi-Fi and cellular bars). Per
locale: terminate, uninstall, install, launch with the locale arguments, wait for the app to
connect. Per scene:

1. connector `navigate` with the profile's `app_settings`;
2. `read_text` must contain every expected string (from the semantics tree, so off-stage
   routes do not count);
3. the connector renders its own frame;
4. `xcrun simctl io <UDID> screenshot --type=png --mask=ignored` into a hidden sibling file;
5. the native capture must agree with the app frame (status bar and home indicator bands
   excluded): mean difference ≤ 12 and worst grid cell ≤ 40, so a system alert, a banner or
   another app fails the shot;
6. the capture is converted to opaque RGB (refused if any pixel is transparent), its size must
   be an accepted size of the slot, and it replaces the target atomically.

A failing scene ends that locale on that device (the app state is no longer known); other
locales and devices still run. A device set-up failure is recorded and the next device runs.
Appearance and status bar are restored (simctl cannot read overrides back, so the status bar is
cleared; the simulator is dedicated, so nobody else's overrides are lost).

## Runs, resume and validation

`<out>/runs/<run-id>/run.json` (written atomically after every scene) holds one receipt per
shot: file, sha256, size, frame agreement, matched text, simulator and runtime. The run is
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
- `run/export.json` records relative files and hashes only.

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

App Store app-preview rules (accepted sizes, 15–30 s length) are not checked; treat videos as
local review and web material.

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
| "the app was rebuilt since this run started" | Start a new run; captures of two builds never mix. |
| "is not dedicated to media" | Create a simulator whose name has the profile prefix (`xcrun simctl create "<prefix>…" <device type>`). |
| "does not show expected text" | The app showed another screen or an error; look at the visible text in the message. |
| "native capture … does not show the app frame" | A system alert or another app was in front; dismiss it and resume. |
| "unexpected file" after a killed run | `capture --resume` removes the tool's own leftovers; remove anything else by hand. |
| Export refused: exists | Re-run with `--replace` (the old export is kept aside). |
