# iOS media tooling — progress record (resumable)

Assignment: `apple-appstore-app-updater/docs/MAC_IOS_TOOLING_HANDOFF.md` (GoRabbits iOS media,
localization and supporting tools on macOS). Separate from the updater session's progress.
No credentials or personal data in this file.

## Baseline (2026-12-18)

| Repo | Branch at start | HEAD | State |
|---|---|---|---|
| automated-application-screenshots | main | 0904f72 | clean |
| automated-application-screenshots-flutter-connector | main | 5bdc4c6 | clean; app pins d7aa3026 (docs-only diff) |
| turbo-habits-app (`/Users/Shared/XCode/turbo-habits-app`) | feat/ios-release-tooling (updater session) | 387b2364 | clean; `contract` submodule at 148e9b06 |
| GPT-json-translator | main | 4897971 | clean |
| claude-coding-rules | main | a9ff9c8 | clean |
| apple-appstore-app-updater | feat/ios-release-tooling (updater session) | e03a9b3 | read-only reference |

Mac: macOS 15.7.9 (24G830), x86_64, Xcode 26.2 (17C52) at `/Applications/Xcode-26.2.0.app`,
runtimes iOS 16.4 and iOS 26.3 (23D8133). Flutter 3.47.9 via `~/fvm/versions/3.47.9` (no `fvm` /
`flutter` on PATH). uv 0.11.23, ffmpeg/ffprobe in `/usr/local/bin`, CocoaPods `/usr/local/bin/pod`,
node 20.17 (nvm).

## Ownership and coordination

- Updater session (`appstore tool: iOS deployment and App Store Connect setup`) owns the app
  checkout's branch `feat/ios-release-tooling`, release scripts, Release contamination gate
  (`tools/ios/release_inputs.rb`, allowlist of DART_DEFINES, FLUTTER_TARGET must be
  `lib/main.dart` for non-Debug) and the media consumer (`media_sets.schema.json`, `store/media.py`).
- This session: app worktree `/Users/Shared/XCode/turbo-habits-app-media` on
  `feat/ios-media-tooling` (from 387b2364); screenshot tool branch `feat/ios-media-tooling`.
- Dedicated simulators created by this session (iOS 26.3) — the only ones it boots:
  - `GoRabbits Media iPhone 17 Pro Max` 0012F75E-D463-4FF7-A5C8-138328841C1F
  - `GoRabbits Media iPhone 17 Pro` DA1AFD58-EA71-4CD6-B246-9C8B1BACB9E0
  - `GoRabbits Media iPad Pro 13-inch (M5)` F67FBDC1-6E40-4082-B567-9149F70D0BD0
  Not touched: iPhone 17 Pro, iPad Pro 11-inch (M5), SUMMERA Release QA, iPhone 14 Pro.

## Evidence so far

- `uv sync --locked` on macOS fails: `pywin32==311` has no macOS wheel (confirms handoff §6).
- Native capture proof (Pro Max, home screen, no app): `xcrun simctl io <UDID> screenshot` →
  1320×2868 PNG, mode RGBA with alpha extrema (255,255) i.e. fully opaque; `--mask=black` → RGB.
  Boot to `bootstatus -b` finished in ~74 s on this machine.
- Connector: no capture-hold in scripted demo mode; live mode is strict request/response, so a
  host `simctl` capture after `navigated` is held by the idle app. Connector default
  `pixel_ratio` is 1.0 (logical size).

- Vertical slice (iPhone 17 Pro media simulator, fixture app, standalone `simctl launch`, no
  Flutter daemon): connection after ~16 s (~46 s on the first launch after install); en-US and
  de-DE `home` and `habit_edit` captured 1206×2622 RGB with the expected text ("Morning walk" /
  "Morgenspaziergang") and frame agreement 0.4–2.2 (limit 12). Only loopback sockets were seen
  from the app process (Flutter VM service LISTEN + ESTABLISHED to 127.0.0.1:8767).
- A first `habit_edit` capture was a red Flutter error screen (`LateInitializationError` in
  `HabitFieldRulesService`, not initialized by the fixture entry). Frame agreement passed (both
  frames showed the same error); only the text assertion caught it. Fixed in the fixture entry
  (offline bundled rules). Consequence: every store scene must declare expected text.
- `--mask=ignored` gives the full rectangular display (no device-corner mask) as RGBA with alpha
  255 everywhere; captures are converted to RGB and refused when any pixel is not opaque.

