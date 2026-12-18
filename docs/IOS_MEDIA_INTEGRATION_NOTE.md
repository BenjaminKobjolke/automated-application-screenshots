# Integration note for the App Store updater owner (M2)

Local only: nothing was pushed, uploaded or sent to Apple. No owner approval is recorded;
the candidate below is technically validated and waits for the owner's review.

## Screenshot candidate

- Location (app worktree, ignored build folder):
  `build/ios_store_media/candidates/20261218T181731Z-cea4/`. It holds `media/1.0.0/sets.json`,
  4 sets × 3 PNGs, and `candidate-1.0.0.json`, the producer record. The record lists the
  status "technically validated, owner approval not recorded", the run id, profile sha256,
  app build, environment, devices, per-file sha256 and the mediaDigest.
- mediaDigest (gr-media-digest-1, framed):
  `75dda681b663c50b134e5197c85b0d14d98bab27d75e0428c1a69292e1067fb9`.
- Run `20261218T181731Z-cea4`:
  - app `1.0.0 (726) 8fbc9be6d0f94caa`;
  - tool `56992ac`, app source `2bf16eb0`;
  - Xcode 26.2 (17C52), iOS 26.3.1 (23D8133);
  - dedicated "GoRabbits Media" iPhone 17 Pro (APP_IPHONE_61, 1206×2622) and iPad Pro 13-inch M5 (APP_IPAD_PRO_3GEN_129, 2064×2752);
  - en-US and de-DE, system locale per store locale;
  - status bar 9:41 on 2026-12-18 (iPad shows "Fri Dec 18" and "Freitag 18. Dez.");
  - `network_refused` empty in every locale and slot.
- Producer `verify --run … --export …` reports "export matches the run" with the same digest.
- Gallery inspected at full resolution: no error screens, overlays or clipping beyond the
  known owner-review items listed below.

## Consumer checks

The checks used the prepared `apple-updater` at updater `7569d45`, with the app's
`store/ios/manifest.json` read-only (sha256 unchanged before and after) and fresh state.

- `lint`, `simulate` and a true rerun all exit 0 with state planned and no blockers. Missing
  screenshots `[]`, `rerunMediaChanges` 0, and the lint digest equals the producer digest.
- Cases run on disposable copies; output is in `evidence/consumer_cases.txt`:

  | Case | Result |
  |---|---|
  | One-pixel change against an empty fixture | planned (add) |
  | One-pixel change against applied state | exit 4, blocked: "replace would remove 1 remote screenshot" |
  | One-pixel change with the reviewed digest | exit 2: "mediaDigest does not match the producer's handoff" |
  | Omitted image | exit 4, blocked |
  | Order only | planned, one reorder row |
  | `allowRemoval` | planned, one destructive remove row, not executable, simulated |

- The producer's verify on the same tampered copies (`evidence/producer_verify.txt`):
  - one pixel: "bytes differ from the reviewed capture";
  - reorder: "sets.json differs from what the profile exports";
  - omission: "not listed in sets.json".

## App Previews (separate path, optional, Apple acceptance unverified)

- Four candidates are under `build/ios_store_media/app-previews/`:
  - iPhone en-US `20261218T180624Z-a5a8`
  - iPhone de-DE `20261218T180816Z-7f1a`
  - iPad en-US `20261218T181016Z-34ea`
  - iPad de-DE `20261218T181211Z-2477`
- Every check passes for all four (886×1920 or 1200×1600; about 19 s; H.264 High at or below
  4.0; 30 fps constant; about 10.9 Mbps; stereo AAC).
- The flow is genuine: it checks off a habit, uses the Change-status sheet and returns.
  Frames for first, middle, last and poster are written beside each candidate.
- These candidates are not in `sets.json`, and nothing in the updater consumes them.

## Branch heads (nothing merged or pushed)

| Repository | Branch | Head |
|---|---|---|
| automated-application-screenshots | feat/ios-media-tooling | see `git log -1` (after a4c5bd1, docs) |
| turbo-habits-app (worktree `turbo-habits-app-media`) | feat/ios-media-tooling | 770ce34d |
| GPT-json-translator | feat/exact-locales | e867fb8 |

The candidate was captured with tool 56992ac and app source 2bf16eb0. Later commits change
restore, locking, verification and App Preview checks only, not how screenshots are made.

- With the updater's final app head `d2b2caf7`: merge base `387b2364`; merge-tree is clean
  and no file is changed on both sides.
- Earlier combined-tree check: Flutter tests 4560 pass. The analyzer errors (3) and the
  tool-test failures are identical with and without the combination.

## M2.2 results

- **Release inventory** (unsigned Release, media head; `evidence/m2/release-inventory-unsigned.txt`):
  - No fixture symbols, `AUTOMATION_HOST` or fixture target. `Generated.xcconfig` is restored
    byte for byte.
  - These come from the main app, not this branch:
    - `automated_screenshot_connector` and `lib/demos` are compiled in;
    - `flutter_screen_recording` and `flutter_foreground_task` are natively linked;
    - `integration_test/fixtures/images` (4.0 MB) and `.env` are in `flutter_assets`.
- **Network** (`evidence/m2/network/SUMMARY.md`), across startup, background, foreground and relaunch:
  - no `network-refused` and no URL-session task, `nw_connection` or TLS;
  - guest API calls are rejected in the app before any transport;
  - one redacted name lookup per launch, not attributed.
- **Xcode config:** the build holds a lock. A killed build is recovered only while the config
  still targets the fixture.

## Owner review items found (app code unchanged)

- In German, the semantics labels "Dismiss" and "Tab 1 of 2" stay English (VoiceOver only).
- "Ziel 1 Wochen in Folge" is the wrong plural.
- A future day can be checked off.
- "Add Habit" shows "Suggestions could not be loaded" offline.
- The "Eintragen" tab clipping is a scroll affordance and needs review.
