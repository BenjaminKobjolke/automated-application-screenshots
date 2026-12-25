# Config File

Each target application is described by one JSON file. It can live in this repo's `config/` (default: `config/keyboard-layout-watcher.json`) or in the target app's own repo next to a runner script (FastCalculator keeps `calculator/tools/create_media/fastcalculator.json` beside `create_demos.bat`). Select it with `--config` (see [COMMAND_LINE_ARGUMENTS.md](COMMAND_LINE_ARGUMENTS.md)).

A config can define either or both modes:

- **Language screenshots** — requires the `languages` section (plus the dropdown keys below).
- **Demo recordings** — requires the `demos` + `launch` sections (see [AUTOMATION_INTERFACE.md](AUTOMATION_INTERFACE.md) for the app-side contract).
- **Live Flutter sessions** — requires a `live` section (see [LIVE.md](LIVE.md)); it can be used alongside `network` and `demos`.

Web targets use a `web` section instead of desktop window settings. A plain run captures its configured pages; web demos use the browser and WebSocket contract in [WEB.md](WEB.md). The `demos` array requires exactly one of `launch`, `network`, or `web`. A web-only config may omit `demos` when it only captures pages. `process_name` and `title_substring` are not required for web targets.

Optional `demo_subdir` selects the folder inside `output_dir` for recording and composing demos.
It defaults to `demos`. GoRabbits uses `android`, producing `output/android/<demo-name>/`.
Explicit output overrides change the root and retain the configured subfolder.

Always required: `output_dir`. `process_name` and `title_substring` are required in language mode and launch (demo) mode; network mode has no window to find. A missing file, invalid JSON, or missing required key aborts with a clear error message.

## Example: language screenshots

```json
{
  "process_name": "KeyboardLayoutWatcher.exe",
  "title_substring": "Keyboard Layout Watcher",
  "dropdown_relative_pos": [175, 248],
  "output_dir": "screenshots",
  "screenshot_filename": "screenshot.png",
  "delay_after_change": 0.3,
  "languages": {
    "de": "Deutsch",
    "en": "English"
  }
}
```

## Example: demo recordings

```json
{
  "process_name": "python.exe",
  "title_substring": "FastCalculator",
  "output_dir": "output",
  "texts_dir": "texts",
  "launch": {
    "command": ["uv", "run", "python", "main.py",
                "--automation-demo", "{demo_id}",
                "--automation-demo-port", "{port}",
                "--automation-demo-width", "{width}",
                "--automation-demo-height", "{height}"],
    "cwd": "../.."
  },
  "demos": [
    {
      "id": 1,
      "name": "basic-math",
      "fps": 10,
      "formats": ["gif", "mp4"],
      "width": 640,
      "height": 420,
      "app_settings": { "editor/font_point_size": 18 },
      "languages": ["en", "de"]
    }
  ]
}
```

## Example: web pages and demos

The shipped [AX Suite example](../config/ax-suite.example.json) shows a complete web config. Copy it to `config/ax-suite.local.json`, set `web.login_header.value`, and keep the local copy private. The `.gitignore` rule excludes `config/*.local.json` because these files may contain login secrets.

```json
{
  "output_dir": "../screenshots/ax-suite",
  "web": {
    "base_url": "https://localhost/ax-suite-contest",
    "login_header": {"name": "X-Agent-Login", "value": "PASTE-VIEWER-API-KEY-HERE"},
    "viewport": {"width": 1280, "height": 800},
    "headless": true,
    "channel": "msedge",
    "ignore_https_errors": true,
    "languages": ["de"],
    "pages": [{"name": "overview", "path": "/admin/overview"}]
  },
  "demos": [
    {"id": 1, "name": "overview", "path": "/admin/overview", "formats": ["gif", "mp4"]}
  ]
}
```

### `web` (object, web target)

