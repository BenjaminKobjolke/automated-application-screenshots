# Media File Explorer capture findings

## Finding

The 2026-12-17 and 2026-12-18 named `browser` captures opened a retained demo folder instead of the planned Storage-locations page. The old target selected Browser 1 but did not navigate it back to Storage. When Browser 1 was already selected, `selectTab` returned immediately, leaving its current folder visible. This explains the wrong-location capture; it does not explain why the demo folder displayed no files on 2026-12-17.

The 2026-12-17 image shows `live_long_grid` with “No folders or files found” while `MANAGE_EXTERNAL_STORAGE` was already allowed. That is evidence of an empty listing inside the demo folder, not an empty Storage root or a denied all-files permission. The saved run lacks contemporaneous fixture-directory and filter evidence, so missing files, filtering, or another listing condition remain possibilities rather than findings.

## Evidence and source status

- The #20433 attempt summary at `tickets/20433/work/run-20261217-2335-codex/capture-summary.md` records successful live startup and named shots, allowed storage access, and the empty `live_long_grid` listing.
- The 2026-12-18 attempt summary at `tickets/20433/work/run-20261218-1014-codex/capture-summary.md` records successful startup, screen listing, sleep verification, and cleanup. The normal image shows three demo text files; the recovered image shows the same content. Both retained PNGs have SHA-256 `D7A922A9337A810A554CD4AC49A82A9298ED7FD562DCA95C76BFA7B43A31B754`.
- App commit `5f37967bb5c236acc91eba6f0e0998f0327177a6` is present in the Media File Explorer checkout and is an ancestor of its current `HEAD`. Its `buildLiveStorageRootScreen` target pops pushed routes, selects Browser 1, resets panes, and awaits storage-root reload. The existing app test covers ordered, awaited reload on each named open and popping a pushed route. This source fix does not establish that a fresh installed build has passed capture.
- The screenshot tool routes named Android requests through app capture/recovery; no toolkit defect was established by this investigation.

## Recommended next step

Review a fresh #20433 recovery plan before another attempt. The plan should explicitly allow one fresh lifecycle using an app build containing `5f37967bb5c236acc91eba6f0e0998f0327177a`, the normal phone configuration, and the dedicated `Pixel_9_Capture_16G` AVD. This is a recommendation only; this investigation performed no emulator or build work.

The reviewed run should use the current shared emulator lifecycle scripts under `SCREENSHOT_TOOL_DIR`, name the AVD explicitly, establish target identity and readiness, and use ownership-aware cleanup. It should inspect and hash both the named normal and post-sleep images. Accept the Storage-locations page showing roots such as Android protected folders and Internal Storage; “empty Storage roots” means that locations page, not an empty file listing. A recovered image identical to a valid normal image is acceptable. A fixture folder, permission prompt, keyguard, launcher, or blank image fails. Guarantee live-stop and cleanup on every exit.

Do not grant all-files access again when it is already allowed, repair or seed the fixture, wipe or uninstall the app, clear app data, edit AVD flags, mutate the original Pixel AVD, or make another source change without new evidence and separate review.
