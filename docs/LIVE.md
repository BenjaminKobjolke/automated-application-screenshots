# Live Flutter sessions

Live mode is for quick UI iteration. The screenshot tool starts Flutter once, keeps the app and its connector connection alive, then accepts commands to list screens, reload code, capture a named screen, forward live gestures, read visible text, tap by text or key, type text, press keys, and reset app settings. Detached calls let a caller start, control and stop a session with separate one-shot commands.

## Configure an app

Add a `live` object to the app's screenshot config:

```json
{
  "output_dir": "output",
  "live": {
    "target": "android_emulator",
    "avd": "Pixel_7_API_34",
    "devices": {"phone": "Pixel_9", "tablet": "Pixel_Tablet"},
    "headless": false,
    "port": 8766,
    "flutter": ["fvm", "flutter"],
    "run_args": ["--flavor", "dev"],
    "project_dir": "../..",
    "app_settings": {"demo_account_token": ""},
    "start_timeout": 900
  }
}
```

`target` is `windows`, `android_emulator` or `ios_simulator` (macOS, see [iOS Simulator sessions](#ios-simulator-sessions)). `--target` can override it for one run. For Android, `avd` is the default emulator and `devices` optionally maps short names to AVD names. Pass `--live-device NAME` to select one of those names for a run. Pass `--live-log-dir FOLDER` with `--live` to keep `emulator.log` and `logcat.txt` from an Android live session in that folder; these are the same files a detached session writes, and a failed recovery's device-state message names both paths. This option has no effect on Windows targets. The tool matches a requested AVD exactly: if a different emulator is already running, it starts the requested AVD and stops only the emulator it started when the session receives `stop`; a matching emulator that was already running is reused and left open unless its health check requires a restart. Without an AVD request, the first running emulator is reused. Reused emulators are checked with `pm path android`; if that query takes 10 seconds or more, the tool shuts the emulator down and starts it fresh with the usual flags. Ordinary capture, reuse, recovery and launch paths refuse AVDs held by an owned shared session. Owned shared startup requires an AVD and refuses any already-running or unreadable target instead of reusing, restarting or killing it. If ordinary health recovery cannot shut an emulator down, startup fails with the emulator name, measured time and instructions to close it and retry. `headless: true` starts a new emulator without a window. Set `gpu` to `auto`, `host`, `swiftshader_indirect`, `angle_indirect`, or `guest` to select its graphics mode; when omitted, the emulator chooses its default. Try `gpu: "host"` when the emulator log says "Switching to software rendering" and the emulator crashes. A new emulator starts with `-crash-report-mode disabled`, so a pending crash report from an earlier crash never blocks start-up. Windows Flutter needs an unlocked interactive desktop. Android can run headless.

`emulator` and `adb` are taken from PATH, otherwise from `ANDROID_HOME` or `ANDROID_SDK_ROOT` (`emulator/`, `platform-tools/`); if none has them, `start` fails with an error naming the missing program and where it looked.

### Emulator launch environment protection

Owned starts, ordinary starts and restarts, recovery cold boots, and `tools\\start_emulator.bat` remove paths that resolve inside a verified FMAN frozen bundle from the child emulator environment. Unrelated PATH entries, Android SDK settings, and caller configuration are preserved. On Windows, process creation is briefly serialized while a confirmed FMAN `SetDllDirectory` value is cleared and then restored; this process-global interval covers creation only, not emulator boot.

The standalone batch launcher requires `uv` and this repository's `.venv`. It reports either missing prerequisite and does not fall back to an unprotected launch.

An emulator that already loaded a DLL from the FMAN bundle must be restarted by its owner. Recovery or reattach that reuses the same emulator does not unload mapped DLLs. For an owned session, identify its folder and generation, then run `--live-stop-owned FOLDER --expected-generation GENERATION` with the matching owner identity. Confirm that cleanup succeeded before starting a fresh session through the normal adapter after updating Screenshots. For an ordinary session, use its documented stop/start flow. This migration never targets another owner's session and does not require wiping an AVD.

`port` is the local TCP port the app connects to. The tool derives `AUTOMATION_HOST` as `127.0.0.1:<port>` for both targets. On Android, the tool sets up `adb reverse tcp:<port> tcp:<port>` before Flutter starts and removes it when the session stops. This keeps the automation connection available in airplane mode; other app traffic still uses the emulator's network. `flutter` is a command prefix (`["flutter"]` by default), `run_args` adds arguments to `flutter run`, and `project_dir` resolves relative to the config file. `app_settings` are sent with each reset. A live `reset` command may replace them for this session; the replacement is used for later resets and after app reconnects. Keep credentials out of committed example configs; use a local config for test account tokens.

`start_timeout` covers Flutter's build, app launch, and connection. When `flutter run` exits before it reports `app.started` (for example a lost VM service while creating DevFS), the tool starts it once more on the same device with the same arguments within the remaining `start_timeout`; this also applies to relaunches (reload, `reattach`, shot recovery). If it exits again, the error is `Flutter exited before reporting app.started` with the Flutter output of both attempts. A start that is still running when `start_timeout` ends fails with `Flutter did not report app.started before timeout` and is not retried. Reload, navigation, and screenshot requests have a 60 second timeout.
Android adb commands made during live operations are bounded to 30 seconds. A timeout or other
command failure returns an `ok:false` response that names the component or command that failed.
The live tool writes each command and its success, error, or timeout duration to stderr; when an
Android command fails, it also logs the available emulator device state.

## Starting, stopping and resetting an emulator by hand

Use these scripts instead of raw `emulator` commands, in every project:

```bat
tools\start_emulator.bat <avd> [port]
tools\stop_emulator.bat <avd>
tools\reset_emulator.bat <avd> [port]
```

- `start` always cold-boots, saves no snapshot and disables the crash-report dialog, which otherwise blocks the next start after a crash. It returns right away; wait for `adb -s emulator-<port> shell getprop sys.boot_completed` to print `1`. Without a name it starts the first AVD.
- `stop` closes only the named AVD. If it does not close within 60 seconds, or hangs before Android starts, its processes are ended.
- `reset` stops the named AVD, **erases its data** and starts it again. The name is required.

Watcher agents find this folder through `SCREENSHOT_TOOL_DIR`.

If a new AVD never finishes starting, check `target=` in `%USERPROFILE%\.android\avd\<avd>.ini`. `avdmanager` writes `target=android-0` for images such as Android 37.1. The emulator then treats the AVD as a very old Android version, and `surfaceflinger` aborts in a loop with `Assertion failed: !rcEnc->featureInfo()->hasReadColorBufferDma`. Set the image's API level, for example `target=android-37.1`, and start the AVD again. No reset is needed.

## Larger Android phone capture AVD

The capture host now has a separate `Pixel_9_Capture_16G` AVD for Media File Explorer phone captures. It uses `system-images;android-36;google_apis_playstore;x86_64`, keeps the Pixel 9 display at 1080 x 2424 and density 420, and sets `disk.dataPartition.size=16G` before its first boot. On the host used for this setup, its AVD directory is `C:\Users\XIDA\.android\avd\Pixel_9_Capture_16G.avd`.

To provision the same target on another capture host, install the Android 36 Google Play x86_64 image and Pixel 9 device profile, and require at least 24 GiB free on the AVD destination volume. Then run `avdmanager create avd --name Pixel_9_Capture_16G --package "system-images;android-36;google_apis_playstore;x86_64" --device pixel_9`. Before the first boot, set one `disk.dataPartition.size=16G` entry in the new AVD's `config.ini` and retain the generated image and display settings. The `-c` option allocates an SD card; it does not increase internal `/data` space. Do not resize, wipe, or copy data from the original `Pixel_9` AVD.

The new AVD measured 16,337,876 KiB total `/data`, with 15,425,312 KiB free before install and 14,061,276 KiB free after Media File Explorer installed. The first live-start lost its app connection while waiting for `reset_done` (`WinError 10053`) after 1,038 seconds, so it produced no screenshot. On a follow-up run, live-start succeeded in 92.87 seconds. The first browser shot showed the app's storage-permission prompt; after granting `MANAGE_EXTERNAL_STORAGE` on this new AVD, the named `browser` capture succeeded and showed the Storage browser with Android protected folders and Internal Storage. At capture startup `/data` had 14,058,268 KiB free. Live-stop succeeded, `stay_on_while_plugged_in` returned to its baseline value of `15`, reverse mappings remained empty, the new emulator was shut down with its app data retained, and ports 8767/8768 were clear. The original `Pixel_9` pointer and config hashes still match the recorded preflight values.

The permanent Media File Explorer selection change was completed in linked todo #20264: the normal phone mapping uses `Pixel_9_Capture_16G`, while the tablet mapping remains `Pixel_Tablet`. The AVD is machine-local and must be provisioned on each capture host.

## #20433 16 GiB phone capture attempt (2026-12-17)

The configured phone selected `Pixel_9_Capture_16G` as `emulator-5556`. Its `/data/user/0` mount measured 16,337,876 KiB total and 11,377,748 KiB available. The app package was installed, `MANAGE_EXTERNAL_STORAGE` was already allowed, live-start succeeded in 72.6 seconds, and the screen registry listed `browser` as the main folder browser. Both named browser requests returned success, but both images showed `live_long_grid` with “No folders or files found” instead of the planned Storage roots view with Android protected folders and Internal Storage. They are retained with the attempt diagnostics and are not presented as valid captures.

The recovery request followed verified sleep (`mWakefulness=Asleep`, `SCREEN_STATE_OFF`). Cleanup succeeded: live-stop returned `stopped:true`, stay-on remained `15`, reverse mappings remained empty, the owned AVD was shut down, no session reservation or listener remained, and only the pre-existing `Pixel_9_Isolated` device remained online. Detailed diagnostics are under `tickets/20433/work/run-20261217-2335-codex/`.

## Run and send commands

Start the tool from a terminal:

```text
uv run screenshot-tool --config path/to/app.json --live
uv run screenshot-tool --config path/to/app.json --live --target windows
uv run screenshot-tool --config path/to/app.json --live --live-device tablet
uv run screenshot-tool --config path/to/app.json --live --live-device tablet --live-log-dir path/to/logs
```

The process reads one JSON object per line from stdin and writes exactly one JSON response line to stdout. Logs go to stderr. A caller can include an `id`; the matching response echoes it.

```json
{"command":"start","id":1}
{"command":"screens","id":2}
{"command":"shot","screen":"home","out":"output/home.png","theme":"dark","id":3}
{"command":"gesture","kind":"tap","at":[0.5,0.4],"id":4}
{"command":"reload","id":5}
{"command":"read_text","id":6}
{"command":"tap_text","text":"Open details","id":7}
{"command":"tap_key","key":"details_button","id":8}
{"command":"type_text","text":"hello","field":"Name","id":9}
{"command":"press_key","key":"escape","id":10}
{"command":"home","id":11}
{"command":"shot","out":"output/android-home.png","id":12}
{"command":"reset","app_settings":{"demo_account_token":"recipient"},"id":13}
{"command":"reattach","id":14}
{"command":"stop","id":15}
```

`start` launches the app and resets it. `screens` returns the connector's screen registry. `shot` navigates to the requested screen and saves its PNG to `out`. It accepts optional `theme` (`dark` or `light`), `section` (a non-empty key registered for that screen), `full` (`true` for a stitched full-length PNG), `record_id` (an integer id for the record the screen opens, such as a todo id; only for screens whose `screens` entry has `record_id`), `language` (a UI language code such as `de` or `en-US`, passed to the app's prepare callback on `navigate`), `orientation` (`portrait` or `landscape`, Android only), and `pixel_ratio` (a number above 0 and at most 4, default `1.0`). `pixel_ratio` sets the resolution of app renders: `1.0` saves logical pixels (412 px wide on a Pixel 9), `2.625` saves that phone's native 1080 px. The connector lowers the ratio of very long `full` captures to its image size limit. iOS Simulator and Android system-window shots always have the native display size. Orientation is restored after each shot, and natural tablet orientation is handled automatically. For example:

`home` is Android-only: it sends Android's Home key to the selected emulator. Follow it with a current-state `shot` (without `screen`) to save the launcher as a full-device PNG:

```json
{"command":"home"}
{"command":"shot","out":"output/android-home.png"}
```

```json
{"command":"shot","screen":"habit_edit","out":"output/habit-edit.png","theme":"dark","section":"additional_information"}
{"command":"shot","screen":"home","out":"output/home-full.png","full":true}
{"command":"shot","screen":"todo_detail","out":"output/todo-11551.png","record_id":11551}
{"command":"shot","screen":"home","out":"output/home-de.png","language":"de"}
{"command":"shot","screen":"browser","out":"output/browser-tablet-landscape.png","orientation":"landscape"}
{"command":"shot","screen":"home","out":"output/home-sharp.png","pixel_ratio":2.625}
```

Callers such as the Tickets Watcher can read the keys of `live.devices` to list available devices. Android orientation values are always `portrait` and `landscape`.

`section` and `full` cannot be combined. The language applies to that shot only; a shot without it sends no language and the app opens in its default language. An app that does not apply the requested language also shows its default language. A request without the other optional fields keeps the existing behavior. `screens` includes `sections` only for screens that register them and `record_id` (the id's meaning) only for screens that accept one. An id sent to a screen that takes none returns the app's error as `ok:false`. The request `id` remains a response-correlation id and is never forwarded as a record id. Invalid option values and connector errors return `ok:false` with an `error` message. Reload tries hot reload, hot restart, then relaunch if Flutter exits. Its `outcome` is `reloaded`, `restarted`, `relaunched`, `compile_error`, `unresponsive` or `failed`. An `unresponsive` result means the app did not answer the hot restart; the tool stops the Flutter process and the next `reload` relaunches it. Compile details are returned in `output`. Send `stop` or close stdin to clean up the Flutter process and any emulator this tool started. An emulator that was already running is left open.

Before `start`, commands other than `stop` return `{"ok":false,"error":"not started"}`. Malformed JSON and unknown commands return an error response; the process remains available for the next line.

### Reading and acting on text

`read_text` returns visible entries in app reading order. Each entry has `text`, `kind` (`text`, `button`, `text_field`, `switch` or `checkbox`), `enabled` and `bounds` (`[left, top, right, bottom]` fractions of the app view). Text fields may also include `label`, `hint` and `value`. Switch entries may include `checked` as a boolean for their current on/off state. Checkboxes, radio buttons and custom controls with checked semantics use `kind: "checkbox"`; their boolean `checked` value indicates whether they are selected. Mixed checkbox states omit `checked`, and checkbox entries may have an empty `text` when they have no label. Optional fields are omitted when absent, so older connector responses remain valid; a present `checked` value must be a boolean. Unknown entry kinds are skipped so a newer connector can add kinds without breaking older tools.

```json
{"text":"Dual-pane browsing","kind":"switch","enabled":true,"bounds":[0.1,0.2,0.9,0.3],"checked":false}
{"text":"Email alerts","kind":"checkbox","enabled":true,"bounds":[0.1,0.3,0.9,0.4],"checked":true}
{"text":"Push alerts","kind":"checkbox","enabled":false,"bounds":[0.1,0.4,0.9,0.5],"checked":false}
{"text":"More options","kind":"checkbox","enabled":true,"bounds":[0.1,0.5,0.9,0.6]}
{"text":"","kind":"checkbox","enabled":true,"bounds":[0.1,0.6,0.9,0.7],"checked":true}
```

`tap_text` requires a non-empty `text`. It matches exactly by default; set `match` to `contains` for a substring match. `index` optionally selects a zero-based match when more than one item matches. If no item matches, or several match without an index, the connector error names the candidates. `tap_key` requires a non-empty `key` matching a widget's `ValueKey<String>`. `type_text` requires non-empty `text` and types into the focused field; optional `field` first focuses a field by its label or hint. `press_key` requires one of `enter`, `tab`, `shift_tab`, `escape`, `backspace`, `arrow_up`, `arrow_down`, `arrow_left` or `arrow_right`.

`reset` sends the app's existing reset command. `app_settings` is optional and must be an object when supplied. Supplying it replaces the session's current settings; omitting it reapplies those settings. The replacement also applies after a hot restart or relaunch. A successful reset replies `{"ok":true,"command":"reset"}` (and echoes `id` when provided).

`reattach` brings the app connection back after something outside the tool killed the app, for example `adb shell am force-stop <package>` or revoking a runtime permission with `pm revoke`. While Flutter is still running, it first sends the app a `list_screens` probe with a 10-second limit. When the app answers, nothing else happens and the reply is `{"ok":true,"command":"reattach","result":"connected"}`, so a reattach on a live app is a cheap no-op. When Flutter has exited, or the probe finds the app connection closed or silent, the tool stops the leftover Flutter process and starts the config's `flutter` command again on the same device, accepts the new app connection and sends the connector `reset`, then replies `{"ok":true,"command":"reattach","result":"relaunched"}`. A failure replies `{"ok":false,"command":"reattach","error":"...","output":"..."}` with the Flutter output. Reattach never clears app data, uninstalls, or grants or revokes permissions; `flutter run` installs only when the build changed, and then updates the app in place, so app data and runtime permission state survive. After a relaunch the connector `reset` is re-sent with the session's current `app_settings` (the config's, or the last `reset` replacement); it is not sent when the app was still connected. What that reset changes is decided by the app's prepare callback. The config's `flutter` command, including any wrapper script it names, runs again, so wrapper side effects repeat. Reattach does not restart or re-check the Android emulator.

To preserve the screen or intent of an app already opened from outside Flutter, use [external Android reattach](#reattaching-to-an-externally-launched-app).

Successful replies use the connector's event and are returned to the CLI as `ok:true`: `read_text` includes `entries`; `tap_text` and `type_text` include `text`; `tap_key` and `press_key` include `key`. A connector `error` event becomes `ok:false` with its message, and the live session remains available for another command.

```json
{"command":"read_text","id":12}
{"command":"tap_text","text":"Open details","match":"contains","index":0,"id":13}
{"command":"tap_key","key":"details_button","id":14}
{"command":"type_text","text":"ada@example.com","field":"Email","id":15}
{"command":"press_key","key":"shift_tab","id":16}
```

## Connector protocol

### Gestures and current-state shots

`gesture` sends a `tap`, `drag`, or `pinch` without navigating. Points are `[x,y]` fractions from `0` to `1` across the app view. Add both `screen` and `section` to target a registered section instead; a section requires its screen. `tap` uses `at`; `drag` uses `from` and `to`; `pinch` uses `center` and a positive `scale` (above `1` zooms in, below `1` zooms out). `duration_ms` is optional; the connector uses 100 ms for taps and 300 ms for drags and pinches by default. Invalid values and connector errors return `ok:false` with the error message.

To reach content below a scrollable screen's fold, read its visible text, send a bounded drag, then read the visible text again. Repeat only as needed, using the changed entries to confirm that the content moved.

A `shot` without `screen` captures the current app state without sending `navigate`, preserving zoom or pan. It still requires `out`; `theme` and `full` are allowed. `section`, `record_id`, and `language` require a named `screen`.

```json
{"command":"shot","screen":"todo_detail","record_id":11551,"out":"output/detail.png"}
{"command":"gesture","kind":"tap","at":[0.5,0.4]}
{"command":"shot","out":"output/open.png"}
{"command":"gesture","kind":"pinch","center":[0.5,0.5],"scale":2.0}
{"command":"shot","out":"output/zoomed.png"}
{"command":"gesture","kind":"drag","from":[0.5,0.5],"to":[0.7,0.4]}
{"command":"shot","out":"output/moved.png"}
```

The same commands work with `windows`, `android_emulator` and `ios_simulator` targets; on `ios_simulator` a `shot` is a native display capture and `full` is refused (see below).

#### System windows on Android emulators

When an Android live session starts, it records the connected app's package. If another package
comes to the foreground, a current-state `shot` captures the full device screen with `adb`
instead of asking the hidden app for an image. During that time, `tap` and `drag` coordinates
are fractions of the full device screen, and `tap_text` matches labels from Android's UI
hierarchy by `text` or `content-desc`:

```json
{"command":"tap_text","text":"USE THIS FOLDER","match":"exact"}
```

`pinch`, gestures with `screen` or `section`, and shots with `screen`, `section`, or `theme` are
unavailable while a system window is in front. Other app-only inputs such as `read_text`,
`tap_key`, `type_text`, and `press_key` also return `ok:false` in that state. When the app
returns to the foreground, gestures and screenshots use the app connector again.

The connector connects to `AUTOMATION_HOST` over TCP and handles one JSON command at a time. The tool uses these live commands:

| Tool sends | Connector replies |
|---|---|
| `{"command":"list_screens"}` | `{"event":"screens","screens":[...]}` |
| `{"command":"set_theme","theme":"dark"}` | `{"event":"theme_set","theme":"dark"}`; an app without a theme hook reports an `error` |
| `{"command":"navigate","screen":"habit_edit","section":"additional_information"}` | `{"event":"navigated","screen":"habit_edit"}` after scrolling; unknown sections report an `error` naming the key and screen |
| `{"command":"navigate","screen":"todo_detail","record_id":11551}` | `{"event":"navigated","screen":"todo_detail"}` after opening that record; screens without record support report an `error` |
| `{"command":"navigate","screen":"home","language":"de"}` | `{"event":"navigated","screen":"home"}` after the app's prepare callback receives the language |
| `{"command":"gesture","kind":"tap","at":[0.5,0.4]}` | `{"event":"gestured","kind":"tap"}` |
| `{"command":"gesture","kind":"drag","from":[0.2,0.5],"to":[0.8,0.5],"duration_ms":400}` | `{"event":"gestured","kind":"drag"}` |
| `{"command":"gesture","kind":"pinch","center":[0.5,0.5],"scale":2.0,"screen":"image_viewer","section":"image"}` | `{"event":"gestured","kind":"pinch"}` |
| `{"command":"read_text"}` | `{"event":"visible_text","entries":[...]}` |
| `{"command":"tap_text","text":"Sign in","match":"exact","index":0}` | `{"event":"text_tapped","text":"Sign in"}` |
| `{"command":"tap_key","key":"login_button"}` | `{"event":"key_tapped","key":"login_button"}` |
| `{"command":"type_text","text":"me@example.com","field":"Email"}` | `{"event":"text_typed","text":"me@example.com"}` |
| `{"command":"press_key","key":"shift_tab"}` | `{"event":"key_pressed","key":"shift_tab"}` |
| `{"command":"screenshot","name":"home","pixel_ratio":1.0,"full":true}` | Existing `screenshot` event with one base64 PNG of the full scrollable content |
| `{"command":"screenshot","name":"current","pixel_ratio":1.0}` | Existing `screenshot` event; sent without `navigate` for a current-state shot |
| `{"command":"reset","settings":{}}` | `{"event":"reset_done"}` |

The live `reset` command forwards this existing connector command and waits for `reset_done`.
During startup, a connection that closes before replying to `reset_done`, or stays silent for 90 seconds (or the remaining `start_timeout` when shorter), is treated as stale; the tool accepts another connection within the same `start_timeout`. If no app completes the reset before that deadline, the error identifies an app that connected but never answered reset and includes the connection-accepted and reset-sent times. The live log records those times as `App connection accepted at …` and `Sent 'reset' at …`.

The `section`, `record_id` and `language` fields on `navigate` and the `full` field on `screenshot` are optional. `list_screens` screen items may include a `sections` array of registered section keys and a `record_id` string describing the accepted id (for example, `todo id`). See the connector's `docs/LIVE_SCREENS.md` for registering record screens. Apps must expose a theme hook to support `set_theme`; when no hook is available they should send an `error` event such as `theme switching is not supported by this app`.

Any operation can reply with the existing `error` event and a message. After a hot restart the app reconnects; the tool accepts the new connection and resets it before continuing. The shared connector guide covers screen registration, debug-only use, test login setup, and screen preparation.

## iOS Simulator sessions

On macOS with Xcode, `target: "ios_simulator"` runs `flutter run -d <UDID>` on one dedicated simulator. Set `live.simulator` to its exact UDID or exact unique name (for example a simulator created only for screenshots with `xcrun simctl create`). The tool refuses `booted`, unknown, unavailable and duplicate names instead of guessing. It boots the simulator when it is shut down and shuts it down on `stop` only when this session booted it; a simulator that was already running is left running.

```json
{
  "live": {
    "target": "ios_simulator",
    "simulator": "GoRabbits Media iPhone 17 Pro",
    "port": 8767,
    "flutter": ["flutter"],
    "project_dir": "../app",
    "run_args": ["-t", "lib/main_fixture.dart"],
    "app_settings": {"keep_session": "true"}
  }
}
```

A `shot` on this target is a real display capture (`xcrun simctl io <UDID> screenshot --mask=ignored`), so it has the device's native pixel size and status bar. Each capture first asks the app for its own frame and compares it with the display (the status bar and home indicator bands excluded); a system alert, a permission sheet or another app on the display fails the shot instead of saving it. The PNG is written atomically and is opaque RGB. `full` (a long app render) is refused because it would not be a display capture. `home` is Android-only.

Store media batches use the same capture path without the Flutter daemon; see [IOS_MEDIA.md](IOS_MEDIA.md).

## Troubleshooting

- **Flutter command not found:** set `flutter` to the installed command prefix, such as `["fvm", "flutter"]`.
- **Android app cannot connect:** check `adb -s <serial> reverse --list` shows the configured port, and that the port is free.
- **No app connection before timeout:** confirm the connector is enabled in the debug build and that `project_dir` points to the Flutter app.
- **Windows screenshots fail on a locked or minimized desktop:** unlock the desktop, restore the app window, then request the screenshot again.
- **Hot reload reports a compile error:** fix the reported Dart error and send `reload` again. If reload cannot update the app, the tool attempts a hot restart or relaunch.
- **Reload reports `unresponsive`:** the app froze (for example, an Android ANR); this is not a code error. Check the emulator log, then send `reload` to relaunch or send `stop` and `start` again.
- **`Flutter process exited while waiting for the app`**. Send `reattach` to start Flutter again. To preserve an existing external launch, see [external Android reattach](#reattaching-to-an-externally-launched-app).
- **Timed out waiting for `theme_set`:** the connector does not support theme switching yet. Update it to handle `set_theme` and reply with `theme_set`; older connectors ignore this command and the tool waits up to 60 seconds.

Live mode is separate from `--demo`: it does not record video or run scripted demo steps. Existing demo and network modes continue to use their existing commands.

### Detached session

Use separate foreground calls when the caller cannot keep the live JSON-lines stream open. The start command uses the live config and returns after Flutter connects and the app has been reset. It prints a JSON success response such as `{"ok":true,"device":"windows"}`:

```text
uv run screenshot-tool --config path/to/app.json --live-start path/to/session
uv run screenshot-tool --live-send path/to/session '{"command":"read_text"}'
uv run screenshot-tool --live-send path/to/session '{"command":"tap_text","text":"Open details"}'
uv run screenshot-tool --live-send path/to/session '{"command":"home"}'
uv run screenshot-tool --live-send path/to/session '{"command":"shot","out":"C:/temp/android-home.png"}'
uv run screenshot-tool --live-send path/to/session '{"command":"shot","out":"C:/temp/current.png"}'
uv run screenshot-tool --live-send path/to/session '{"command":"reattach"}'
uv run screenshot-tool --live-stop path/to/session
```

`reattach` is the way back after something outside the tool killed the app (for example `adb shell am force-stop <package>` or `pm revoke`): it keeps the same session folder, and later `--live-send` calls work again. It replies `{"ok":true,"command":"reattach","result":"connected"}` when the app was still alive and `{"ok":true,"command":"reattach","result":"relaunched"}` after a relaunch, and returns within the session's start reply budget (`4 × start_timeout + 60` seconds on Android). The exit codes are the same as for every `--live-send` below. See [reattach](#reading-and-acting-on-text) for what a relaunch keeps.

For a cold launch started by another app or by adb, use [external Android reattach](#reattaching-to-an-externally-launched-app) before interacting with the launched app.

Each `--live-send` call accepts any live JSON command, including `shot` with `out`, and prints one JSON response. Use an absolute screenshot output path: a relative `out` is resolved from the background process's working directory, which is the directory from which `--live-start` was called.

Exit codes are `0` for success (including stopping an already stopped session), `1` for a live command or startup failure, `2` for invalid command-line usage, and `3` when `--live-send` cannot find or reach a session. A second start using a folder that already has a live session is refused.

The session folder contains `live-session.json` with the loopback port, random per-session token and process id, plus `live.log` with the detached server output. The control server listens on `127.0.0.1` only and requires its session token. `--live-stop` is idempotent: it ends the Flutter session and removes the session file; calling it when no session exists succeeds and reports `stopped:false`.

#### Owned sessions for shared callers

Set `TICKETS_SHARED_DRIVER_OWNER` to a unique, non-secret caller id for an opt-in shared Android session. Use 1–128 ASCII letters, digits, `.`, `_` or `-`. An unset or empty variable keeps ordinary local behavior; an invalid non-empty value is rejected. `TICKETS_RUN_DEADLINE_EPOCH` is never an ownership identity.

```text
TICKETS_SHARED_DRIVER_OWNER=watcher-run-<unique-id> uv run screenshot-tool --config path/to/app.json --live-start path/to/session
TICKETS_SHARED_DRIVER_OWNER=watcher-run-<unique-id> uv run screenshot-tool --live-status path/to/session
TICKETS_SHARED_DRIVER_OWNER=watcher-run-<unique-id> uv run screenshot-tool --live-send path/to/session '{"command":"read_text"}'
TICKETS_SHARED_DRIVER_OWNER=watcher-run-<unique-id> uv run screenshot-tool --live-stop-owned path/to/session
```

Owned startup requires `live.avd` or `--live-device`, reserves that AVD before launching anything, and refuses an occupied or unreadable emulator, an existing session folder, or another reservation. It never reuses or restarts an emulator. A successful `--live-start` response adds the non-secret `owner`, opaque `generation` and `avd` fields to `{"ok":true,"device":"..."}`. `--live-send` and `--live-stop` require the same owner and current generation; mismatches return `{"ok":false,"reason":"not_owner"|"stale_generation"|"not_owned_session"}` with exit code 4 and deliver no command. Ordinary callers likewise cannot replace an owned folder.

`--live-stop-owned FOLDER` is the safe cleanup operation for a shared adapter. Call it in `finally`, including when startup failed or returned no reply. Without a generation input, it keeps its existing behavior, including partial-start cleanup. Pass `--expected-generation GENERATION` or set `TICKETS_SHARED_DRIVER_GENERATION` to scope cleanup to that caller generation; when both are supplied they must match. Invalid or conflicting values fail before effects. Confirmed cleanup returns `{"ok":true,"schema_version":1,"action":"stopped"|"noop","reason":"..."}`; uncertain cleanup returns `{"ok":false,"action":"failed","reason":"..."}` with exit code 1 and retains the reservation.

Owned shutdown waits through temporary `offline` inventory or an emulator that stops answering its AVD-name query, then uses guarded process cleanup; the slot remains held if the final inventory is unreadable. Allow callers up to 90 seconds for an owned stop. Owned starts select and record an available emulator console port so multiple running emulators remain individually identifiable.

`--live-status [FOLDER]` is read-only and needs no credentials. It prints versioned JSON with capabilities, reservations, and (when requested) session kind, `owner_matches`, state (`starting`, `ready`, `stopping` or `error`) and readiness. It advertises `capabilities.stop_owned_error_recovery`, `capabilities.recover_owned`, `capabilities.adapter_restoration` and `recovery_schema_version` so an adapter can discover both recovery entry points. It never includes the control token, port, process ids, settings or logs. `generation` and `serial` appear only for records whose owner matches the environment; recovery progress is likewise owner-scoped. Status exit code is 0. Owned refusal results use exit code 4; existing codes remain 0 (success), 1 (operation failure), 2 (invalid arguments) and 3 (unreachable ordinary session).

Reservations do not expire based on time, process id or run deadline. A crashed owner remains visible as occupied until the same owner completes an appropriate cleanup. A matching owner can start recovery through `--live-stop-owned FOLDER --expected-generation GENERATION --restore-request REQUEST.json`, with the complete request from its journal. After the first request is saved, the same owner and generation can retry with the bare `--live-stop-owned FOLDER`; the exact saved request and progress are reused. An old `error` reservation without saved recovery evidence returns `restoration_request_required` and remains unchanged until the caller supplies a complete request. Uncertain recovery returns the reservation to `error` with its request digest and progress intact, and it is never force-released. One residual race remains for ordinary captures: an ordinary command that checked the registry just before an owned reservation can reach its adb operation concurrently. Owned startup detects a running AVD and refuses, so it will not take over that emulator.

Adapter recipe for #20155: create a fresh unique owner for the run, set it for `--live-start`, inspect `--live-status FOLDER` before interactions, keep it set for each `--live-send`, and always invoke `--live-stop-owned FOLDER` in `finally` with the same owner—even when start returned nothing. Do not derive the owner from a deadline or reuse it for another run.

#### Recovering an errored owned session

For compatibility, the dedicated `--live-recover-owned` command remains available, and `--live-stop-owned` also accepts an initial complete request for a matching `error` reservation. For example, call `--live-stop-owned FOLDER --expected-generation GENERATION --restore-request REQUEST.json` as the original owner. Set `TICKETS_SHARED_DRIVER_GENERATION` to the same upstream generation when using the environment fallback; if the flag and variable disagree, the command refuses before device effects. The request must contain every journaled obligation and stay unchanged across retries. After that first request is persisted, retry through `--live-stop-owned FOLDER` with the same owner and generation; the saved request is reused. Keep the app journal on refusal, failure or a lost reply, and clear it only after confirmed completion.

Keep the app's authorized generation separate from the screenshot tool's upstream generation. The app generation authorizes the adapter's own slot; `--expected-generation` must be the upstream generation recorded when that specific screenshot-tool session was created. Status can advertise capabilities and show owner-scoped progress, but status never authorizes takeover. Tickets App todo #20259 consumes this contract and performs the specifically approved failed-session retirement and fresh-session lifecycle; this prerequisite only implements and tests the screenshot tool operation.

The [recovery guide](LIVE_RECOVERY.md) documents the complete request and reply contract, capability discovery, budgets, refusal and failure reasons, retry rules, and adapter recipe.
The [owned startup and retirement contract](LIVE_OWNED_START.md) documents durable failed-start receipts, replay, and the separately guarded legacy path for the Tickets App adapter.

#### Android emulator sessions

Configure `live.target` as `android_emulator`, or pass `--target android_emulator` with `--live-start`. Select a named AVD from `live.devices` with `--live-device NAME`. Ordinary sessions may reuse the requested running AVD; a reservation held by an owned shared session is refused on reuse, degraded recovery and launch. In owned mode, startup requires the requested AVD to be stopped and launches its own emulator; a running, offline, unauthorized, booting or unreadable target is refused without recovery or kill. The start response's `device` field is the adb serial, for example `emulator-5554`; use it to open an app link:

During a live session, the tool keeps the emulator screen on and unlocked, then restores the prior setting when it reuses an already-running emulator.

After Flutter finishes building and reports the app started, the tool wakes the selected emulator and dismisses its keyguard again. This refresh happens before app reset and package tracking, because a long build can outlast the emulator's earlier wake operation. It reuses the original stay-on snapshot, so startup refreshes do not change what cleanup restores.

Before a named Android screenshot, the tool checks power and keyguard state separately from the foreground package. A matching foreground package or successful navigation does not prove Flutter has resumed; the connector's genuine screenshot response is the readiness check. After at most one wake, keyguard dismissal and tracked-package launch, explicit inactive or paused connector errors are polled every 0.25 seconds within one shared 30-second recovery deadline, shortened when the caller has less time. Preflight restoration and later connector retries share that same deadline. A named capture succeeds only with bytes returned by the app connector; a full-device screencap is never substituted. Completed theme and navigation preparation are kept across screenshot retries, while an inactive navigation command is retried as the unfinished command. Persistent inactivity returns a bounded error with selected-device identity, connected and foreground packages, lock observations (read from `mShowingLockscreen`, `mKeyguardShowing` or the `KeyguardStateMonitor` `mIsShowing` field; any other policy format remains unknown), the latest lifecycle rejection, phase, attempt count and elapsed time. The next action distinguishes a proven lock, unreadable diagnostics and persistent inactivity. Todo #21039 owns the actual editor restoration, accepted edit and same-launch startup milestone evidence; ordinary named demo images establish toolkit capture behavior only.

Real capture evidence for the 2026-12-11 recovery change is incomplete. The initial and resumed foreground starts built the Media File Explorer APK, but all four install attempts were refused with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location`. A later retry also built the APK and both install attempts failed with the same insufficient-storage error after about 145 seconds; Flutter never reported the app started, and no live session or device serial was returned. A further retry built the APK but again failed both streamed install attempts with the same error before Flutter reported `app.started`; it also returned no session or serial. The 2026-12-12 retry again built the APK, then both streamed installs failed with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location`; startup returned before `app.started` after 161.2 seconds, with no live session or serial. A further retry on 2026-12-12 built the APK but again failed both installs with the same error after about 98 seconds, with no live session or serial. The matching stop commands reported that no session remained. The required `screens`, normal and recovered named shots, and selected-device sleep/recovery observations have therefore not run. Free emulator internal storage before retrying the named capture. The original emulator's relock trigger remains unknown, and the separate Media File Explorer layout verdict remains with todo #19923.

The latest #19932 retry on 2026-12-12 built the APK, but both streamed installs again failed with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location` after 87.6 seconds. Flutter did not report `app.started`, so the command returned no live session or device serial; no device commands or screenshots could run. Its matching stop command reported that no session remained. Free internal storage on the configured emulator before retrying the capture.

The #19932 retry on 2026-12-12 again built the Media File Explorer APK, but both streamed installs failed with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location` after 85.9 seconds. Flutter did not report `app.started`, so no live session, device serial, package or screenshot was available; screens listing, sleep/recovery and named shots could not run. The matching stop command returned successfully with no session to stop, and adb listed no device afterward. Since startup returned no serial, no selected-device settings observation was available. Safe command output is retained with this attempt. Free internal storage on the configured emulator before retrying the capture; the original relock trigger remains unknown.

The #19932 run on 2026-12-12 retried the same configured capture. Flutter built the Media File Explorer APK, but both streamed installs again failed with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location`; the live command failed after 173.3 seconds without `app.started`, a session or a device serial. The required screen listing, selected-device sleep/recovery observations and named screenshots could not run. The matching stop command succeeded with no session to stop, and adb listed no device afterward. Run logs are retained with the ticket evidence. Free internal storage on the configured emulator before retrying; the original relock trigger remains unknown.

A further #19932 retry on 2026-12-12 built the APK, but both streamed install attempts failed with `INSTALL_FAILED_INSUFFICIENT_STORAGE: Failed to override installation location`. The live start failed after 124.3 seconds before `app.started`, so it returned no session or device serial. No screen listing, selected-device sleep/recovery observations or named screenshots could run. The matching stop returned `stopped:false`, and `adb devices -l` listed no devices. The attempt logs are retained under the ticket work folder. Free internal storage on the configured emulator before retrying; the original relock trigger remains unknown.

The #19932 run at 11:58 on 2026-12-12 retried the same capture. Flutter built the APK, but both streamed installs failed because Android reported `Requested internal only, but not enough space`; startup ended after 152.0 seconds before `app.started` and returned no session or device serial. No screen listing, selected-device sleep/recovery observation or named screenshot could run. The matching stop returned `stopped:false`, and `adb devices -l` listed no device. Logs are retained under `tickets/19932/work/live-run17/`. Free internal storage on the configured emulator before retrying; the original relock trigger remains unknown.

The #19932 run at 13:24 on 2026-12-12 retried the configured Pixel_9 capture. Flutter built the APK, but both streamed installs failed with `Requested internal only, but not enough space`; startup failed after 87.3 seconds before `app.started` and returned no session, serial, package or screenshot. Screen listing, selected-device lock observations, sleep and recovered named capture could not run. The matching stop command completed with `stopped:false`, and `adb devices -l` listed no devices. Logs and the safe command result are retained under `tickets/19932/work/live-run18/`. Free internal storage on the configured emulator before retrying. The reason the original emulator relocked remains unknown.

Detached Android sessions also keep `emulator.log` (the emulator process output) and `logcat.txt` (the device log, starting at the current boot) in the session folder. Interactive `--live` sessions keep the same files when started with `--live-log-dir FOLDER`. If a named `shot` loses its app connection or Flutter process, the tool records the device state in `live.log`, ensures the configured emulator is available, relaunches Flutter, and retries that shot once. A failed recovery reports whether adb still lists the emulator and where the logs are. Only named screenshots are retried. To capture a section, send `screen` and `section` as separate fields, for example `{"command":"shot","screen":"todo_detail","section":"origin","out":"C:/temp/todo-detail-origin.png"}`; do not encode the section as `screen@section`.

```text
adb -s emulator-5554 shell am start -a android.intent.action.VIEW -d <url>
```

The start call waits up to `4 × start_timeout + 60` seconds for Android startup, Flutter, and the app reset. Android startup does not show the Windows idle countdown. If startup fails, the session stops any emulator it started and leaves no live session running. Set `headless: true` for an agent that does not need an emulator window. `adb` and `emulator` are found on PATH or in the configured Android SDK folders, as described under [configuration](#configure-an-app).

An emulator the session started that adb lists as `unauthorized` for 60 seconds fails the start with `Android emulator <serial> is unauthorized in adb: approve 'Allow USB debugging' on the emulator screen once`. Tick **Always allow from this computer** when you approve it, so later starts pass. Emulators already listed before the launch, in any state, are ignored. A failing boot-completed query (`getprop sys.boot_completed`) while the emulator boots is retried until `start_timeout`.

#### Reattaching to an externally launched app

`reattach_external` connects an existing Android live session to an app started by adb or
another Android app. The APK must be the debug or profile build installed by that live session.
The installed connector uses the session address and reverse port from startup. Attach waits for
the Flutter daemon to exit, reads Android process and socket evidence through adb, and sends
only `list_screens` to the connector. The app keeps its launch intent and current screen.

Send this request with `--live-send FOLDER JSON` or as a line on `--live` stdin.

```json
{"command":"reattach_external","package":"com.example.app","pid":4321,"timeout":60}
```

`package` must match the full pattern `[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+`.
`pid` is the positive integer PID the caller observed after the external launch. The optional
`timeout` is a finite number in seconds, greater than zero and at most 60, with a default of 60.
One deadline covers the Flutter exit, adb reads and connector response.

On success, `--live-send` exits 0 and prints the device and process identity. Owned sessions also
return `generation`. A supplied request `id` is echoed.

```json
{"ok":true,"command":"reattach_external","result":"attached","relaunched":false,"reset":false,
 "device":{"serial":"emulator-5554","avd":"Fake_AVD"},
 "app":{"package":"com.example.app","pid":4321,"uid":10234,"start_ticks":987654}}
```

A refusal exits 1 and returns `{"ok":false,"command":"reattach_external","reason":"...","error":"..."}`.
Invalid values and requests before `start` also exit 1 and give an error message. Exit 2 covers
invalid shell options, exit 3 covers an unreachable session, and exit 4 is an ownership refusal.

| Reason | Meaning |
| --- | --- |
| `flutter_still_running` | Flutter was still running when the deadline expired. |
| `device_mismatch` | The selected Android serial, AVD or owned generation could not be matched. |
| `process_mismatch` | Exactly one process for the requested package and PID could not be found. |
| `no_matching_app` | The expected app did not connect by the deadline. |
| `app_not_responding` | A connected app stayed silent or returned an error. Its connection stays open. |
| `process_changed` | The package process disappeared or its PID, start ticks or UID changed during attach. |
| `device_unreadable` | The required adb evidence was unavailable, malformed or timed out. |

Once the command confirms Flutter has exited, the session enters external mode even if the
attach is refused. Named and current shots skip Android wake, restore and relaunch recovery.
Shots still honor explicitly requested navigation and the existing system-window handling.
`reload` is refused in this mode. Send ordinary `reattach` to leave external mode and allow
Flutter to relaunch and reset the app. A repeat `reattach_external` rechecks the same process.

Use one connector app on the session port. The socket evidence identifies the expected app UID
and remote port. If two apps connect to the same host port at the same time, a different
connection may answer the probe.

1. Start the session on an isolated Android AVD and keep the returned adb serial.
2. Force-stop the installed package on that serial and confirm its process is gone.
3. Launch the package from outside the session, such as by sharing into it from another app.
4. Read the new process ID using `adb -s SERIAL shell pidof PACKAGE`. Send `reattach_external`
   and confirm the successful reply before interacting with the app.
5. Act on the screen that the external launch opened. Attach again and compare both `app`
   objects, including `start_ticks`, to verify that the process stayed the same.
6. Always stop in a `finally` block. Use `--live-stop-owned FOLDER --expected-generation GENERATION`
   with the same owner for owned sessions. Stop closes the connector, which runs the app's normal
   restore hook while the app is running. On a reused emulator, external-mode stop leaves the
   emulator running and sends no package force-stop.

The example tool force-stops the specified package, allows up to 15 seconds to confirm the
process is gone, launches it, then allows up to 30 seconds for a new PID. It attaches, sends
`read_text` and attaches again to compare identities. It prints one JSON result and exits 0 or 1.
Its default launch is the launcher intent. Append `--` followed by arguments for `am start`
to supply a different launch intent.

Run the following with `uv run python` from this repository. Set the config path and package
for an isolated AVD with a connector-enabled app. This example assumes the config's Android
`start_timeout` is at most 120 seconds.

```python
import json
import os
import subprocess
import sys
from tempfile import mkdtemp
from uuid import uuid4

session = mkdtemp(prefix="external-reattach-")
config = "path/to/isolated-app.json"
package = "com.example.app"
cli = [sys.executable, "-m", "screenshot_tool.main"]
env = dict(os.environ, TICKETS_SHARED_DRIVER_OWNER=f"external-example-{uuid4().hex}")
env.pop("TICKETS_SHARED_DRIVER_GENERATION", None)
generation = None

try:
    start = subprocess.run(
        [*cli, "--config", config, "--live-start", session],
        env=env, capture_output=True, text=True, timeout=555, check=True,
    )
    started = json.loads(start.stdout)
    generation = started["generation"]
    subprocess.run(
        [sys.executable, "tools/external_reattach_example.py", "--session", session,
         "--serial", started["device"], "--package", package],
        env=env, timeout=360, check=True,
    )
finally:
    stop = [*cli, "--live-stop-owned", session]
    if generation:
        stop += ["--expected-generation", generation]
    subprocess.run(stop, env=env, timeout=90, check=True)
```

#### Reproducing a leftover app connection

The Flutter connector makes one connection attempt loop that retries for up to three minutes after app launch. If the app already connected and the live tool later closes that connection, the connector does not reconnect. To reproduce a stale connection, first install and stop a live session, then launch the installed app again with no live listener. Its retry loop waits while the next `--live-start` opens the listener before building and installing the replacement app. The old app then connects to the new listener, and installation replaces that app; the live start must ignore the queued connection and accept the replacement app.

On Windows, run the reusable trigger from the screenshot-tool repository root after confirming the emulator is available and port 8766 is free:

```text
uv run python tools/repro_stale_live_connection.py --app-dir "D:\GIT\BenjaminKobjolke\android\turbo-habits-app" --config tools/create_media/turbohabits.json --package de.xida.turbohabits --session "D:\GIT\BenjaminKobjolke\automated-application-screenshots\tickets\16899\work\fresh"
```

The JSON output records whether the old app connected before installation, the established connection line and its timestamp, when the app PID changed, whether live start succeeded, and whether `live.log` contains `Ignoring stale app connection`. A successful result requires all three checks: pre-install connection observed, successful live start, and stale-connection log. The helper leaves the new live session available for `--live-send` and `--live-stop`; use `--live-send` with `{"command":"read_text"}` to confirm the app responds, then stop the session when finished.

Use `reset` to switch account settings in the same emulator session. The supplied object replaces the previous settings and remains active after reconnects:

```text
uv run screenshot-tool --live-send path/to/session '{"command":"reset","app_settings":{"demo_account_token":"recipient"}}'
```

### Environment

The Flutter process inherits the environment of the process that starts live mode, including when started through `--live-start`. A driver script can set `APPDATA` or an app-specific environment variable to a temporary profile folder before invoking `--live-start`; Flutter and the app receive that value.

The #19932 retry on 2026-12-12 built the Media File Explorer APK, but both streamed installs failed because Android reported `Requested internal only, but not enough space`. The live start returned after about 103 seconds without `app.started`, a session, or a device serial. No screen listing, selected-device sleep/recovery observations, or named screenshots could run. The matching stop returned `stopped:false`, and `adb devices -l` listed no devices. The attempt output is retained under `tickets/19932/work/live-run19/`. Free internal storage on the configured emulator before retrying; the original relock trigger remains unknown.

The #19932 retry at about 18:07 on 2026-12-12 built the Media File Explorer APK, but both streamed installs failed because Android reported `Requested internal only, but not enough space`. Startup returned after approximately 94 seconds before `app.started` and provided no session, serial, package or screenshot. No device commands could run; the matching stop returned `stopped:false`, and adb listed no devices afterward. Safe command output and logs are retained under `tickets/19932/work/live-run20/`. Free internal storage on the configured Pixel_9 before retrying; the original relock trigger remains unknown.

The #19932 retry around 19:38 on 2026-12-12 reproduced the install failure: Android reported `Requested internal only, but not enough space` on both attempts. Startup ended after 100 seconds before `app.started`; no session or device serial was returned, so screen listing, lock-state checks, sleep and named screenshots could not run. The matching stop returned `stopped:false`, and adb listed no devices. Logs and the run summary are under `tickets/19932/work/live-run21/`. Free internal storage on Pixel_9 before retrying; the original relock trigger remains unknown.

The #19932 retry around 20:57 on 2026-12-12 built the Media File Explorer APK, but both streamed installs failed with `Requested internal only, but not enough space`. Startup ended after about 123 seconds before `app.started` and returned no session or device serial. The required screens listing, selected-device power/keyguard observations, sleep request and named screenshots could not run because no serial was available. The matching stop returned `stopped:false`; its attempt log and emulator logs are under `tickets/19932/work/live-run22/`. Free internal storage on Pixel_9 before retrying; the original relock trigger remains unknown.

The #19932 retry around 23:23 on 2026-12-12 reproduced the same Pixel_9 install failure: both streamed installs reported `Requested internal only, but not enough space`. Startup ended before `app.started` and returned no session or device serial, so the planned screen listing, lock observations, sleep request and named screenshots could not run. The matching stop returned `stopped:false`; the attempt logs are under `tickets/19932/work/live-run23/`. Free internal storage before retrying; the original relock trigger remains unknown.

The #19932 retry around 00:42 on 2026-12-13 again built the Media File Explorer APK, but both streamed installs on Pixel_9 failed with `Requested internal only, but not enough space`. Startup ended after 122.3 seconds before `app.started` and returned no session or device serial, so screens, power/keyguard observations, sleep and named screenshots could not run. The matching stop returned `stopped:false`; logs are under `tickets/19932/work/live-run24/`. Free internal storage before retrying; the original relock trigger remains unknown.
The #19932 live-capture retry at about 03:04 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 again rejected both streamed installs with `Requested internal only, but not enough space`. Startup ended after 141.4 seconds before `app.started` and returned no session or device serial, so screens, selected-device power/keyguard observations, sleep and named screenshots could not run. The matching stop attempt returned `stopped:false`; startup and emulator logs are under `tickets/19932/work/live-run25/`. Free internal storage before retrying; the reason the emulator originally relocked remains unknown.

The #19932 retry at about 04:15 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 again rejected both streamed installs with `Requested internal only, but not enough space`. Startup ended after about 109 seconds before `app.started`; no session or serial was returned, so screens, selected-device lock observations, sleep and named screenshots could not run. The stop attempt without a session returned `stopped:false`. Sanitized startup output and emulator logs are under `tickets/19932/work/live-run27/`. Free internal storage before retrying; the reason the emulator originally relocked remains unknown.

The #19932 retry around 11:26 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 again rejected both streamed installs with `Requested internal only, but not enough space`. Startup ended after 130.4 seconds before `app.started`, with no session or device serial; screen listing, selected-device lock observations, sleep and named screenshots could not run. The matching stop returned `stopped:false`. Sanitized output is in `tickets/19932/work/live-start-run30-safe.log`; free internal storage before retrying. The reason the original emulator relocked remains unknown.

The #19932 retry at 12:41 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 rejected both streamed installs with `Requested internal only, but not enough space`. Startup failed after 164.4 seconds before `app.started`, so no session or device serial was available for screen listing, selected-device lock observations, sleep or named screenshots. The required stop command returned `stopped:false` because startup had created no session. The startup and emulator logs are under `tickets/19932/work/live/`; the reason the original emulator relocked remains unknown.

The #19932 retry at 16:03 on 2026-12-13 again built the Media File Explorer APK, but Pixel_9 rejected both streamed installs with `Requested internal only, but not enough space`. Startup failed after 134.7 seconds before `app.started`; no session or device serial was returned, so screens, selected-device lock observations, sleep and named screenshots could not run. The required stop attempt returned `stopped:false`. Sanitized startup output is in `tickets/19932/work/live-start-run32-safe.log`; free Pixel_9 internal storage before retrying. The reason the original emulator relocked remains unknown.

The #19932 retry at 17:51 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 again rejected both streamed installs with `Requested internal only, but not enough space`. Startup failed after 104.6 seconds before `app.started`, so no session or serial was returned; screen listing, selected-device power/keyguard observations, sleep and named captures could not run. The required stop attempt returned `stopped:false` because startup created no session. The run record is `tickets/19932/work/live-capture-run33.md`. Free Pixel_9 internal storage before retrying. The original reason the emulator relocked remains unknown.

The #19932 retry at 19:05 on 2026-12-13 again built the Media File Explorer APK, but Pixel_9 rejected both streamed installs with `Requested internal only, but not enough space`. Startup failed after 111 seconds before `app.started`, with no session or device serial, so screens, selected-device power/keyguard observations, sleep and named captures could not run. The required stop attempt returned `stopped:false` because startup created no session. Sanitized output is in `tickets/19932/work/live-start-run34-safe.log`; run details are in `tickets/19932/work/live-capture-run34.md`. Free Pixel_9 internal storage before retrying; the original relock trigger remains unknown.

The #19932 retry at about 20:18 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 again rejected both streamed installs with `Requested internal only, but not enough space`. Startup failed after 86.9 seconds before `app.started`, so no session or serial was returned; screen listing, selected-device power/keyguard observations, sleep and named captures could not run. The required stop attempt returned `stopped:false`. Sanitized startup and stop output and run details are under `tickets/19932/work/live-run35/`. Free Pixel_9 internal storage before retrying; the original relock trigger remains unknown.

The #19932 retry at about 23:11 on 2026-12-13 built the Media File Explorer APK, but Pixel_9 rejected both streamed installs with `Requested internal only, but not enough space`. Flutter exited before `app.started` after 135.9 seconds, with no live session or device serial. Screen listing, selected-device power/keyguard observations, sleep and named screenshots could not run; the required stop returned `stopped:false` and status confirmed no session. The sanitized CLI output and emulator logs are under `tickets/19932/work/live-run36/`; free Pixel_9 internal storage before retrying. The reason the original emulator relocked remains unknown.

The #19932 retry around 07:54 on 2026-12-14 built the Media File Explorer APK, but both streamed installs on Pixel_9 failed with `Requested internal only, but not enough space`. The live start failed after 165.1 seconds before `app.started` and returned no session or adb serial, so screen listing, selected-device power/keyguard observations, sleep and named screenshots could not run. The required stop returned `stopped:false`, and `adb devices -l` was empty afterward. Safe startup output, the live log and emulator logs are under `tickets/19932/work/live-run39/`; free Pixel_9 internal storage before retrying. The original emulator relock trigger remains unknown.

The #19932 retry at 11:06 on 2026-12-14 built the Media File Explorer APK, but Pixel_9 rejected both streamed installs with Requested internal only, but not enough space. Live startup failed after 119.2 seconds before `app.started` with no session or adb serial, so screen listing, selected-device power/keyguard observations, sleep and named screenshots could not run; no PNG was created or inspected. The required stop returned stopped:false, and `adb devices -l` was empty after cleanup. Credential-redacted CLI output and the emulator logs are under `tickets/19932/work/; the original relock trigger remains unknown.

The #20262 retry at about 11:46 on 2026-12-14 measured 577,956 KiB available in Pixel_9's `/data` before the selected-device cache trim and 578,552 KiB afterward, a gain of 596 KiB. Media File Explorer was not installed, and the trim succeeded, but Flutter built the APK and Android still rejected the streamed install with `Requested internal only, but not enough space`; startup ended after about 100 seconds before `app.started`. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. The original stay-on value remained `15`, reverse mappings remained empty, the owned emulator was shut down and adb listed no devices afterward. Measurements, sanitized startup output and cleanup evidence are under `tickets/20262/work/run-20261214-114532/`; no AVD reset, app-data clear or manual file deletion was performed.

The #20262 retry at about 18:33 on 2026-12-14 measured 569,716 KiB available in Pixel_9's `/data` before the selected-device `pm trim-caches 999G` and 575,840 KiB afterward, a 6,124 KiB gain (`dumpsys diskstats` showed a 5,980 KiB gain). The successful third-party package inventory showed Media File Explorer was absent. Flutter built the APK, but Android again rejected its streamed install with `Requested internal only, but not enough space`; the single live-start command ended after 116.44 seconds before `app.started`. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. The live-stop command returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and cleanup left no adb device or process owned by this attempt. Evidence is under `tickets/20262/work/run-20261214-183248/`; no AVD reset, app-data clear or manual file deletion was performed.

The #20262 retry at about 20:34 on 2026-12-14 measured 568,600 KiB available in Pixel_9's `/data` before the selected-device `pm trim-caches 999G` and 573,948 KiB afterward, a 5,348 KiB gain. Media File Explorer was absent. Flutter built the APK, but Android again rejected its streamed install with `Requested internal only, but not enough space`; the single live-start attempt ended after 102.88 seconds before `app.started`. ADB reported 575,308 KiB available after the failed install. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. The live-stop command returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the attempt's emulator was shut down with no ADB device or consumer Flutter process left. Evidence is under `tickets/20262/work/run-20261214-203324-retry1/`; no AVD reset, app-data clear or manual file deletion was performed.
The #20262 Pixel_9 retry at about 23:17 on 2026-12-14 measured 567,012 KiB available in `/data` before the selected-device `pm trim-caches 999G` and 576,692 KiB afterward, a 9,680 KiB gain (`dumpsys diskstats` agreed). Media File Explorer was absent. Flutter built the APK, but Android again rejected its streamed install with `Requested internal only, but not enough space`; startup failed after 100.27 seconds before `app.started`. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. The live-stop command returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and cleanup left no adb device or attempt-owned process. Evidence is under `tickets/20262/work/storage-retry-20261214-231347/`; no AVD reset, app-data clear or manual file deletion was performed.

## Pixel_9 cache-only retry (2026-12-15)

The approved retry booted the existing `Pixel_9` without wiping its data. It had 535,036 KiB free in `/data` before one successful `pm trim-caches 999G` call and 536,356 KiB afterward; `dumpsys diskstats` showed a 544 KiB gain. Media File Explorer was absent. Flutter built its APK, but Android again returned `Requested internal only, but not enough space` after 47.7 seconds, before `app.started`. No live session or named browser image was produced, so the sleep and recovery capture were not attempted. The required live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings were empty, and the run-owned emulator was shut down and absent from the final ADB inventory. No emulator data was erased or app uninstalled.

The #20262 cache-only retry at about 03:30 on 2026-12-15 measured 580,208 KiB free in Pixel_9 `/data` before one successful `pm trim-caches 999G` call and 589,192 KiB afterward, a gain of 8,984 KiB. Media File Explorer was absent. Flutter built the APK, but Android again rejected its streamed install with `Requested internal only, but not enough space` after 76.08 seconds, before `app.started`; a post-failure measurement showed 588,816 KiB free. No session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the run-owned emulator was shut down with no device, process or required port listener left. No AVD reset, app-data clear, uninstall or manual file deletion was performed. Evidence is under `tickets/20262/work/run-20261215-0326/`.

## Pixel_9 cache-only retry (2026-12-15 05:04 local)

The approved retry booted the existing Pixel_9 without wiping its data. `/data` had 586,576 KiB free out of 6,082,144 KiB before the single `adb -s emulator-5554 shell pm trim-caches 999G` call and 588,624 KiB afterward, a 2,048 KiB gain. `dumpsys diskstats` reported 586,376 KiB free before and 588,472 KiB afterward, a 2,096 KiB gain. The third-party package inventory showed only `de.xida.kiosklocker`; `pm path de.xida.folder_gallery` exited 1 with empty output, confirming Media File Explorer was absent.

The consumer launcher built the APK, but Android rejected its streamed install after 78.15 seconds with `Requested internal only, but not enough space`, before `app.started`. No live session was created, so the screens request, normal browser screenshot, selected-device sleep and recovery screenshot were not attempted. The required live-stop returned `stopped:false`. `stay_on_while_plugged_in` remained `15`, reverse mappings remained empty, and the attempt’s Pixel_9 was shut down with serial-scoped `adb emu kill`. The immediate post-kill inventory was taken while shutdown was completing; a follow-up found no ADB device, emulator/QEMU process or listener on ports 8767/8768. The unrelated `Pixel_9_Isolated` reservation was left untouched. No AVD reset, app-data clear, uninstall or manual file deletion was performed. The consumer checkout had no tracked changes. Evidence is under `tickets/20262/work/run-20261215-050457-retry1/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-15 07:30 local)

The approved run booted the existing Pixel_9 without wiping its data. `/data` had 581,236 KiB free out of 6,082,144 KiB before the single `adb -s emulator-5556 shell pm trim-caches 999G` call and 587,512 KiB afterward, a 6,276 KiB gain; `dumpsys diskstats` showed 581,236 KiB before and 587,656 KiB afterward, a 6,420 KiB gain. The successful third-party package inventory showed only `de.xida.kiosklocker`; `pm path de.xida.folder_gallery` exited 1 with empty output, confirming Media File Explorer was absent.

The consumer launcher built the APK, but Android rejected its streamed install after 89.11 seconds with `Requested internal only, but not enough space`, before `app.started`. A post-failure measurement showed 588,268 KiB free. No live session was created, so the screens request, normal browser image, selected-device sleep, and recovery image were not attempted. The required live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the run-owned Pixel_9 was shut down. Follow-up inventory showed only the unrelated Pixel_9_Demos device and process, with no listener on ports 8767/8768. The foreign Pixel_9_Isolated and Pixel_9_Demos reservations were left untouched. No AVD reset, app-data clear, uninstall, or manual file deletion was performed. Evidence is under `tickets/20262/work/run-20261215-0713-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-15 12:25 local)

The approved run booted the existing Pixel_9 without wiping its data. `/data` had 581,424 KiB free out of 6,082,144 KiB before the single successful `adb -s emulator-5556 shell pm trim-caches 999G` call and 587,852 KiB afterward, a 6,428 KiB gain; `dumpsys diskstats` showed 581,424 KiB before and 587,900 KiB afterward, a 6,476 KiB gain. The successful third-party package inventory again showed only `de.xida.kiosklocker`; Media File Explorer was absent.

The consumer launcher built the APK, but Android rejected its streamed install after 97.04 seconds with `Requested internal only, but not enough space`, before `app.started`. No live session was created, so the screens request, normal browser image, selected-device sleep and recovery image were not attempted. The required live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the run-owned Pixel_9 was shut down with serial-scoped `adb emu kill`. Follow-up checks found only the unrelated Pixel_9_Demos emulator, no Pixel_9 process and no listener on ports 8767/8768. Foreign reservations for Pixel_9_Isolated and Pixel_9_Demos were left untouched. No AVD reset, app-data clear, uninstall or manual file deletion was performed. Evidence is under `tickets/20262/work/run-20261215-1218-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-15 17:14 local)

The approved no-wipe Pixel_9 retry measured 592,452 KiB free in `/data` before one successful selected-device `pm trim-caches 999G` call and 590,516 KiB afterward; `dumpsys diskstats` changed from 591,108 KiB to 590,468 KiB. Media File Explorer was absent. Flutter built the APK, but its single live-start attempt failed after 160.84 seconds with `Requested internal only, but not enough space`, before `app.started`. The latest available `/data` readings were taken after trimming; a post-failure query was not collected before shutdown. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted.

The required live-stop returned `stopped:false`; `stay_on_while_plugged_in` remained `15` and reverse mappings remained empty. The run-owned Pixel_9 was shut down by serial. Final checks found only the unrelated Pixel_9_Demos device/process and no listener on ports 8767/8768. Foreign Pixel_9_Isolated and Pixel_9_Demos reservations were unchanged. No AVD reset, app-data clear, uninstall or manual deletion occurred. Evidence is under `tickets/20262/work/run-20261215-1709-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 03:02 local)

The no-wipe attempt booted Pixel_9 as `emulator-5556`. `/data` had 580,780 KiB free out of 6,082,144 KiB before the single successful selected-device `pm trim-caches 999G` call and 590,512 KiB afterward, a 9,732 KiB gain; `dumpsys diskstats` agreed. The successful third-party package inventory showed only `de.xida.kiosklocker`, so Media File Explorer was absent.

The consumer launcher built the APK, but Android rejected its streamed install after 91.09 seconds with `Requested internal only, but not enough space`, before `app.started`. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. The required live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the run-owned Pixel_9 was shut down by serial. Final ADB inventory showed only the pre-existing Pixel_9_Demos, with no listener on ports 8767/8768. Foreign Pixel_9_Isolated and Pixel_9_Demos reservations were left untouched. No AVD reset, app-data clear, uninstall or manual file deletion was performed. No post-failure storage query was collected; the post-trim readings are the latest available. Evidence is under `tickets/20262/work/run-20261216-0300-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 04:36 local)

The no-wipe run booted `Pixel_9` as `emulator-5556`. `/data` had 587,768 KiB free by `df` (587,500 KiB by `dumpsys diskstats`) before the single selected-device `pm trim-caches 999G` call; afterwards it had 588,964 KiB by `df` (+1,196 KiB) and 587,500 KiB by diskstats. The successful third-party package inventory showed only `de.xida.kiosklocker`, so Media File Explorer was absent.

Flutter resolved dependencies and built the APK, but Android rejected its streamed install with `Requested internal only, but not enough space` after 240.13 seconds, before `app.started`. No live session or named image was produced; screen listing, sleep and recovery capture were not attempted. The required live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and the run-owned Pixel_9 was shut down by serial. No listener remained on ports 8767/8768. A concurrent isolated capture using a separate consumer config and `MFE_Pixel_9_Isolated` AVD appeared during the attempt and was left untouched; its process tree and the foreign reservation were not this attempt's Pixel_9. A Gradle daemon remained with ownership unclear during that concurrent build, so it was not stopped. The latest storage measurements were post-trim; no post-failure query was collected. Detailed evidence is under `tickets/20262/work/run-20261216-0433-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 06:06 local)

The no-wipe run booted Pixel_9 as emulator-5558. The successful third-party package inventory contained only de.xida.kiosklocker, so Media File Explorer was absent. Before one successful selected-device pm trim-caches 999G call, df -k /data reported 580,016 KiB free and dumpsys diskstats reported 580,996 KiB; afterwards df reported 587,300 KiB (+7,284 KiB) and diskstats 587,284 KiB (+6,288 KiB).

The consumer launcher built app-debug.apk, but Flutter exited before app.started when Android rejected the streamed install with Requested internal only, but not enough space. No live session, screen listing, sleep recovery or named capture was produced. Live-stop returned stopped:false; stay-on remained 15, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found no Pixel_9 device or listener on ports 8767/8768. A pre-existing MFE_Pixel_Tablet_Isolated device from the initial inventory was absent in later inventories and was not targeted.

## Pixel_9 cache-only retry (2026-12-16 07:51 local)

The no-wipe run booted Pixel_9 as `emulator-5554`. `/data` had 581,772 KiB free by both `df -k /data` and `dumpsys diskstats` before one successful selected-device `pm trim-caches 999G` call; afterward both reported 591,352 KiB free (+9,580 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, so Media File Explorer was absent.

Flutter built `app-debug.apk`, but its streamed install failed after 105.07 seconds with `Requested internal only, but not enough space`, before `app.started`. The latest post-failure `/data` reading was 593,124 KiB free. No live session or named image was produced; screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found only the unrelated `MFE_Pixel_9_Isolated` emulator, with no listener on ports 8767/8768. Foreign reservations and devices were left untouched. No AVD reset, app-data clear, uninstall or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-0751-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 09:23 local)

The no-wipe retry booted Pixel_9 as `emulator-5554`. `/data` had 590,768 KiB free out of 6,082,144 KiB by `df` (590,296 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G` call; afterwards it had 590,064 KiB by `df` (-704 KiB) and 589,960 KiB by diskstats (-336 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent; `pm path de.xida.folder_gallery` exited 1 with empty output.

Flutter resolved dependencies and built the APK, but Android rejected its streamed install with `Requested internal only, but not enough space` after 96.63 seconds, before `app.started`. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Follow-up checks found only the unrelated `MFE_Pixel_9_Isolated` emulator, with no listener on ports 8767/8768. Foreign reservations and devices were left untouched. No AVD reset, app-data clear, uninstall or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-0918-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 11:16 local)

The no-wipe run booted Pixel_9 as `emulator-5554`. `/data` had 590,132 KiB free out of 6,082,144 KiB by `df` (590,104 KiB by `dumpsys diskstats`) before the single successful selected-device `pm trim-caches 999G` call; afterwards it had 591,876 KiB by `df` (+1,744 KiB) and 591,812 KiB by diskstats (+1,708 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but Android rejected its streamed install with `Requested internal only, but not enough space` after 81.42 seconds, before `app.started`; the latest post-failure `/data` reading was 590,492 KiB. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Follow-up checks found only the pre-existing `MFE_Pixel_9_Isolated` emulator, no Pixel_9 process and no listener on ports 8767/8768. Foreign reservations were untouched. No AVD reset, app-data clear, uninstall or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-1113-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 12:52 local)

The no-wipe retry booted Pixel_9 as `emulator-5558`. `/data` had 575,780 KiB free out of 6,082,144 KiB by `df` (575,812 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G` call; afterwards it had 584,896 KiB by `df` and diskstats, gains of 9,116 KiB and 9,084 KiB. The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

The consumer launcher built the APK, but Android rejected its streamed install after 111.16 seconds with `Requested internal only, but not enough space`, before `app.started`. No live session or named image was produced; screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found no Pixel_9 device, attempt-owned emulator or listener on ports 8767/8768; pre-existing isolated emulators and foreign reservations were left untouched. The post-trim readings were the latest available; no post-failure storage query was collected. No AVD reset, app-data clear, uninstall or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-1252-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 14:25 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 582,524 KiB free out of 6,082,144 KiB by both `df` and `dumpsys diskstats` before one successful selected-device `pm trim-caches 999G`; afterwards both reported 591,624 KiB (+9,100 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but Android rejected its streamed install after 122.13 seconds with `Requested internal only, but not enough space`, before `app.started`; the latest post-failure `/data` reading was 591,608 KiB. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. A follow-up check found only the two pre-existing unrelated emulators and no listener on ports 8767/8768. The initial PowerShell process timestamp conversion failed before any guest command; the same exactly identified Pixel_9 process was resumed after correcting the parser. No wipe, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-1410-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 15:39 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `df -k /data` reported 589,004 KiB free out of 6,082,144 KiB before one successful selected-device `pm trim-caches 999G`; afterwards it reported 586,596 KiB free (-2,408 KiB). `dumpsys diskstats` changed from 588,604 KiB to 586,464 KiB free (-2,140 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

The consumer launcher built `app-debug.apk`, but Android rejected the streamed install after 112.28 seconds with `Requested internal only, but not enough space`, before `app.started`; the latest post-failure `/data` reading was 591,044 KiB. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found no Pixel_9 process or listener on ports 8767/8768; the two pre-existing isolated emulators and foreign reservations were left untouched. No AVD reset, app-data clear, uninstall or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-153728-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 17:09 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 579,828 KiB free by both `df -k /data` and `dumpsys diskstats` before one successful selected-device `pm trim-caches 999G` call; afterwards both reported 589,868 KiB (+10,040 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but Android rejected its streamed install after 100.18 seconds with `Requested internal only, but not enough space`, before `app.started`; post-failure `/data` had 591,040 KiB available. No live session or named image was produced. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found no Pixel_9 device or process and no listener on ports 8767/8768; the two unrelated online AVDs and foreign reservations were left untouched. No reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-170823-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 18:54 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 589,392 KiB free out of 6,082,144 KiB by `df` (589,388 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G`; afterwards it had 590,716 KiB by `df` (+1,324 KiB) and 590,692 KiB by diskstats (+1,304 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but Android rejected its streamed install after 76.81 seconds with `Requested internal only, but not enough space`, before `app.started`; post-failure `/data` had 589,920 KiB available. No live session or named image was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. A follow-up check found no Pixel_9 process or device, no listener on ports 8767/8768, and only the two pre-existing unrelated emulators. Foreign reservations were left untouched; no reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-184635-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 20:36 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 587,636 KiB free out of 6,082,144 KiB by `df` (587,600 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G`; afterwards it had 587,776 KiB by `df` (+140 KiB) and 587,752 KiB by diskstats (+152 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but the streamed install exited with ADB code 1 after 75.11 seconds, before `app.started`; the returned output did not include a specific Android storage error. No live session or named image was produced. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final checks found only the two pre-existing unrelated emulators and no listener on ports 8767/8768. Foreign reservations were left untouched; no reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-2026-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-16 23:25 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 586,972 KiB free out of 6,082,144 KiB by `df` (586,924 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G`; afterwards it had 588,568 KiB by `df` (+1,596 KiB) and 588,516 KiB by diskstats (+1,592 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but streamed install exited with ADB code 1 after 114.19 seconds, before `app.started`; the returned output did not include a specific Android storage error. The latest post-failure `/data` reading was 589,328 KiB. No live session or named image was produced. Live-stop and serial-scoped shutdown completed; stay-on remained `15`, reverse mappings remained empty, and final ADB inventory showed only the two pre-existing unrelated emulators. No listener remained on ports 8767/8768. Foreign reservations were left untouched; no reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261216-2325-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-17 02:06 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 587,512 KiB free out of 6,082,144 KiB by `df` (587,600 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G`; afterwards `df` reported 587,616 KiB (+104 KiB) and diskstats reported 587,600 KiB. The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but Android rejected its streamed install after 127.78 seconds with `Requested internal only, but not enough space`, before `app.started`. The emulator disconnected before a post-failure storage reading. No live session or named image was produced; screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on was `15` before and after, and reverse mappings remained empty. The run-owned emulator was already offline during cleanup verification; final ADB inventory showed only the two pre-existing unrelated devices. Foreign reservations were left untouched. No reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261217-020642-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-17 03:29 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 587,624 KiB free out of 6,082,144 KiB by `df` (587,120 KiB by `dumpsys diskstats`) before one successful selected-device `pm trim-caches 999G`; afterwards it had 583,880 KiB by `df` (-3,744 KiB) and 583,844 KiB by diskstats (-3,276 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but streamed install failed after 110.34 seconds with `Requested internal only, but not enough space`, before `app.started`; post-failure `/data` had 590,260 KiB available. No live session or named image was produced; screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings remained empty, and serial-scoped shutdown succeeded. Final ADB inventory showed only the two pre-existing unrelated emulators; no Pixel_9 process or listener on ports 8767/8768 remained. Foreign reservations were untouched. No reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261217-0329-codex/`; no PNG was produced.

## Pixel_9 cache-only retry (2026-12-17 04:38 local)

The no-wipe attempt booted Pixel_9 as `emulator-5558`. `/data` had 588,484 KiB free out of 6,082,144 KiB before one successful selected-device `pm trim-caches 999G`; afterwards it had 589,844 KiB free (+1,360 KiB). The successful third-party package inventory showed only `de.xida.kiosklocker`, confirming Media File Explorer was absent.

Flutter built `app-debug.apk`, but streamed installation failed after 119.64 seconds with `Requested internal only, but not enough space`, before `app.started`; the latest `/data` reading was 588,460 KiB available. No live session or named screenshot was produced, so screen listing, sleep and recovery capture were not attempted. Live-stop returned `stopped:false`; stay-on remained `15`, reverse mappings were empty, and the run-owned Pixel_9 was shut down by serial. No reset, uninstall, app-data clear or manual file deletion occurred. Evidence is under `tickets/20262/work/run-20261217-0438-codex/`; no PNG was produced.

## #20433 16 GiB phone capture preflight (2026-12-18)

The configured phone still selects `Pixel_9_Capture_16G`, and the AVD pointer resolves to the expected host directory. Preflight found `PlayStore.enabled=no` in its `config.ini`, despite the approved plan requiring the Android 36 Google Play AVD. The image path is `google_apis_playstore`, and the 16 GiB partition and Pixel 9 display settings remain present. No emulator was launched and the pre-existing `emulator-5554` was left untouched. No capture was attempted. See `tickets/20433/work/run-20261218-0729-codex/capture-summary.md`.

## #20433 16 GiB phone capture attempt (2026-12-18)

The approved phone selection and dedicated Android 36 Google Play AVD passed preflight, and Media File Explorer connected on `emulator-5556`; `/data` had 11,372,348 KiB available. The named normal browser shot showed a retained demo folder rather than Storage roots. After verified sleep, the named recovery request returned success and showed the same three demo files: the retained normal and recovered PNGs are byte-identical (SHA-256 `D7A922A9337A810A554CD4AC49A82A9298ED7FD562DCA95C76BFA7B43A31B754`), so the recovered image was not black. Live-stop returned `stopped:true`, stay-on remained `15`, reverse mappings were empty, and only the attempt-owned emulator was shut down. No successful image was attached. Detailed evidence is in `tickets/20433/work/run-20261218-1014-codex/`.

## #20820 Media File Explorer capture investigation (2026-12-18)

The prior named `browser` target could retain its current folder because selecting an already active Browser 1 tab returns without navigating to Storage. App commit `5f37967bb5c236acc91eba6f0e0998f0327177a6` now opens the Storage root deterministically, but the available evidence does not explain why the earlier `live_long_grid` folder listed no files. See [Media File Explorer capture findings](MEDIA_FILE_EXPLORER_CAPTURE_FINDINGS.md) for evidence limits and a safe next step: review a fresh #20433 plan before one capture lifecycle using the committed app fix. No capture retry or further device/app changes were performed here.
