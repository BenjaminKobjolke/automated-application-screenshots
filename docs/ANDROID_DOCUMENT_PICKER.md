# Android document-picker visual capture

This workflow checks an Android `ACTION_OPEN_DOCUMENT` provider from a second app. It builds and
installs the small caller app, creates one uniquely named text fixture on the configured emulator,
opens Android's system picker, and confirms that the caller can read exactly that fixture.

## Requirements

- Android SDK, Java 17+, Gradle 8.3+, and an Android emulator AVD.
- The app under test must already be installed on that AVD and expose its DocumentsProvider in
  Android's picker.
- The screenshot-tool JSON config must contain `live.target: "android_emulator"` and the named
  `live.avd` to use. The normal live `project_dir` and Flutter settings are not used by this
  workflow.
- Know the provider's label as Android displays it in the picker.

The caller uses Android Gradle Plugin 8.2.2 with Gradle 8.3 and Java 17, and compiles against the
installed Android SDK platform 34. AndroidX Test runner 1.7.0 and JUnit extension 1.3.0 provide its
instrumentation test runner. These versions were checked against the installed SDK and the
[Android Gradle Plugin compatibility table](https://developer.android.com/build/releases/about-agp)
and [AndroidX Test release notes](https://developer.android.com/jetpack/androidx/releases/test).

## Run

```powershell
uv run python -m screenshot_tool.android_document_picker `
  --config D:/path/to/app-config.json `
  --target-package de.example.app `
  --provider-label "Example App" `
  --output-dir D:/path/to/visual-output
```

The workflow requires the named AVD and refuses a physical-device target. It checks that the
target package is already installed, then builds and installs only the test caller. The app under
test is not reset or removed.

The workflow always opens `Show roots` and tries provider entries containing the configured label
in screen order. It only counts rows of the roots drawer: Android 36 also shows the provider as an
app chip on the screen behind the open drawer, and a tap on that chip lands on the drawer's own
`Downloads` root. It continues only when the provider hierarchy exposes exactly one actionable
`Download` or `Downloads` row outside the drawer, then selects the uniquely named fixture directory inside that
folder. Android can expose the same label on a heading and on the folder row, so navigation ignores
matching non-actionable labels and fails closed when the fixture match is duplicated or cannot be
selected safely.

## Outputs and cleanup

The output directory receives:

- `picker.png` — Android's system picker before the provider and fixture are selected.
- `caller-result.png` — the caller after Android returns the selected document URI.

The caller exposes `DOCUMENT_READ_OK:<sha256>` as accessible text only when the URI can be read and
its contents match the fixture. The command succeeds only when that exact result is visible.
When the picker flow fails, the workflow also writes `picker-failure-hierarchy.xml` when the
hierarchy can be read, and logs the remote fixture listing, `sample.txt` contents, and whether they
match the expected run token before cleanup.
Regardless of success or failure, cleanup removes only the unique
`/sdcard/Download/screenshot-tool-visual-<run-id>` directory created for that run. Other Downloads
content and the app under test are preserved. The emulator is stopped through the existing
ownership-aware lifecycle, so an emulator that was already running stays running.

## Use from a project visual check

Install and launch the app under test on the configured AVD before calling this workflow. Pass the
app's package name, its DocumentsProvider label, and the visual check's output folder. A successful
run produces both PNGs and confirms the selected URI was readable; the visual check can then review
the picker and caller screenshots as evidence of the UI state.