- `base_url` (required): HTTP or HTTPS URL with a host. The trailing slash is removed; paths and query parameters may be included.
- `login_header` (optional): `name` and `value`, both non-empty strings. The value is sent only to the configured application origin and is hidden from settings representations and logs. Store real credentials only in an ignored local config.
- `viewport` (default `1280` × `800`): positive integer `width` and `height`.
- `mobile_viewport` (default `390` × `844`): optional positive integer `width` and `height`, used only with `--device mobile`.
- `headless` (default `true`): show the browser window when false.
- `channel` (default `"msedge"`): Playwright browser channel. Use `"chromium"` to use Playwright's downloaded Chromium.
- `ignore_https_errors` (default `false`): accept self-signed HTTPS certificates when true.
- `color_scheme` (optional, `"light"` or `"dark"`): emulate the selected `prefers-color-scheme` value; unset by default.
- `languages` (optional list): capture every configured page once per language, setting the browser locale and `Accept-Language`.
- `pages` (optional list): named pages with unique non-empty `name` values and paths beginning with `/`. Each page may set `wait_until` to Playwright's `commit`, `domcontentloaded`, `load`, or `networkidle` navigation condition; it defaults to `networkidle` to preserve existing behavior. Use `domcontentloaded` for a page that opens a media file such as an MP4 directly. Set `wait_for_video_frame` (optional boolean, default `false`) to wait for a decoded video frame before capture. When the path has a `#t=` media-fragment start time, the wait seeks there if the browser has not; the page fails after 30 seconds if that frame is not shown. Set `delay_before_capture` (optional number of seconds, default `0`, decimals allowed) to pause after `wait_until` is met, for example `3` for animated charts; it must be finite and not negative. The pause comes before `#id` positioning and the `wait_for_video_frame` check, applies to that page only (once per language), and works the same with `--device mobile` and `--full-page`. It is separate from [`delay_after_change`](#delay_after_change-number-language-mode), which applies to language mode only. See the [animated chart example](WEB.md#pages-with-animations). A plain run saves viewport PNGs below `pages/` (and a language subfolder when configured); mobile captures use a separate `pages/mobile/` folder.

Web browser setup and the AX Suite walkthrough are in [WEB.md](WEB.md).

## Values

### `process_name` (string)

Executable name of the target application, e.g. `"KeyboardLayoutWatcher.exe"`. In language mode the tool finds the application window by this process name. (In demo mode the window comes from the `hwnd` the app reports over the socket — no searching.)

### `title_substring` (string)

Fallback window search for language mode: if no window is found by `process_name`, the tool searches for a visible window whose title contains this substring.

### `dropdown_relative_pos` (array of two integers, language mode)

`[x, y]` pixel position of the language dropdown, relative to the top-left corner of the application window. The tool clicks this position to focus the dropdown before cycling through languages. Adjust when the target app's layout changes or when targeting a different application.

### `output_dir` (string)

Output root. Language mode: `<output_dir>/<language-code>/<screenshot_filename>` (overridable with `--output`). Demo mode: `<output_dir>/demos/<demo-name>/` receives `demo.gif`, `demo.mp4`, and the stills; a demo with `languages` writes to `<output_dir>/demos/<demo-name>/<lang>/` instead, once per language. Compose steps write their artifacts here too, at the path each step's `output` gives.

A **relative** path resolves against the folder holding the config file, not the current working directory — a config committed next to the app it records stays portable, and no config needs an absolute `D:/...` path.

### `pause_fancyzones` (boolean, default `true`, demo mode)

