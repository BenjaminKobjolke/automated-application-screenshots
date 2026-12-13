# Command Line Arguments

Run via `uv run screenshot-tool [options]` (or `start.bat`) **from this repo**.

From another repo — which is where a consuming app's config and runner `.bat`
live — the tool is reached with `uv run --project <tool-dir> screenshot-tool
[options]`; that runs the tool in its own environment while the config path and
the current directory stay the app's. The shipped
[`templates/create_demos.bat`](../templates/create_demos.bat) does exactly this,
taking `<tool-dir>` from the `SCREENSHOT_TOOL_DIR` environment variable and
falling back to a checkout next to the app's repo.

| Option | Argument | Description | Default |
|---|---|---|---|
| `--config`, `-c` | `PATH` | App config JSON file describing the target application (see [CONFIG.md](CONFIG.md)) | `config/keyboard-layout-watcher.json` |
| `--output`, `-o` | `DIR` | Output directory. Screenshots are saved as `<DIR>/<language-code>/<screenshot_filename>` in language mode, or below `<DIR>/pages/` for web page capture (`pages/mobile/` for mobile capture). With `--demo`, demo files go under `<DIR>/demos/<name>[/<lang>]/`; `--compose` reads inputs from and writes outputs to `<DIR>`. The config's `output_dir` is unchanged | `output_dir` from config |
| `--device` | `desktop\|mobile` | Capture configured web pages as desktop or an emulated phone; mobile applies to a plain web run only. See [Mobile screenshots](WEB.md#mobile-screenshots) | `desktop` |
| `--start-from`, `-s` | `CODE` | Language code to start from; earlier languages are skipped. Useful to resume an aborted run | first language |
| `--delay`, `-d` | `SECONDS` | Delay after each language change before capturing (float) | `delay_after_change` from config |
| `--list`, `-l` | | List what the config can record and build — demos with their ids, groups, formats and languages, then the compose steps, then the language codes — and exit | |
| `--demo` | `ID\|all` | Record the given demo (or all demos) defined in the config and exit — launches the app itself, exports GIF/MP4 + stills (see [AUTOMATION_INTERFACE.md](AUTOMATION_INTERFACE.md)). A demo with `languages` records once per language. Not combinable with `--list`/`--start-from` | |
| `--stills-only` | | With `--demo`, record still images only, whatever formats the config lists. Skips frame capture and GIF/MP4 export. Requires `--demo`; cannot be combined with `--compose` | |
| `--compose` | `ALL\|NAME` | Build the config's `compose` steps and exit: the joined tour, slideshow GIFs, inline GIFs (see [CONFIG.md](CONFIG.md#compose-array-optional)). `NAME` matches a step's `output` path or its `type`; omitted, it means all. Combine with `--demo` to record and then build — a failed recording stops the build rather than composing stale inputs. Not combinable with `--list`/`--start-from` | `all` |
| `--live` | | Start a configured Flutter app and read JSON-lines live commands from stdin until `stop` or EOF. Requires `live` in the config; not combinable with `--demo`, `--compose`, `--list` or `--start-from`. Logs go to stderr and command responses to stdout. See [LIVE.md](LIVE.md) | |
| `--target` | `windows\|android_emulator` | Override `live.target` for this run; requires `--live` | `live.target` |
| `--live-device` | `NAME` | Select the AVD mapped to `NAME` in `live.devices`; requires `--live` and the `android_emulator` target | |
| `--live-log-dir` | `FOLDER` | Keep `emulator.log` and `logcat.txt` of an Android live session in `FOLDER`; requires `--live`, not valid with `--live-start` | |
| `--live-stop-owned` | `FOLDER` | Stop only the shared-session generation owned by `TICKETS_SHARED_DRIVER_OWNER`; safe after partial startup and idempotent | |
| `--live-status` | `[FOLDER]` | Print versioned, credential-free ownership and capability JSON; with `FOLDER`, include that session's state | |
| `--skip-idle-check` | | Start without checking recent keyboard or mouse activity | |
| `--help`, `-h` | | Show usage help and exit | |

A plain run with a web config captures each configured page as a viewport PNG, once per configured language when `web.languages` is set. Use `--start-from` to resume at a web language. Web demo recording and browser setup are described in [WEB.md](WEB.md).

## Examples

```
uv run screenshot-tool                                   # Capture all languages
uv run screenshot-tool --list                            # Show all language codes
uv run screenshot-tool --start-from de                   # Resume from German
uv run screenshot-tool --output ./imgs                   # Custom output directory
uv run screenshot-tool --delay 0.5                       # Wait 0.5s between captures
uv run screenshot-tool --config config/other-app.json    # Other target app
uv run screenshot-tool --config config/ax-suite.local.json # Capture configured web pages
uv run screenshot-tool --config config/ax-suite.local.json --device mobile # Capture phone-sized web pages
uv run screenshot-tool --config config/ax-suite.local.json --list
uv run screenshot-tool --config config/ax-suite.local.json --demo 1 --compose
uv run screenshot-tool --config app.json --demo 1        # Record demo 1
uv run screenshot-tool --config app.json --output ./check --demo 1 --stills-only  # Stills only, into ./check
uv run screenshot-tool --config app.json --demo all      # Record every demo
uv run screenshot-tool --config app.json --compose       # Build every artifact
uv run screenshot-tool --config app.json --compose tour  # Rebuild just the tour
uv run screenshot-tool --config app.json --demo all --compose   # Record, then build
uv run screenshot-tool --config app.json --list          # What can this config do?
uv run screenshot-tool --config app.json --live          # Serve live commands
uv run screenshot-tool --config app.json --live --target windows
uv run screenshot-tool --config app.json --live --live-device tablet
TICKETS_SHARED_DRIVER_OWNER=watcher-run-123 uv run screenshot-tool --config app.json --live-start path/to/session
TICKETS_SHARED_DRIVER_OWNER=watcher-run-123 uv run screenshot-tool --live-status path/to/session
TICKETS_SHARED_DRIVER_OWNER=watcher-run-123 uv run screenshot-tool --live-send path/to/session '{"command":"read_text"}'
TICKETS_SHARED_DRIVER_OWNER=watcher-run-123 uv run screenshot-tool --live-stop-owned path/to/session
```

## Exit codes

- `0` — all screenshots captured / all demos recorded (or `--list`/`--help` shown)
- `1` — window not found, unknown language code or demo id, config error, at least one capture failed, a demo ended abnormally (partial recording still exported), a `verify` check failed, or a compose step failed
- `2` — invalid command-line arguments, including an incompatible live-mode option
- `3` — `--live-send` could not find or reach a detached session
- `4` — owned-session refusal (for example, wrong owner, stale generation or occupied AVD); no command is delivered and no foreign resource is changed

For `--live-start`, `--live-send`, `--live-stop` and `--live-stop-owned`, set the non-secret `TICKETS_SHARED_DRIVER_OWNER` to the same unique 1–128 character ASCII id (`A-Z`, `a-z`, digits, `.`, `_`, `-`). `--live-status [FOLDER]` is read-only and needs no credentials; owner-specific `generation` and `serial` fields are included only when the environment owner matches. See [Owned sessions for shared callers](LIVE.md#owned-sessions-for-shared-callers) for JSON shapes, never-expiring reservations and the adapter cleanup recipe.
