"""Tests for invalid combinations of plain web CLI arguments."""

import json
import sys

from web_cli_helpers import load_web_config

from screenshot_tool.main import main


def assert_main_rejects_arguments(monkeypatch, cfg, args, expected_error):
    monkeypatch.setattr("screenshot_tool.main.setup_utf8_console", lambda: None)
    monkeypatch.setattr(sys, "argv", ["screenshot-tool", "--config", str(cfg), *args])

    try:
        main()
    except SystemExit as error:
        assert error.code == 2
    else:
        raise AssertionError(expected_error)


def test_main_rejects_mobile_device_with_demo(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=True)
    assert_main_rejects_arguments(
        monkeypatch,
        cfg,
        ["--device", "mobile", "--demo", "1"],
        "expected argparse to reject --device mobile with --demo",
    )


def test_main_rejects_mobile_device_without_web_config(tmp_path, monkeypatch):
    cfg = tmp_path / "launch.json"
    cfg.write_text(
        json.dumps(
            {
                "output_dir": str(tmp_path / "screenshots"),
                "process_name": "app.exe",
                "title_substring": "App",
            }
        ),
        encoding="utf-8",
    )
    assert_main_rejects_arguments(
        monkeypatch,
        cfg,
        ["--device", "mobile"],
        "expected argparse to reject mobile capture without web config",
    )


def test_main_rejects_full_page_with_demo(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=True)
    assert_main_rejects_arguments(
        monkeypatch,
        cfg,
        ["--full-page", "--demo", "1"],
        "expected argparse to reject --full-page with --demo",
    )


def test_main_rejects_full_page_without_web_config(tmp_path, monkeypatch):
    cfg = tmp_path / "launch.json"
    cfg.write_text(
        json.dumps(
            {
                "output_dir": str(tmp_path / "screenshots"),
                "process_name": "app.exe",
                "title_substring": "App",
            }
        ),
        encoding="utf-8",
    )
    assert_main_rejects_arguments(
        monkeypatch,
        cfg,
        ["--full-page"],
        "expected argparse to reject full-page without web config",
    )
