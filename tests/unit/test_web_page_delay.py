"""Per-page capture delay: configuration, ordering, isolation, and failure handling."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import Error as PlaywrightError

from screenshot_tool.web_browser import WebBrowser
from screenshot_tool.web_config import WebDevice, WebPage, WebSettings, parse_web
from screenshot_tool.web_pages_cli import WebPagesCLI

BASE_URL = "https://example.test"


def _parse(*pages: dict, languages: tuple[str, ...] = ()) -> WebSettings:
    return parse_web(
        Path("app.json"),
        {"base_url": BASE_URL, "pages": list(pages), "languages": list(languages)},
    )


class FakeCapture:
    """Record the browser calls of one capture run in order."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.events: list[tuple] = []
        self.failing_delay_ms: float | None = None
        self.page = MagicMock(spec=Page)
        self.page.goto.side_effect = self._goto
        self.page.wait_for_timeout.side_effect = self._wait
        self.page.screenshot.side_effect = self._screenshot
        self.context = MagicMock(spec=BrowserContext)
        self.context.new_page.return_value = self.page
        self.browser = MagicMock(spec=WebBrowser)
        self.browser.__enter__.return_value = self.browser
        self.browser.__exit__.return_value = None
        self.browser.create_context.return_value = self.context
        module = "screenshot_tool.web_pages_cli"
        monkeypatch.setattr(f"{module}.WebBrowser", lambda _web: self.browser)
        monkeypatch.setattr(f"{module}.scroll_to_fragment", self._scroll)
        monkeypatch.setattr(
            f"{module}.wait_for_video_frame",
            lambda _page, fragment: self.events.append(("video", fragment)),
        )

    def _goto(self, url: str, wait_until: str) -> None:
        self.page.url = url
        self.events.append(("goto", url.removeprefix(BASE_URL), wait_until))

    def _wait(self, milliseconds: float) -> None:
        self.events.append(("delay", milliseconds))
        if milliseconds == self.failing_delay_ms:
            raise PlaywrightError("Target closed")

    def _scroll(self, _page: Page, fragment: str) -> bool:
        self.events.append(("fragment", fragment))
        return True

    def _screenshot(self, path: str, full_page: bool) -> None:
        self.events.append(("screenshot", Path(path), full_page))


@pytest.fixture
def capture(monkeypatch: pytest.MonkeyPatch) -> FakeCapture:
    return FakeCapture(monkeypatch)


def test_web_page_model_has_no_delay_by_default():
    assert WebPage("home", "/").delay_before_capture == 0.0


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, 0.0),
        ({"delay_before_capture": 0}, 0.0),
        ({"delay_before_capture": 3}, 3.0),
        ({"delay_before_capture": 0.25}, 0.25),
    ],
)
def test_delay_is_normalized_to_float_seconds(options, expected):
    delay = _parse({"name": "home", "path": "/", **options}).pages[0].delay_before_capture

    assert delay == expected
    assert isinstance(delay, float)


@pytest.mark.parametrize(
    "value",
    [
        -1,
        -0.5,
        True,
        False,
        "3",
        None,
        [3],
        {"seconds": 3},
        float("nan"),
        float("inf"),
        float("-inf"),
        pytest.param(10**400, id="integer-too-large-for-float"),
        pytest.param(1e308, id="milliseconds-overflow"),
    ],
)
def test_invalid_delay_names_the_page_option(value):
    with pytest.raises(SystemExit) as error:
        _parse(
            {"name": "home", "path": "/"},
            {"name": "charts", "path": "/charts", "delay_before_capture": value},
        )

    assert "Config app.json: web.pages[1].delay_before_capture must be" in str(error.value)


def test_delay_runs_after_navigation_and_before_positioning(capture, tmp_path):
    web = _parse(
        {
            "name": "charts",
            "path": "/charts#daily",
            "wait_until": "load",
            "wait_for_video_frame": True,
            "delay_before_capture": 1.5,
        }
    )

    assert WebPagesCLI(web, output_dir=tmp_path).run() == 0
    assert capture.events == [
        ("goto", "/charts#daily", "load"),
        ("delay", 1500),
        ("fragment", "daily"),
        ("video", "daily"),
        ("screenshot", tmp_path / "pages" / "charts.png", False),
    ]


def test_each_page_and_locale_uses_only_its_own_delay(capture, tmp_path):
    web = _parse(
        {"name": "charts", "path": "/charts", "delay_before_capture": 2},
        {"name": "omitted", "path": "/omitted"},
        {"name": "zero", "path": "/zero", "delay_before_capture": 0},
        {"name": "short", "path": "/short", "delay_before_capture": 0.5},
        languages=("de", "en"),
    )

    assert WebPagesCLI(web, output_dir=tmp_path).run() == 0
    per_locale = [
        ("goto", "/charts"),
        ("delay", 2000),
        ("goto", "/omitted"),
        ("goto", "/zero"),
        ("goto", "/short"),
        ("delay", 500),
    ]
    assert [event[:2] for event in capture.events if event[0] != "screenshot"] == per_locale * 2


@pytest.mark.parametrize("full_page", [False, True])
@pytest.mark.parametrize(
    ("device", "folder"), [(WebDevice.DESKTOP, "pages"), (WebDevice.MOBILE, "pages/mobile")]
)
def test_delay_applies_to_every_capture_mode(capture, tmp_path, device, folder, full_page):
    web = _parse({"name": "charts", "path": "/charts", "delay_before_capture": 3})

    assert WebPagesCLI(web, output_dir=tmp_path, device=device, full_page=full_page).run() == 0
    assert capture.events[1:] == [
        ("delay", 3000),
        ("screenshot", tmp_path / folder / "charts.png", full_page),
    ]
    capture.browser.create_context.assert_called_once_with(locale=None, device=device)


def test_failed_delay_fails_only_its_page(capture, tmp_path):
    capture.failing_delay_ms = 1000
    web = _parse(
        {"name": "broken", "path": "/broken", "delay_before_capture": 1},
        {"name": "next", "path": "/next"},
    )

    assert WebPagesCLI(web, output_dir=tmp_path).run() == 1
    screenshots = [event[1].name for event in capture.events if event[0] == "screenshot"]
    assert screenshots == ["next.png"]
    capture.context.close.assert_called_once_with()
    capture.browser.__exit__.assert_called_once()