- Full matrix (run 20261218T154311Z-c652, app 1.0.0 (726)): 12/12 shots, validation passed;
  frame mean difference 0.19–1.98, worst cell 3–9 (limits 12 / 40). Inspected by eye: correct
  screens and copy in both languages. Owner review notes: iPad status-bar date stays English
  ("Fri 18. Dec", simctl cannot override the date); iPadOS 26 draws a window-resize grip in the
  bottom-right corner; the German tab "Eintragen" is cut at the edge of the scrolling tab bar
  (real app layout).
- Updater consumer (its `.venv/bin/apple-updater`, offline): `lint --media` ok (4 sets × 3);
  `store simulate --fixture first-release` planned, no blockers, required screenshots complete,
  `rerunMediaChanges` 0, unchanged rerun 0. Negative cases refused with exit 2: missing file,
  `de-AT`, unknown display type, duplicate image. A one-pixel change and an order-only swap each
  changed only that set's plan. Framed `gr-media-digest-1`
  `0d0b0e4057781f1d8989087ea475f2fc609f49b6a42da7f7d45c2ee3883ea357`, computed independently by
  both sessions. Candidate only: no owner approval recorded.
- Walkthrough video (de-DE, iPhone, dwell 3 s): raw simctl file 7.67 s (ends at the last screen
  change) for 10.58 s of wall clock; preview 10.6 s, 1206×2622, H.264 30 fps + AAC; web-720 and
  web-480 written; frames show the three German scenes.
- Live iteration on the dedicated iPhone: `--live-start` (168 s) → screens → shot home → reload →
  shot habit_edit → read_text → reset → shot add_habit → shot current → `full` refused → stop.
  The first attempt found that detached sessions dropped `live.simulator` (fixed, ab742a8).
  `flutter run` leaves `Generated.xcconfig` on the fixture; restored with `--config-only`.
- Icon round trip in the worktree with the real `flutter_launcher_icons`: `regenerate` changed
  nothing (deterministic); fixture art import changed only the iOS source and 25 catalog files;
  importing the exported original back (`--allow-smooth`) left the repository byte-identical.
