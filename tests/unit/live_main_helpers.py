"""Shared entry-point runner for live CLI main tests."""

from screenshot_tool import main


def run_main(monkeypatch, *arguments: str) -> int:
    monkeypatch.setattr(main, "setup_utf8_console", lambda: None)
    monkeypatch.setattr("sys.argv", ["screenshot-tool", *arguments])
    return main.main()