Pause PowerToys FancyZones during demo recordings so it cannot move or resize
the target window. Set it to `false` to opt out, for example for phone
recordings. The tool restores FancyZones afterward; the caller's batch file
needs no changes. See [Recording environment](RECORDING_ENVIRONMENT.md#a-window-nobody-else-resizes).

### `scale_to_window_size` (boolean, default `false`, demo mode, launch only)

Set this at the top level to make it the default for every demo, or override it
per demo. See the [`demos` setting](#demos-array) for its effect on stills and
video frames.

### `min_capture_size` (object, default none, demo mode, launch only)

Set a saved-image size floor with `{"width": 1280, "height": 768}`. It can be
set at the top level for every demo, overridden per demo, or set to `null` on a
demo to disable an inherited default. See the [`demos` setting](#demos-array)
for how it is checked.

### `screenshot_filename` (string, language mode)

Filename of the screenshot saved inside each language subfolder, e.g. `"screenshot.png"`.

### `delay_after_change` (number, language mode)

Seconds to wait after each language switch before capturing, so the UI can finish redrawing. Increase for slow applications. Can be overridden per run with `--delay`.

### `launch` (object, demo mode)

How to start the target application.

- `command` (array of strings) — the argv to run. Placeholders `{demo_id}`, `{port}`, `{width}`, `{height}` are substituted per argument. `{width}`/`{height}` require the demo to define `width`/`height`.
- `cwd` (string, optional) — working directory for the command; relative paths resolve against the tool's current working directory.
- `env` (object, optional) — extra environment variables for the child process. Values expand `{temp}`, `{demo_id}`, `{name}` and `{lang}`, so `{"APP_PROFILE": "{temp}/myapp-demo-profile"}` points the app at a throwaway profile without a wrapper script.
- `inherit_env` (boolean, default `false`) — keep the tool's own environment. By default the tool **removes its own virtualenv** from the child's `PATH`: it runs under `uv`, whose venv is first on `PATH` and holds none of the recorded app's dependencies, so an app launched through a plain `python` would otherwise fail to import itself.
- `minimize_all` (boolean, default `true`) — clear the desktop before the app starts. Capture reads screen *pixels* at the window's rect, so anything drawn over it is burned into every frame — including the console the tool itself spawns — and a semi-transparent window shows whatever is behind it. See [RECORDING_ENVIRONMENT.md](RECORDING_ENVIRONMENT.md).

### `network` (object, demo mode)

Alternative to `launch` for apps without a desktop window (mobile Flutter apps, see [AUTOMATION_INTERFACE.md](AUTOMATION_INTERFACE.md) section 7). The tool listens on `port` (all interfaces), the app on the phone connects, records its own video and captures stills in-app. `demos` needs exactly one of `launch`, `network`, or `web`.

- `port` (integer) — TCP port to listen on, e.g. `8765`.

In network mode `fps` only drives the GIF derived from the uploaded mp4 (the device encoder decides the video frame rate), `width`/`height`/`crop` are unused, and two extra demo keys apply: `pixel_ratio` and `steps` (below). Example: `config/example-network.json`.

### `web` demo mode

Use `"web": { ... }` instead of `launch` or `network` for browser targets. A demo's optional `path` (default `"/"`) must start with `/` and is appended to `web.base_url`; existing query parameters are preserved. `width` and `height`, when supplied, must be supplied together and override the web viewport. Demo `languages`, `app_settings`, `steps`, `verify`, `group`, and captions retain their existing meaning. See [WEB.md](WEB.md) for the connector protocol and video behavior.

### `live` (object, optional)

Settings for `screenshot-tool --live`, which starts a Flutter app once and accepts JSON-lines commands until stopped. The full protocol and setup are in [LIVE.md](LIVE.md). The example `config/example-network.json` includes a live section.

- `target` (required): `windows`, `android_emulator` or `ios_simulator` (macOS); `--target` can override it for one run.
- `simulator` (string, required for `ios_simulator`): the exact UDID or the exact, unique name of the iOS Simulator to use. `booted`, partial names and duplicate names are refused, so the tool never drives a developer's own simulator by accident.
- `avd` (string, Android): default AVD name. When set, only a running emulator with this exact AVD name is reused; otherwise the named AVD is started. A reused emulator is checked with `pm path android`; if it takes 10 seconds or more, the tool shuts it down and starts it fresh, even if another live session might be using it. The restarted emulator is owned by this session and stopped by `--live-stop`; if shutdown does not finish within 30 seconds, startup reports the emulator and measured time with recovery instructions.
- `devices` (object, optional, Android): map short names to AVD names, for selection with `--live-device`, e.g. `{"phone": "Pixel_9", "tablet": "Pixel_Tablet"}`.
- `headless` (boolean, default `false`): start a new emulator without a window.
- `gpu` (string, optional): emulator graphics mode: `auto`, `host`, `swiftshader_indirect`, `angle_indirect`, or `guest`. When omitted, the emulator uses its default mode.
- `port` (integer): TCP port used by the app to connect. The tool derives `AUTOMATION_HOST` as `127.0.0.1` for every target (the simulator shares the Mac's loopback). Android uses `adb reverse tcp:<port> tcp:<port>` for the automation connection and removes the reverse when the session stops, so that link remains available in airplane mode.
- `flutter` (non-empty string array, default `["flutter"]`): command prefix, such as `["fvm", "flutter"]`.
- `run_args` (string array, optional): extra arguments appended to `flutter run`.
- `project_dir` (string, default `"."`): Flutter project root, resolved relative to the config file.
- `app_settings` (object, optional): settings passed in the connector's `reset` command, and on `ios_simulator` also with every `navigate`, because the connector prepares the session again on each navigation.
- `start_timeout` (positive number of seconds, default `600`): budget for Flutter build, app launch, and connection.

### `texts_dir` (string, demo mode, optional)

Folder with one demo-text JSON file per language, named `<lang>.json` (like an app's `locales/` folder), resolved against the current working directory. On a language run the tool passes `<texts_dir>/<lang>.json` to the app as `--automation-demo-texts <path>`; the app fills `{placeholder}`s in its demo scripts from it (connector: `localize_script`, requires connector >= 0.4.0). A missing file fails that run with a clear error. Ignored for runs without a language.

Example `texts/de.json`:

```json
{ "price": "preis" }
```

### `demos` (array, demo mode)

One entry per recordable demo:

- `id` (integer) — passed to the app as `--automation-demo <id>`; selects which app-side demo script runs. **Need not be unique** — several entries may share an `id` to record the same app-side demo at different sizes/settings (see [Variants](#variants-of-one-demo-eg-landscape--portrait)). `--demo all` records every entry; `--demo <id>` records every entry with that id.
- `path` (string, web mode, default `"/"`) — application-relative URL path where this demo starts, such as `"/admin/overview"`.
- `name` (string) — output subfolder name. Must be distinct per entry (it, not `id`, keys the output folder), so same-`id` variants need different names.
- `fps` (integer, default 10) — capture frame rate; ~10 is the realistic ceiling.
- `formats` (array of `"gif"`/`"mp4"`/`"png"`, default `["gif"]`) — exports to produce. `"png"` means stills only; in network mode it also tells the app not to screen-record (no consent prompt on the phone).
- `pixel_ratio` (number, default `1.0`, network mode) — device pixel ratio for in-app stills; `1.0` = logical pixels, `2.0` = twice the size.
- `steps` (array of objects, network mode, optional) — demo steps sent to the app verbatim instead of a demo registered in the app: `{"type": "tap", "key": "settings_button"}`, `{"type": "type_text", "text": "{price}", "char_delay_ms": 60}`, `{"type": "pause", "seconds": 1}`, `{"type": "screenshot", "name": "settings"}`, `{"type": "custom", "name": "back"}`. Each entry needs a string `type`.
  **Launch mode** hands the same array to the app as a JSON file, `--automation-demo-steps <path>` (deleted after the run), so a scene needs no demo registered in the app. The step vocabulary is the app connector's: the Python connector takes `type_text`, `pause`, `screenshot` and `press_key` (`{"type": "press_key", "chord": "Backspace"}`), and any step may carry `"at": <seconds>` to wait until that time after `demo_started` (see its `docs/WRITING_DEMOS.md`). The demo `id` is still passed and need not be registered in the app.
- `recorder` (`"frames"` or `"ffmpeg"`, default `"frames"`, launch mode) — how the video is recorded. `"frames"` keeps every captured frame in memory and exports GIF/MP4 afterwards: right for short clips at ~10 fps. `"ffmpeg"` pipes the window's frames into ffmpeg and writes `demo.mp4` (H.264, constant `fps`) while the demo runs, so a long take at `"fps": 30` costs no memory and plays at true speed. Its frames are the window's **client area**, painted by the app itself on request (plain `PrintWindow`): the take needs no visible screen, so it records while Windows is locked or the window is covered, and no other window or notification can get into the picture. Not in the picture: the title bar, the mouse pointer, and popups or dialogs (separate windows). It needs `"mp4"` in `formats` and no `"gif"`, and does not support `crop`, `scale_to_window_size` or `min_capture_size`; an odd width or height loses one pixel. A failed take leaves the previous `demo.mp4` in place. Stills requested by the app are still saved. The 60 s no-event watchdog applies: a scene with a longer silent stretch needs a `screenshot` step at least every 45 s.
- `audio` (string, optional, needs `"recorder": "ffmpeg"`) — a narration file muxed into `demo.mp4` (AAC), relative to the config file. The recording ends with the demo, not with the audio: let the steps run as long as the narration (a last step with `"at"` at its length). The app's step clock starts at `demo_started`, the recording a moment later; the tool logs that lead (`ffmpeg recording starts 0.42s after demo_started`) so `at` cues can be shifted by it.
- `width` / `height` (integers, optional) — window size the app must adopt. Recordings contain physical pixels: on a 150 % scaled display, 640×420 records as 960×630. The tool moves the window into the monitor's work area before recording, so the taskbar never appears in the capture — unless the window (in physical pixels) is larger than the work area itself; then the tool logs a warning and the fix is a smaller `width`/`height`.
- `scale_to_window_size` (boolean, default `false`, launch mode) — may be set at the top level as the default for every demo and overridden per demo. When on, every still (uploaded by the app, captured by the tool, or taken from the recording) and every video frame before GIF/MP4 export is shrunk, keeping its aspect ratio, to fit inside `width` × `height` after `crop`; it never upscales and requires both dimensions. Network and web demos ignore it. For example, on a 200 % display a 1920×1080 window records as 3840×2160; this setting writes 1920×1080 images instead.
- `min_capture_size` (object, launch mode) — minimum saved size as positive integer `width` and `height`, for example `{"width": 1280, "height": 768}`. A top-level value defaults every demo; a demo can override it or set `null` to disable it. The tool checks every saved still and exported video frame after `crop` and `scale_to_window_size`, in physical pixels like the saved image (on a 150 % display, a 1280×768 window saves as 1920×1152). A short capture is kept for diagnosis, logged with its actual and required dimensions, and makes the demo fail; the tool does not resize or upscale it. The minimum cannot exceed a scaled output size and is rejected in network and web configs. Small demo variants leave it unset.
- `app_settings` (object, optional) — opaque app-specific settings. The tool writes them to a temp JSON file and passes it as a single `--automation-demo-settings <path>` (deleted after the run). The key dialect is the app's own (FastCalculator: QSettings keys). Anything the app reads **at startup** can go here — e.g. a full color theme is just the set of keys the app loads on launch, so a themed demo is fully reproducible from the config, no runtime commands needed.
- `crop` (object, optional) — pixels removed from each captured frame: `{"top", "right", "bottom", "left"}` (any subset, default 0). The tool already captures the window's real visible bounds (`DwmGetWindowAttribute` extended frame bounds) clamped to the monitor work area, so the invisible resize border and the taskbar never appear; use `crop` only for residual trimming (e.g. a rounded-corner pixel or a themed 1px edge). Applied in physical pixels, identically to every frame. MP4 export pads an odd resulting side by 1px (x264 needs even dimensions).
- `group` (string, optional) — which compose step this demo feeds, e.g. `"tour"` or `"feature"`. A compose step with the same `group` picks up every demo in it, in `id` order. This replaces matching on a name prefix, which no config could state and every post-processing script had to re-implement.
- `caption` (string, optional) — the title a `tour` compose step burns over this chapter.
- `captions` (object, optional) — per-language wording, `{"de": "Zwei Fenster"}`. A language with no entry falls back to `caption`.
- `subtitles` (array of objects, optional) — lines a `tour` compose step shows at set moments inside this chapter, in the same place and style as the title: `[{"at": 18.5, "text": "Type to filter"}, {"at": 24, "text": "Sort by size", "seconds": 3}]`. `at` is seconds from the start of this chapter's clip (measure it in the recording; typed text takes longer than the script's pauses add up to). `seconds` is how long the line stays up and defaults to the tour's `caption_seconds`. A subtitle that starts after its clip ends fails the build. Subtitles are not checked for overlap: keep `at` past `caption_seconds`, and leave room between two of them. One wording for all languages.
- `verify` (array, optional) — side effects that prove the demo actually landed, checked after it ends. A demo can play to the end, report every event and still have missed — a dialog stole a keystroke, a viewer never took focus. Two forms, both expanding `{temp}`/`{demo_id}`/`{name}`/`{lang}`:
  - `{"exists": "{temp}/myapp/out.txt"}`
  - `{"contains": {"file": "{temp}/myapp/Settings.json", "text": "video_viewer_volume"}}`

  A failed check fails the run, so a silently broken demo stops being something you find months later in the video.
- `languages` (array of strings, optional) — record the demo once per language code. Each run passes `--automation-demo-language <lang>` to the app (which must set its UI language accordingly; requires connector >= 0.3.0) and writes to the `<lang>/` subfolder. Omitted or empty: one run, no language subfolder. `--demo <id>` always runs all of a demo's languages. Note: this per-demo key is unrelated to the top-level `languages` object of language mode.

### `languages` (object, language mode)

Map of language code → exact display name as it appears in the application's dropdown, e.g. `"de": "Deutsch"`.

- The display name is used to read back which language is currently selected (via UI Automation); it must match the dropdown entry exactly (a case-insensitive fallback exists).
- The code is used as the output subfolder name.
- Languages are iterated in alphabetical order of the codes, which must match the order of entries in the application's dropdown.

## `compose` (array, optional)

What to build **out of** the recordings once they exist. Recording produces
intermediates — one clip per chapter, one still per theme; composing produces
the artifacts a README actually shows. Run it with `--compose`, or
`--demo all --compose` to record and build in one go.

```json
"compose": [
  {"type": "tour",       "group": "tour",    "output": "tour/feature-tour.mp4",
   "width": 1280, "caption_seconds": 5,
   "intro": {"title": "fman", "subtitle": "keyboard-first file manager"},
   "outro": {"title": "github.com/you/fman"}},

  {"type": "stills_gif", "demo": "themes",   "output": "themes/themes.gif",
   "hold": 2.0, "width": 960},

  {"type": "mp4_gif",    "group": "feature", "output": "features/{name}.gif",
   "fps": 5, "width": 800, "colors": 64, "max_size": "2MB", "fit": ["colors", "fps"]}
]
```

Every step needs `type`, `output`, and **exactly one** of `group` (every demo in
that group) or `demo` (one demo by name). `output` is relative to `output_dir`
and may contain `{name}` (the demo) and `{lang}`. A step whose group or demo
matches nothing fails at config load, not silently at build time.

### `type: "tour"`

Joins a group's chapters into one MP4, each with its caption over the first
seconds, optionally between title cards. Rendered with **Remotion**, so this is
the one step that needs Node.js 18+ and `npm install` in `composer/` — recording
and both GIF steps are pure Python. Chapters are joined in `id` order.

| Option | Default | Meaning |
|---|---|---|
| `width` | 1280 | Composition width; height follows the recorded aspect ratio |
| `fps` | 30 | Composition frame rate |
| `caption_seconds` | 5 | How long each chapter's title stays up |
| `crf` | 18 | Quality of the render itself |
| `intro` / `outro` | none | `{"title": ..., "subtitle": ...}` title cards |

### `type: "stills_gif"`

Turns a demo's PNG stills into a looping slideshow. The stills **are** the list:
they are discovered by name order, so a new theme (or locale, or plugin) reaches
the GIF by being recorded, with no config edit. Give the demo `"formats": []` if
the video is not wanted.

| Option | Default | Meaning |
|---|---|---|
| `hold` | 2.0 | Seconds each still is on screen |
| `width` | 960 | Output width |
| `colors` | 256 | Palette size |

### `type: "mp4_gif"`

Re-encodes recorded clips as GIFs — what a README needs when the image has to
sit next to a paragraph (see [PUBLISHING.md](PUBLISHING.md)). With `group`, one
GIF per demo, so `output` wants `{name}`.

| Option | Default | Meaning |
|---|---|---|
| `fps` | 5 | Frames per second |
| `width` | 800 | Output width |
| `colors` | 64 | Palette size |

### Size budgets

Any step may state how big its artifact is allowed to be, and which settings the
tool may trade away to get there.

```json
{"type": "mp4_gif", "group": "feature", "output": "features/{name}.gif",
 "width": 800, "fps": 5, "colors": 64,
 "max_size": "2MB", "fit": ["colors", "fps"]}
```

- `max_size` — `"2MB"`, `"1.5MB"`, `"500KB"`, or plain bytes.
- `fit` — the knobs the search may move, **in the order it should spend them**.
  Anything not listed is a constraint: in the example `width` stays at 800 no
  matter what. Defaults per type: `tour` `["crf", "width", "fps"]`, `stills_gif`
  `["colors", "width"]`, `mp4_gif` `["colors", "fps", "width"]`. `"fit": []`
  means *check the budget and warn, change nothing*.
- `on_miss` — `"warn"` (default) keeps the closest attempt and logs what it
  tried; `"error"` fails the build instead.

At most **three** encodes run. The first uses exactly the settings you wrote, so
a step that already fits costs nothing extra; if it overshoots, the knobs step
down far enough to cover the overshoot in one jump rather than one rung at a
time. What is kept is the **largest attempt that fits** — the best quality under
the budget — or the smallest one if nothing fits. Every attempt logs its
settings and size, so you can read the search and hard-code the winner if you
prefer a fixed answer.

A `tour` never searches: its budget is arithmetic on the duration, so one
bitrate-targeted ffmpeg pass hits it. The Remotion render happens **once** —
iterating headless Chrome would cost more than the whole rest of the pipeline.

## Variants of one demo (e.g. landscape + portrait)

To record the **same** demo at more than one size or with different display
settings, add multiple `demos[]` entries that share the same `id` (the app-side
script) but have distinct `name`s and their own `width`/`height`/`app_settings`.
`--demo all` records them all; each writes to its own `<name>/` folder.
Set `min_capture_size` only on variants that need a size floor; intentionally
small variants can leave it unset.

```json
"demos": [
  { "id": 1, "name": "basic-math",          "width": 640, "height": 420,
    "app_settings": { "editor/font_point_size": 32, "window/margin": 20 } },
  { "id": 1, "name": "basic-math-portrait", "width": 460, "height": 640,
    "app_settings": { "editor/font_point_size": 28, "window/margin": 30 } }
]
```

**What lives where** — the boundary that decides config-only vs. app change:

| Vary this per variant | Where |
|---|---|
| size, `fps`, `formats`, font, margins, theme, `languages` | the config (JSON) — no app change |
| the typed content / steps | the app-side demo script, keyed by `id` |

Two entries with the same `id` always play the **same** steps. If a variant needs
**different content** (e.g. more lines to fill a taller portrait window), give it a
**new `id`** and add a matching demo script in the app — content cannot be changed
from the config alone.

(Same-`id` entries share the temp file `demo-<id>-settings.json`, but runs are
sequential, so there is no collision.)

## Adding a new application (language screenshots)

1. Copy `config/keyboard-layout-watcher.json` to `config/your-app.json`.
2. Set `process_name` and `title_substring` for the target app.
3. Determine the dropdown position relative to the window's top-left corner and set `dropdown_relative_pos`.
4. Fill `languages` with the codes and exact dropdown display names, in the dropdown's (alphabetical) order.
5. Run: `uv run screenshot-tool --config config/your-app.json`

## Adding a new application (demo recordings)

1. Make the app implement the automation contract — Python apps use the [automated-screenshot-connector](https://github.com/BenjaminKobjolke/automated-application-screenshots-python-connector) library; the full contract is in [AUTOMATION_INTERFACE.md](AUTOMATION_INTERFACE.md).
2. Write a config with `launch` + `demos` (see the FastCalculator example above), ideally in the app's repo next to a runner `.bat`.
3. Copy [`templates/create_demos.bat`](../templates/create_demos.bat) next to that config and point its `CONFIG` at it — that is the runner every app ends up writing anyway: one demo or all (`create_demos.bat 1`), the tool found as a sibling checkout or via `SCREENSHOT_TOOL_DIR`, and a readable error instead of a uv stack trace when it is neither.
4. Run: `tools\create_media\create_demos.bat` (or `uv run --project <tool-dir> screenshot-tool --config path/to/your-app.json --demo all`)