- Release build of the app worktree (`flutter build ios --release --no-codesign`): the App
  binary has no fixture symbols or fictional data (`MediaFixture`, `main_fixture`,
  `FixtureSeeder`, `FixtureNetworkGuard`, `ensureFixtureDebugBuild`, `Morgenspaziergang`: 0
  hits; the single "Morning walk" is the existing widget gallery's sample sentence).
- Translator `--plan` on the app strings (no key, nothing written): found German
  `feed.this_period` filed under the wrong key; fixed (bd05549b), en/de now 1631/1631 keys.

## Decisions

1. Capture route: live-protocol navigation (`navigate` + app `settings`) → `read_text`
   assertion → connector frame → host-native `simctl io screenshot --mask=ignored` → frame
   agreement. No connector protocol change needed, so the app's existing connector pin keeps
   working (pushing a new pin is not allowed here).
2. GoRabbits `navigate` re-runs `onPrepare(settings)`; guest fixture needs
   `{"keep_session": "true"}` with every navigate, otherwise it demands a demo token.
3. Statistics is not a store scene (pending). Guests cannot open it (menu hidden for guests),
   its data is server-only, and the completion-sheet opener forces a guest-impossible state.
   Scene 3 is Add Habit (reachable for guests via "+"). A truthful Statistics scene needs a
   fictional signed-in fixture with offline repositories consistent with the seeded history.
4. Batches only use simulators named with the profile's `dedicated_simulator_prefix`, because
   each locale uninstalls the app and its data. A run is bound to one profile, app build and
   simulator per slot.
5. Video previews are normalized to wall-clock length because simctl records variable frame
   rate with no frame after the last change.
6. The iOS icon gets its own adapter instead of the verbatim transfer template (which calls
   `cmd`); generic `test_icon_transfer.py` now excludes the iOS source explicitly.
7. Translator exact mode is opt-in (`--exact-locales` / `exact_locales = true`); default base
   mode keeps file names, and now translates only the first of targets sharing a base language
   (previously they raced on one file).

## Branches and commits (nothing pushed)

| Repository | Branch | Commits |
|---|---|---|
| automated-application-screenshots | feat/ios-media-tooling | b58e325 … (this commit), 14 |
| turbo-habits-app (worktree `turbo-habits-app-media`) | feat/ios-media-tooling | f27ed0ed … 03e75bf9, 11 |
| GPT-json-translator | feat/exact-locales | 891a340, 3ae0b2a |

The updater repository, the app's main checkout, the connector and claude-coding-rules were not
modified.

## Status

| Item | State |
|---|---|
| doctor, plan, one-screen and batch capture, resume, validate, review, export | simulator-verified |
| Updater consumer (lint, simulate, negative cases, digest) | consumer-verified (offline) |
| Live iteration (start → screens → shot → reload → shot → reset → stop) | simulator-verified |
| Walkthrough video (raw, preview, web) | simulator-verified |
| Exact-locale translation, `--plan`, collisions, overrides | unit-tested (fake translator) |
| iOS icon round trip | implemented, verified in worktree with the real generator |
| InfoPlist.strings parity | unit-tested |
| Fixture guards and offline network | unit-tested; loopback-only sockets observed on the simulator |
| Statistics scene | blocked by design (needs a signed-in offline fixture) |
| Physical device | not attempted (no designated test device) |
| Owner approval of media | not recorded (owner's decision) |
| `tools/analyze_changed_and_new_files.bat` | pending: Windows-only; ruff/mypy used on macOS |

No real service was contacted: no upload, App Store Connect, translation API or backend call.

## Next step

Done, apart from the blocked and pending items in the status table. For a new run, start with
`docs/IOS_MEDIA.md` (tool) and `docs/IOS_STORE_MEDIA.md` (app worktree).

## Log

- Created branches/worktree and dedicated simulators.
- b58e325: macOS install/import portability (platform markers, lazy Windows imports).
- iOS simulator inventory/device control, native frame check, app session, live
  `ios_simulator` target, docs; unit tests green except the known macOS-environment failures
  (adb, Windows paths, DETACHED_PROCESS: 10 tests, unchanged from baseline).
- App fixture entry `lib/main_fixture.dart` + `lib/fixture/` (guard, network guard, dataset,
  seeder) in the app worktree.
- Batch tool (2a47916); first adversarial review: 5 important, 9 minor findings; I1 (release
  gate) was partly wrong (the gate exists on the updater's branch), the rest fixed in 9dcbef7,
  2458339 and app 7796ab15.
- Translator exact locales (891a340); app profile, InfoPlist test, icon adapter, umlaut and
  key fixes; full matrix, export and consumer checks; video; live iteration; runbooks.
- Second adversarial review: 3 important, 12 minor. Fixed: whole-bundle build identity
  (Dart-only rebuilds were not detected), icon tool now restores other platforms and survives
  Ctrl-C, appearance restored on status-bar failure, recording start wait on the raw fd,
  ffmpeg errors as VideoError, path shortening for bundle/profile, stricter simulator prefix,
  translator messages printed again, atomic XML, `--plan` refused with overrides/HTML
  (tool b17db3c, app 02cdf76a, translator 3ae0b2a). Accepted as is: readiness of a
  concurrently shut-down device may wait the full timeout (M6); a scoped `capture` exits 1
  while shots elsewhere are missing (M8, intended: the run is not complete); base mode now
  translates only the first of targets sharing a base language and matches case-insensitively
  (M9, documented; before, both raced on one file).
- Third review (of the second-round fixes): path shortening replaced `/tmp/x` inside
  `/private/tmp/x` (fixed: longest form first, `--app-bundle` resolved); recorder stderr decoded
  leniently; icon rollback now keeps files that appeared during the run (reported, not
  deleted), restores file modes and continues past a failing step (tool 70c2493, app
  03e75bf9). Accepted: a hard kill during an icon rollback loses the in-memory snapshot of
  other platforms (all git-tracked); path labels have no path-boundary check (cosmetic).
- Final checks: fresh batch run 20261218T161138Z-fb63 12/12, validation passed, with the
  whole-bundle identity `1.0.0 (726) b646e1a3932c6dc4`; resuming the earlier run with the old
  identity was refused ("app was rebuilt"). Unit suites: tool 1061 passed / 10 failed /
  1 skipped. The 10: 5 Android tests needing `adb`/`emulator` (pass with stub programs on PATH)
  and 5 Windows-only tests (`DETACHED_PROCESS`, drive-letter paths); `main` itself cannot
  install on macOS (pywin32). Translator 58 passed; app fixture + InfoPlist tests 23 passed;
  icon tool 16 passed.

## M2 delta (2026-12-18, revision M2 of the handoff)

Chronology above is unchanged; this section records the M2 follow-up.

- Correction: the early log entry "10 tests, unchanged from baseline" described 10 failing
  tests, not a pass. They now run deterministically: Android tests get stub `adb`/`emulator`
  programs (exit 97 if ever executed), and Windows-only tests are marked `windows` and
  reported as skipped "unverified here" on macOS, never skipped just to turn green.
  Tool suite on macOS: 1124 passed, 6 skipped (5 Windows-only, 1 pre-existing batch-file test).
- Provenance (M2.1): producer candidate record (`candidate-<version>.json`, unapproved),
  framed mediaDigest matching the updater's own test vector, `verify --run --export`; fresh
  candidate `20261218T181731Z-cea4`, digest `75dda681…67fb9`; consumer lint/simulate/true
  rerun and one-pixel/replacement/omission/order/allowRemoval cases plus producer verify on
  the same tampered copies; gallery inspected at full resolution. Deferred: Pro Max slot
  (simulator created, not in the manifest's required slots) and the iOS 16.4 runtime.
- Branches (M2.2): merge-tree clean with the updater's app head, no shared files; combined
  tree tests identical to either side alone; Release inventory beyond strings (packaged
  assets, plugin registration, otool linkage, privacy manifests, unsigned result); network
  observation across startup, background, foreground and relaunch.
- Simulators (M2.3): exact UDID/model/runtime/bundle id with a flock lock per simulator;
  system language and region per store locale; environment bound into receipts, resume
  refused on change; frame check rejects error screens and overlays.
- App Previews (M2.4): separate preset, encoder and validator; scripted genuine interaction;
  four candidates (phone/tablet × en/de) with first/middle/last/poster frames; Apple
  acceptance unverified.
- Recovery (M2.5): exit 3 for partial runs; offline commands never touch simctl; an overall
  deadline per simulator command (an 80-minute hang was observed once and not reproduced);
  icon generation scoped to a workspace with a journaled swap that survives process death;
  translator base-mode conflicts refused when requested, offline draft checks.
- Review (M2.6), Opus 5.5 medium: 4 important + 9 minor. Fixed: restore after partial writes,
  failed reboots, interrupts and kills (state file per simulator); fixture build lock and
  guarded Xcode-config recovery; icon command lock and mid-run edit protection; App Preview
  startup errors, lost frames, crop bound, stream count; verify crash; export ordering;
  dirty-tree hash and frozen run date; ICU/printf placeholder accuracy. Challenged: base mode
  `pt_BR` writing `pt_BR.json` is the unchanged legacy naming (separate file, nothing lost).
- Recheck 1 (fresh reviewer): 3 important, 7 minor. Fixed:
  - untracked files were missed from a subfolder, and Latin-1 diffs crashed;
  - a unit after a placeholder hid it;
  - a source edit after the catalog swap;
  - stale-lock takeover;
  - `check-config` when recovery refuses;
  - the deadline during restore;
  - the recording date;
  - extra tracks and the closing-wait tail.

  Challenged: restore boots a simulator the run did not boot. It was running when the run
  began, so that restores its original state.
- Recheck 2 (fresh reviewer, round-2 diffs only): 2 important, 3 minor, all fixed:
  - the stale-lock takeover now verifies what it renamed;
  - words after a percent sign in any spacing (`5 %ige`, `%age`);
  - the saved state is cleared before a held-back alarm fires, and the old mask is restored;
  - a failed `git status` is not read as clean;
  - recovery when no config exists.

  These round-3 fixes have unit tests but were not reviewed again.
- Final suites:
  - tool: 1130 passed, 6 skipped;
  - app tools (icon and launcher): 31 passed;
  - translator: 77 passed.
- Final heads:
  - tool: this commit, after a4c5bd1;
  - app: 770ce34d;
  - translator: e867fb8;
  - updater (read-only): 7569d45.

  `merge-tree` of the app head with the updater's app head d2b2caf7 is clean.
- The updater session asked about pubspec assets and the onboarding files. My branch
  touches none of them, and I answered it.
- Limitations: the analyzer batch is Windows-only (ruff/mypy used); network evidence is
  observation on a shared host network, one redacted name lookup per launch unattributed;
  ProRes previews not produced; no physical device; owner approval not recorded.
- Evidence: app worktree `build/ios_store_media/candidates/20261218T181731Z-cea4/evidence/`,
  `build/ios_store_media/evidence/m2/` (release inventory, network), `build/ios_store_media/
  app-previews/`; integration note `docs/IOS_MEDIA_INTEGRATION_NOTE.md`.

## Final targeted pass (2026-12-18, after the M2 report)

The chronology above is unchanged.

### Corrections

- Line "a scoped `capture` exits 1 while shots elsewhere are missing (M8)" is history. Since
  M2.5 a partial run exits 3, and exit 1 means a capture failed. The app runbook said 1 and
  now says 3.
- The integration note wrongly placed "Suggestions could not be loaded" on Add Habit. The
  message is the onboarding "Choose a habit area" screen. No scene opens that screen, and none
  of the 12 screenshots or of the App Preview and walkthrough frames (sampled every 2 s)
  shows it. So no fixture change and no regeneration were needed.

### Network

- The redacted name lookup is the Google Mobile Ads SDK's reachability probe for
  `www.google.com`. It is statically linked in `Runner.debug.dylib`, runs once per launch,
  and is followed by CoreTelephony queries.
- No connection follows. Host `lsof` of the app process shows only loopback sockets: the VM
  service and the connector at 127.0.0.1:8767.
- OneSignal is never initialised by the fixture entry, and the private log has no OneSignal
  entry.
- A native outbound block would need machine-wide changes, so it was not made. Removing the
  lookup needs a fixture without the ads plugin, which is the app owner's decision.
- Evidence: `build/ios_store_media/evidence/m2/network-attribution/`.

### Documented commands

All documented commands were run from `env -i` with only the prepared PATH:
- setup, check-config, doctor, plan, validate, review, verify, check-preview;
- build, scoped capture (exit 3), resume (exit 0), export, verify;
- walkthrough record, App Preview record;
- icon inspect, export and import dry run;
- updater lint and simulate.

The icon tool now runs with the tool venv's interpreter, which has Pillow. `inspect`
exits 1 while it reports a problem.

### Combined app

- The combined commit is e44869bf (tree d5b9722c). It is unreferenced, with parents media
  74485f0c and release 73d1678c, in a detached temporary worktree under the media worktree's
  ignored `build/`. No branch was created or merged.
- Build, check-config, the full run (`combined/runs/20261218T200503Z-73db`), export and
  verify all pass.
- The 12 stills are byte-identical to candidate cea4: mediaDigest `75dda681…67fb9`, unchanged.
- The four App Previews were re-recorded from it (`combined/app-previews/`). All pass, and the
  dialog now reads "1 week" / "1 Woche".
- German Material labels changed with the updater's localisation fix ("Schließen" for a
  dialog's ×). The preview script gained per-locale tap indexes (tool 5d19e6a, profile
  74485f0c).
- The updater's later head 389acccf merges cleanly with mine and changes no scene. It
  confirmed the combined trees on its side.

### Coverage

- Pro Max on iOS 26.3: 6 shots, validated.
- iPhone 14 Pro on iOS 16.4: 6 shots, validated. Its status-bar overrides are accepted but
  not drawn, which is now documented.
- iPhone SE: a small-screen probe; the layout holds.
- Rotation was not exercised, because simctl cannot rotate.
- None of these are in a candidate. Evidence: `build/ios_store_media/coverage/SUMMARY.md`.

### Draft checks

The offline en→de draft check on the app's real strings passes, and a broken copy is
rejected. Evidence: `build/ios_store_media/evidence/m2/translation/`.

### Review

The final fixes went to a fresh Opus 5.5 medium review: 2 important and 9 minor findings.

Fixed:
- **Launcher lock.** It is now a kernel flock. Recovery runs only under it, build helpers
  don't inherit it, and a second build waits 10 s (app 1756a04b, b2faf34b). This fixes two
  takeover races and pid reuse.
- **Resume binding.** An unverified revision never matches itself on resume. The dirty hash
  ignores the branch line (tool 4848760).
- **Killed runs.** A boot by a killed run is remembered, so the next run shuts the simulator
  down (4848760, cb86c8d).
- **Icon recovery.** A catalog edit made after a kill that came before any swap is kept (app
  0f4ac574).
- **Translator.** `%%` is a percent sign, and only `'{'`, `'}'` and `''` are ICU quoting.
  French `l'{name}` is plain text (translator d49935b, 0c1f30f).
- **Documentation.** The lock folder must be shared.

Challenged: resume on a later day stays refused. The app's content is relative to today, so
a run must not mix days.

Then a fresh recheck, also Opus 5.5 medium, of those fixes found:
- 1 medium: lock inheritance by build helpers. Fixed, with a test using a lingering helper.
- 1 medium: French elision. Fixed.
- 3 low issues. Fixed.

### Suites

| Suite | Result |
|---|---|
| tool unit | 1136 passed, 6 not run (Windows-only and a batch file) |
| tool integration | 85 passed, 10 skipped, 8 failed |
| app tools (launcher, icon, icon recovery) | 36 passed |
| translator | 80 passed |

The integration failures are not caused by this branch:
- `test_fancyzones_pause` uses Windows `DETACHED_PROCESS`. It is now marked Windows-only, and
  the marker hook covers the integration folder.
- The other 7 are Android owned-emulator lifecycle tests. They end with
  `shutdown_unconfirmed` (3 fail deterministically, others vary with load) on this Mac,
  which has no Android SDK.
- This branch changes none of their code.
- The merge base cannot be imported on macOS (it needs `pyautogui`), so these tests never ran
  here before.
- They are recorded, not skipped.

The full `pytest` from the repository root stops at collection, because two test files share
the basename `test_android_document_picker.py`. That is pre-existing; run `tests/unit` and
`tests/integration` separately.

### Final heads (nothing pushed or merged)

| Repository | Head |
|---|---|
| tool | this commit, after 3eae34c |
| app media | b2faf34b |
| translator | 0c1f30f |
| updater app (read-only) | 389acccf |

### Simulators

All the "GoRabbits Media" simulators are shut down. Two were created for coverage: "iPhone 14
Pro (iOS 16.4)" and "iPhone SE (3rd generation)".

### Closing check (updater head d9e8a133)

- **Combined commit:** `007edd2e` (tree 90c7f0250c70), unreferenced, with parents media b2faf34b
  and release d9e8a133, the updater's latest head. It includes every fix from 73d1678c
  through 389acccf. It is checked out detached at `build/combined-wt`. Nothing was merged.
- **Run:** `build/ios_store_media/final/runs/20261218T205558Z-d9d1`, exported to
  `final/candidates/20261218T205558Z-d9d1`.
  - The bound app source is `007edd2e`, clean.
  - The tool is 2e73469, marked dirty only by the untracked handoff file, which must stay
    uncommitted.
  - App build `1.0.0 (726) 404d6b6ab50d8cf5`.
  - 12/12 shots; validate, export and verify pass.
  - mediaDigest `75dda681…67fb9`, byte-identical to cea4 and to e44869bf.
- **App Previews:** `final/app-previews/`:
  - `20261218T210324Z-6821` (iPhone en)
  - `20261218T210550Z-8dec` (iPhone de)
  - `20261218T210818Z-7f8a` (iPad en)
  - `20261218T211102Z-dea2` (iPad de)

  All pass the local checks. Contact sheet: `final/frames/all.png`, one frame every 2 s.
- **"Suggestions could not be loaded" / "Vorschläge konnten nicht geladen werden":** absent.
  - It is not in any matched text of the 12 shots (`run.json`).
  - It is not in any sampled preview frame.
  - No scene opens the onboarding chooser that shows it.
- **openHome (A6) from the updater:** documented, not changed. `openHome` uses
  `popUntil(isFirst)`, so a demo that starts at `/welcome` would land on Welcome.
  - The media fixture seeds a guest with onboarding completed, so its start route is Home
    and `popUntil(isFirst)` lands on Home.
  - Every capture also checks Home's text.
  - Live demos that start at `/welcome` should use `openFreshHome`. That is shared demo code
    and is left to the app owner.
- **Android and Windows integration failures:** to be verified later on Windows, where the
  Android SDK and Windows APIs exist. Run
  `uv run pytest tests/integration tests/unit` there, folder by folder, because of the
  duplicate basename. Expect 7 Android owned-emulator failures (`shutdown_unconfirmed`) on
  this SDK-less Mac. `test_fancyzones_pause` is now Windows-only. No separate Android work
  was started.
