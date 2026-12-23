# Automation Interface — make your app demo-recordable

Any desktop app can be recorded by this tool as an animated demo (GIF/MP4 plus
PNG stills). The app implements a small contract: a namespaced set of CLI
arguments (one required, six optional) and three JSON events over a localhost
socket. FastCalculator
(`D:\GIT\BenjaminKobjolke\calculator`) is the working reference implementation.

## 1. CLI arguments your app must accept

Namespaced so they never clash with your app's own arguments:

```
--automation-demo <id>            play the demo with this id, then exit
--automation-demo-port <port>     connect to the tool's event socket on 127.0.0.1
--automation-demo-width <px>      resize the window to this width  (optional)
--automation-demo-height <px>     resize the window to this height (optional)
--automation-demo-settings <path> JSON file with app-specific settings (optional)
--automation-demo-language <lang> UI language for this run, e.g. "de" (optional)
--automation-demo-texts <path>    JSON file with localized demo texts (optional)
--automation-demo-steps <path>    JSON file with the steps to play (optional)
```

Rules:

- `--automation-demo` alone (no port) must work too: the demo plays visually
  without reporting events. This is how you develop demos manually.
- The other arguments are only valid together with `--automation-demo`.
- `--automation-demo-settings` points to a temp file the tool writes from the
  config's `app_settings`: one JSON object, e.g.
  `{"editor/font_point_size": "18"}`. One file instead of one argument per
  setting keeps the command line short at any settings count; the tool deletes
  it after the run. Keys are **your app's own dialect** — FastCalculator
  interprets them as QSettings keys seeded into the wiped demo settings
  namespace before the window is built. Ignore or warn on keys you don't know.
- `--automation-demo-language` is sent when the config demo lists `languages`
  (one app run per language). Set your UI language from it before building the
  window; without it, use your normal language source. Apps parsing demo args
  with the connector library need connector >= 0.3.0, or the unknown argument
  ends up in the leftover args.
- `--automation-demo-texts` is sent on language runs when the config sets
  `texts_dir`: one JSON object mapping placeholder names to localized strings,
  e.g. `{"price": "preis"}`. Fill `{placeholder}`s in your demo script's typed
  text from it (connector >= 0.4.0 ships `localize_script`). Screenshot names
  stay unlocalized — they are filenames.
- `--automation-demo-steps` is sent when the config demo has `steps`: one JSON
  array of step objects, written from the config and deleted after the run.
  Play these steps instead of a demo registered under the id; the id then need
  not be registered at all. The Python connector (>= 0.8.0) decodes the file in
  `parse_demo_args` (`options.demo_steps`) and supports `"at": <seconds>` cues
  counted from `demo_started`, for scenes timed against a narration track.
- Note: the recording contains **physical** pixels. On a 150 % scaled display a
  640×420 window records as 960×630.

## 2. Expected app behavior in demo mode

1. **Deterministic state** — start clean (default theme/geometry/content), and
   never touch the real user's settings. FastCalculator redirects `QSettings`
   to a wiped temp-dir INI file for this.
2. **Resize** to the given width/height before showing the window.
3. **Connect** to `127.0.0.1:<port>` (plain TCP). If the connection fails,
   keep playing the demo visually — never crash because the tool is absent.
4. **Play the demo**: scripted UI actions with human-like pacing (type
   character by character, pause so viewers can read results).
5. **Send events** (section 3) — `demo_started` (with your window's native
   handle) when playing begins, `screenshot` whenever the UI is set up for a
   still, `demo_ended` when done.
6. **Quit yourself** about 1 second after `demo_ended` (the hold keeps the
   final state in the recording). The tool kills the process if it lingers
   longer than 10 s. Qt apps: end with `QCoreApplication.exit(0)`, not
   `QApplication.quit()` — since Qt 6.5 `quit()` closes the windows first and any
   window that ignores its close event (a confirm-on-close, an unsaved-changes
   prompt, a guarded fullscreen window) cancels the quit, and the app is killed
   instead. The Python connector's players already do this.

## 3. Socket protocol

One JSON object per newline-terminated UTF-8 line, client (app) → server
(tool) only. No replies.

```json
{"event": "demo_started", "demo": 1, "hwnd": 264854}
{"event": "screenshot", "name": "basic-results"}
{"event": "screenshot", "name": "new-window", "hwnd": 264900}
{"event": "screenshot", "name": "basic-results", "png": "<base64 PNG>"}
{"event": "demo_ended", "demo": 1}
```

- `demo_started` **must** carry `hwnd`: your window's native Win32 handle.
  This is how the tool knows exactly which window to record — no title or
  process guessing. Getting it: Qt `int(self.winId())` (after `show()`),
  tkinter `root.winfo_id()`, Win32 apps have it directly. Missing/invalid
  `hwnd` aborts the recording.
- The app does not need to worry about screen placement: after `demo_started`
  the tool moves the window into the monitor's work area, so it cannot end up
  under the taskbar in the recording. Position your window however is
  convenient; only the size must match the requested width/height.
