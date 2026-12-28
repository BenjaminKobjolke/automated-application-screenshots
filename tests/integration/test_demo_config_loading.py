"""Verify demo sections through the JSON configuration entry point."""

import json
from pathlib import Path

import pytest

from screenshot_tool import config
from screenshot_tool.config_models import DemoSpec, LaunchSettings, NetworkSettings
from screenshot_tool.web_models import WebSettings

_WEB = {"base_url": "https://example.test"}
_NETWORK = {"port": 0}
_LAUNCH = {"command": ["app.exe"]}
_DEMO = {"id": 1, "name": "overview"}


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Restore the settings that load_config publishes at module scope.
    monkeypatch.setattr(config, "settings", config.settings)
    return tmp_path / "demo.json"


def _write_config(path: Path, sections: dict, demo: dict) -> None:
    data = {
        "output_dir": "shots",
        "process_name": "app.exe",
        "title_substring": "Example",
        "demos": [demo],
        **sections,
    }
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("sections", "expected_modes"),
    [
        ({"web": _WEB}, (None, None, WebSettings(**_WEB))),
        ({"network": _NETWORK}, (None, NetworkSettings(**_NETWORK), None)),
        ({"launch": _LAUNCH}, (LaunchSettings(command=("app.exe",), cwd=None), None, None)),
    ],
    ids=["web", "network", "launch"],
)
def test_load_config_returns_demo_and_mode_settings(
    config_path: Path,
    sections: dict,
    expected_modes: tuple[LaunchSettings | None, NetworkSettings | None, WebSettings | None],
) -> None:
    _write_config(config_path, sections, _DEMO)

    settings = config.load_config(config_path)

    assert (settings.launch, settings.network, settings.web) == expected_modes
    assert settings.demos == (DemoSpec(id=1, name="overview"),)


@pytest.mark.parametrize(
    ("sections", "demo", "message"),
    [
        ({"web": _WEB}, {**_DEMO, "path": "relative"}, "demo 'overview' path must start with '/'"),
        ({"network": {"port": "9000"}}, _DEMO, "network.port must be an integer"),
        (
            {"launch": _LAUNCH},
            {**_DEMO, "scale_to_window_size": True},
            "scale_to_window_size needs 'width' and 'height' on demo(s): overview",
        ),
    ],
    ids=["web", "network", "launch"],
)
def test_load_config_preserves_exact_demo_section_error(
    config_path: Path, sections: dict, demo: dict, message: str
) -> None:
    _write_config(config_path, sections, demo)

    with pytest.raises(SystemExit) as exc_info:
        config.load_config(config_path)
    assert str(exc_info.value) == f"ERROR: Config {config_path}: {message}"
