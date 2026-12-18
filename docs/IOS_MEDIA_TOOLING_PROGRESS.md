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

## Decisions

1. Capture route: live-protocol navigation (`navigate` + app `settings`) → `read_text`
   assertion → connector frame → host-native `simctl io screenshot --mask=ignored` → frame
   agreement. No connector protocol change needed, so the app's existing connector pin keeps
   working (pushing a new pin is not allowed here).
2. GoRabbits `navigate` re-runs `onPrepare(settings)`; guest fixture needs
   `{"keep_session": "true"}` with every navigate, otherwise it demands a demo token.
3. Statistics scene: the `statistics` route ("Feedback and Statistics" hub) is reachable and
   real in guest mode and is used as scene 3 (assert "Lists statistics"). Its data sub-screens
   (list, week, day statistics, habit statistics/history tabs) are server-only
   (`/lists/{id}/statistics`, `/statistics/week`, `/habits/{id}/statistics`); showing them
   offline would need a signed-in fixture with fabricated server responses, which would not be
   a truthful store screenshot. Left as a documented limit, not faked.

## Next step

See the bottom "Log" section.

## Log

- Created branches/worktree and dedicated simulators.
- b58e325: macOS install/import portability (platform markers, lazy Windows imports).
- iOS simulator inventory/device control, native frame check, app session, live
  `ios_simulator` target, docs; unit tests green except the known macOS-environment failures
  (adb, Windows paths, DETACHED_PROCESS: 10 tests, unchanged from baseline).
- App fixture entry `lib/main_fixture.dart` + `lib/fixture/` (guard, network guard, dataset,
  seeder) in the app worktree.
