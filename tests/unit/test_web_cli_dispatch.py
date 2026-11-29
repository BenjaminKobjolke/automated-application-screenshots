"""Unit tests for web mode command-line dispatch."""

from web_cli_helpers import load_web_config, run_plain_web

from screenshot_tool import config
from screenshot_tool import main as main_module
from screenshot_tool.demo_cli import DemoCLI
from screenshot_tool.web_config import WebDevice


def test_demo_cli_dispatches_web_demos(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=True)
    config.load_config(cfg)
    seen = {}

    class StubWebDemoCLI:
        def __init__(self, web):
            seen["web"] = web

        def run(self, demos):
            seen["demos"] = demos
            return 0

    monkeypatch.setattr("screenshot_tool.web_demo_cli.WebDemoCLI", StubWebDemoCLI)

    assert DemoCLI().run("1") == 0
    assert seen["web"] is config.settings.web
    assert [demo.id for demo in seen["demos"]] == [1]


def test_main_dispatches_plain_web_run_and_forwards_output(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=False)
    seen = run_plain_web(monkeypatch, cfg, "--output", str(tmp_path / "custom"))
    assert seen["web"] is config.settings.web
    assert seen["output_dir"] == tmp_path / "custom"
    assert seen["device"] is WebDevice.DESKTOP
    assert seen["full_page"] is False
    assert seen["start_from"] is None


def test_main_forwards_mobile_device_to_plain_web_run(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=False)
    seen = run_plain_web(monkeypatch, cfg, "--device", "mobile")
    assert seen["device"] is WebDevice.MOBILE
    assert seen["full_page"] is False


def test_main_forwards_full_page_to_plain_web_run(tmp_path, monkeypatch):
    cfg = load_web_config(tmp_path, demos=False)
    seen = run_plain_web(monkeypatch, cfg, "--device", "mobile", "--full-page")
    assert seen["device"] is WebDevice.MOBILE
    assert seen["full_page"] is True


def test_list_config_includes_web_pages(tmp_path, monkeypatch):
    config.load_config(load_web_config(tmp_path, demos=False))
    messages: list[str] = []
    monkeypatch.setattr(main_module.AppLogger, "info", messages.append)

    main_module.list_config()

    assert any("Web pages:" in message for message in messages)
    assert any("home" in message and "/home" in message for message in messages)