- `screenshot.name` becomes the still's filename (`<name>.png`) — keep it
  filesystem-friendly and unique within the demo.
- `screenshot.hwnd` is optional. When present, the tool captures that window for
  this still instead of the `demo_started` window, for example a second top-level
  window. A `png` takes precedence; omit `hwnd` to capture the demo window.
- `screenshot.png` is optional and contains standard base64 of the complete PNG
  file. When present, the tool saves it as `<name>.png` instead of capturing the
  window; omit it to keep tool-side capture. Older tool versions ignore this
  field. Stills-only demos (`formats` `[]` or `["png"]`) whose screenshots all
  include `png` need no readable desktop; video demos still require one.
- Recording runs from `demo_started` to `demo_ended` (plus a short tail).
- Tool-side timeouts: connect is `network.accept_timeout` (default 30 s),
  then 60 s max between events, 300 s per demo.
  On violation the tool stops, still exports the partial recording, and exits 1.

## 4. Python apps: use the connector library

Don't copy code — add the ready-made connector as a path dependency
(`D:\GIT\BenjaminKobjolke\automated-application-screenshots-python-connector`):

```toml
dependencies = ["automated-screenshot-connector"]

[tool.uv.sources]
automated-screenshot-connector = { path = "../automated-application-screenshots-python-connector" }
```

It ships the step model (`TypeText`, `Pause`, `Command`, `Screenshot`,
`DemoScript`), the socket `DemoClient`, `parse_demo_args` (consumes only the
`--automation-demo*` options, returns your app's own args untouched), and for
Qt apps `automated_screenshot_connector.qt` with two players and
`prepare_demo_settings` (wiped temp QSettings namespace seeded from the
`--automation-demo-settings` JSON):

- `DemoPlayer` types into a single `QPlainTextEdit` — for input-box apps.
- `KeyEventDemoPlayer` posts real `QKeyEvent`s to the focused widget, so
  shortcut-driven apps work: command palettes, modal search dialogs, viewers.
  It executes the `PressKey(chord)` step (`"Ctrl+Shift+P"`, `"Down"`,
  `"Escape"`), validates every chord up front, and hands any step type it does
  not know to an overridable `handle_step`.

Core is stdlib-only; the qt module takes PySide6 **or PyQt5**, whichever your app
already has. Your app keeps only its demo content, registered in a
`DemoRegistry`. See the library
README for the wiring snippet; FastCalculator's `main.py` is the working example.

## 5. Reference client for non-Python apps (stdlib only, copy-paste)

```python
import base64
import json
import socket


class DemoClient:
    """Reports demo progress to the recording tool; no-op without a port."""

    def __init__(self, port: int | None) -> None:
        self._sock = None
        if port is not None:
            try:
                self._sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            except OSError:
                pass  # tool absent: demo still plays visually

    def _send(self, payload: dict) -> None:
        if self._sock is None:
            return
        try:
            self._sock.sendall(json.dumps(payload).encode("utf-8") + b"\n")
        except OSError:
            self._sock = None

    def send_started(self, demo_id: int, hwnd: int) -> None:
        self._send({"event": "demo_started", "demo": demo_id, "hwnd": hwnd})

    def send_screenshot(
        self, name: str, png: bytes | None = None, hwnd: int | None = None
    ) -> None:
        payload = {"event": "screenshot", "name": name}
        if png is not None:
            payload["png"] = base64.b64encode(png).decode("ascii")
        if hwnd is not None:
            payload["hwnd"] = hwnd
        self._send(payload)

    def send_ended(self, demo_id: int) -> None:
        self._send({"event": "demo_ended", "demo": demo_id})
```

## 6. Tool-side config

Add `launch` + `demos` to your app's config JSON (may coexist with the
language-screenshot `languages` section):

```json
{
  "process_name": "python.exe",
  "title_substring": "FastCalculator",
  "output_dir": "screenshots/fastcalculator",
  "launch": {
    "command": ["uv", "run", "python", "main.py",
                "--automation-demo", "{demo_id}",
                "--automation-demo-port", "{port}",
                "--automation-demo-width", "{width}",
                "--automation-demo-height", "{height}"],
    "cwd": "D:/GIT/BenjaminKobjolke/calculator"
  },
  "demos": [
    {"id": 1, "name": "basic-math", "fps": 10, "formats": ["gif", "mp4"],
     "width": 640, "height": 420,
     "app_settings": {"editor/font_point_size": 18},
     "languages": ["en", "de"]}
  ]
}
```

- `{demo_id}`, `{port}`, `{width}`, `{height}` are substituted per argument.
- `fps` defaults to 10 (the realistic capture ceiling), `formats` to `["gif"]`.
- `width`/`height` are required only if the command uses their placeholders.
- `app_settings` (optional object) is written to a temp JSON file and passed
  as a single `--automation-demo-settings <path>` — keys mean whatever your
  app decides (section 1).

