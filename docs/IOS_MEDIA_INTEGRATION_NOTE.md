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
| automated-application-screenshots | feat/ios-media-tooling | see `git log -1` (after 3eae34c, docs) |
| turbo-habits-app (worktree `turbo-habits-app-media`) | feat/ios-media-tooling | b2faf34b |
| GPT-json-translator | feat/exact-locales | 0c1f30f |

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
  - one name lookup per launch, now attributed: the Google Mobile Ads SDK's reachability
    probe for `www.google.com` (`evidence/m2/network-attribution/SUMMARY.md`). No connection
    follows, and the app process holds only loopback sockets. OneSignal is never initialised
    by the fixture. Removing the lookup needs a fixture without the ads plugin, which is the
    owner's decision.
- **Xcode config:** the build holds a kernel flock (`build/ios_store_media/launcher.lock`).
  Build helpers don't inherit it. A killed build's config is recovered only under that lock
  and only while the config still targets the fixture.

## Owner review items found (app code unchanged)

These were reported to the updater session; status after its fixes:

- German semantics labels ("Dismiss", "Tab 1 of 2"): fixed on release 73d1678c, and again
  for runtime switches in c72bfb8a. The German previews from the combined build tap
  "Schließen".
- "1 Wochen" / "1 weeks": fixed (d50f3829). The combined previews read "1 Woche" / "1 week".
- Future day can be checked off: fixed (73d1678c, 0260ea03). Seen only in a probe, never in
  an export.
- "Suggestions could not be loaded": correction, it is not on Add Habit. It is the onboarding
  "Choose a habit area" screen, which no scene opens. No screenshot, preview or walkthrough
  frame shows it.
- The "Eintragen" tab is an intended scrollable tab bar (app 82fc1d9a). How to frame it is
  still the owner's call.

## Final pass: combined app (2026-12-18)

- The combined commit is `e44869bf` (tree d5b9722c). It is unreferenced, with parents media
  74485f0c and release 73d1678c, checked out detached at `build/combined-wt` in the media
  worktree. No branch was created or merged.
- Full run `build/ios_store_media/combined/runs/20261218T200503Z-73db`, exported to
  `combined/candidates/20261218T200503Z-73db`:
  - the 12 stills are byte-identical to candidate cea4;
  - mediaDigest `75dda681b663c50b134e5197c85b0d14d98bab27d75e0428c1a69292e1067fb9`, unchanged;
  - verify passes.
  The candidate and digest above therefore stay valid for the combined app.
- The App Previews were re-recorded from the combined build, all four passing the local
  checks:
  - iPhone en `combined/app-previews/20261218T201315Z-e2fe`
  - iPhone de `20261218T201604Z-4eaf`
  - iPad en `20261218T201836Z-89c9`
  - iPad de `20261218T202115Z-7309`
  These supersede the four earlier ones, whose dialog showed "1 weeks" / "1 Wochen".
- Release 389acccf, the later head, merges cleanly with media 0f4ac574 (tree 8b95d7f2) and
  changes none of the captured screens. The updater session confirmed the trees on its side
  and runs its own combined verification.
- Coverage outside the candidate is in `build/ios_store_media/coverage/SUMMARY.md`:
  - Pro Max on iOS 26.3: 6 shots, validated;
  - iOS 16.4: the app runs, but simctl status-bar overrides are not drawn there;
  - iPhone SE: the layout holds.

## Closing check against updater head d9e8a133 (latest)

- **Combined commit:** `007edd2e` (media b2faf34b + release d9e8a133), unreferenced and
  detached. Nothing was merged.
- **Run:** `build/ios_store_media/final/runs/20261218T205558Z-d9d1`, with the candidate at
  `final/candidates/20261218T205558Z-d9d1`.
  - mediaDigest `75dda681b663c50b134e5197c85b0d14d98bab27d75e0428c1a69292e1067fb9`,
    unchanged and byte-identical to cea4.
  - Verify passes.
  - The bound app source is 007edd2e, clean.
- **Final App Previews:** these supersede both earlier sets, and all pass the local checks:
  - iPhone en `final/app-previews/20261218T210324Z-6821`
  - iPhone de `20261218T210550Z-8dec`
  - iPad en `20261218T210818Z-7f8a`
  - iPad de `20261218T211102Z-dea2`
- **"Suggestions could not be loaded":** absent from all 12 shots and from every sampled
  preview frame.
- **openHome (A6):** documented, not changed. The fixture starts on Home as a guest with
  onboarding completed, so `popUntil(isFirst)` is correct there. Demos that start at
  `/welcome` should use `openFreshHome`; that is the app owner's decision.

## Preserved media

All evidence was copied out of the app worktree's `build/` before that worktree was removed.
It is in `turbo-habits-app-store-media/`, next to the app checkout and outside every repository.
Read each `build/ios_store_media/...` path above as `ios_store_media/...` in that folder.

- `SHA256SUMS` covers every file.
- `combined-007edd2e.bundle` holds the combined source revision (prerequisite: app commit
  387b2364). The app repository also keeps it as `refs/media-evidence/combined-007edd2e`.
