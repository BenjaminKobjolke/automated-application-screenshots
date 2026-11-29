"""Shared setup and recording stub for plain web CLI dispatch tests."""

import json
import sys
from pathlib import Path

from screenshot_tool.main import main
from screenshot_tool.web_config import WebDevice


def load_web_config(tmp_path: Path, *, demos: bool) -> Path:
    data = {
        "output_dir": str(tmp_path / "screenshots"),
        "web": {
            "base_url": "https://example.test/app",
            "pages": [{"name": "home", "path": "/home"}],
        },
    }
    if demos:
        data["demos"] = [{"id": 1, "name": "home"}]
    path = tmp_path / "web.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_plain_web(monkeypatch, cfg: Path, *extra_args: str) -> dict[str, object]:
    seen: dict[str, object] = {}

    class RecordingWebPagesCLI:
        def __init__(
            self,
            web,
            output_dir=None,
            device=WebDevice.DESKTOP,
            full_page=False,
        ):
            seen["web"] = web
            seen["output_dir"] = output_dir
            seen["device"] = device
            seen["full_page"] = full_page

        def run(self, start_from=None):
            seen["start_from"] = start_from
            return 0

    monkeypatch.setattr("screenshot_tool.web_pages_cli.WebPagesCLI", RecordingWebPagesCLI)
    monkeypatch.setattr("screenshot_tool.main.setup_utf8_console", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["screenshot-tool", "--config", str(cfg), *extra_args],
    )

    assert main() == 0
    return seen