Run:

```
uv run screenshot-tool --config config/yourapp.json --demo 1
uv run screenshot-tool --config config/yourapp.json --demo all
```

- `languages` (optional array) records the demo once per language code, passing
  `--automation-demo-language <lang>` to each run.
- `texts_dir` (optional string, top-level) — folder with `<lang>.json` demo-text
  files; each language run also gets `--automation-demo-texts <path>`.

Output lands in `<output_dir>/demos/<demo_name>/`: `demo.gif`, `demo.mp4`,
and one `<name>.png` per screenshot event. With `languages`, each run writes
to `<output_dir>/demos/<demo_name>/<lang>/` instead.

## 7. Network mode (mobile / Flutter)

Apps without a Win32 window (Android/iOS Flutter apps) cannot be launched or
captured by the tool. In network mode the roles flip: the **tool listens**
(`"network": {"port": 8765}` instead of `launch`), the app on the phone or
emulator **connects** over the LAN, plays the demo, **records the video
itself** (native screen recording, one mp4 per demo) and captures stills
in-app; the tool receives both and exports into the usual output layout, so
`compose` keeps working. The tool sends a `start` command per demo, one
connection serves the whole run.

Tool → app (one JSON line):

```json
{"command": "start", "demo": 1, "video": true, "pixel_ratio": 1.0,
 "settings": {"api_base_url": "https://demo.example"}, "language": "de",
 "texts": {"price": "Preis"}, "steps": []}
```

- `video` is derived from the demo's `formats`: `["png"]` = stills only (no
  recording, no consent dialog); `gif`/`mp4` = record. The GIF is made on the
  PC from the uploaded mp4.
- `steps` (optional, may be empty) lets the config script the demo instead of
  a demo registered in the app: `tap(key)`, `type_text(text, char_delay_ms)`,
  `pause(seconds)`, `screenshot(name)`, `custom(name)`; `{placeholder}` in
  `type_text` is filled from `texts`.

App → tool:

```json
{"event": "demo_started", "demo": 1}
{"event": "screenshot", "name": "home", "png": "<base64 PNG>"}
{"event": "demo_ended", "demo": 1}
{"event": "video", "demo": 1, "size": 1834022}
{"event": "error", "message": "unknown demo 7"}
```

`video` is followed by exactly `size` raw mp4 bytes; `hwnd` is not used.
Timeouts are the launch-mode ones (30 s to connect, 60 s between events,
300 s per demo). Android 14+ shows a system consent dialog before each video
demo - one tap on the phone per demo.

Flutter apps use the ready-made connector
(`D:\GIT\BenjaminKobjolke\automated-application-screenshots-flutter-connector`):
wrap `MaterialApp` in `AutomationDemoHost`, register demos, run with
`--dart-define=AUTOMATION_HOST=<pc ip>:<port>`. Step by step: [MOBILE.md](MOBILE.md).

### Live Flutter sessions

With the connector's live screen registry, `screenshot-tool --live` keeps the app running and sends `list_screens`, `set_theme`, `navigate`, `screenshot`, and `reset` commands over the same JSON-lines connection. The connector replies with `screens`, `theme_set`, `navigated`, `screenshot`, and `reset_done` events. `shot` can select a theme, scroll to a registered section, or request a full-length capture. See [LIVE.md](LIVE.md) for the config, CLI protocol, and reload behavior.

## 8. Compatibility checklist

- [ ] `--automation-demo <id>` plays the demo and exits on its own
- [ ] Works without `--automation-demo-port` (manual run, no crash)
- [ ] Window resizes to `--automation-demo-width/height`
- [ ] `--automation-demo-settings` JSON applied before the window shows
- [ ] `--automation-demo-texts` placeholders filled into the demo script
- [ ] `--automation-demo-steps` steps played instead of a registered demo
- [ ] Demo starts from clean, deterministic state; user settings untouched
- [ ] Events sent: `demo_started` (with `hwnd`), `screenshot` per still (optionally with a base64 `png`), `demo_ended`
- [ ] App quits ~1 s after `demo_ended`
- [ ] Keep hands off mouse/keyboard while recording (window must stay
      frontmost and unobstructed)

## 9. Web apps

Web applications use an embedded JavaScript/TypeScript connector and a browser-controlled transport rather than desktop CLI arguments and a window handle. The tool opens the configured page with `automation-demo`, `automation-demo-port`, and optional `automation-demo-language` query parameters. The connector connects to the tool's loopback WebSocket, receives the usual `start` payload, and sends `demo_started`, `screenshot`, `demo_ended`, and `error` events. The tool captures browser viewport stills and records the browser video; no `hwnd` or client-uploaded video is used.

The complete message shapes, screenshot acknowledgement, navigation reconnect behavior, and timeouts are documented in [WEB.md](WEB.md#websocket-contract). Web support is additive: desktop launch mode and mobile network mode keep their existing protocols and formats.
