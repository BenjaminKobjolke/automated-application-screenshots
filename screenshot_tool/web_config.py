"""Typed and validated settings for web screenshot targets."""

import math
from pathlib import Path
from typing import Any, NoReturn, get_args
from urllib.parse import urlsplit

from screenshot_tool.web_models import (
    DEFAULT_CHANNEL,
    DEFAULT_MOBILE_VIEWPORT,
    DEFAULT_PAGE_WAIT_UNTIL,
    DEFAULT_VIEWPORT,
    ColorScheme,
    LoginHeader,
    PageWaitUntil,
    WebPage,
    WebSettings,
)
from screenshot_tool.web_models import WebDevice as WebDevice

_WEB_KEYS = {
    "base_url",
    "login_header",
    "viewport",
    "mobile_viewport",
    "headless",
    "channel",
    "ignore_https_errors",
    "languages",
    "pages",
    "color_scheme",
}


def _fail(config_path: Path, message: str) -> NoReturn:
    raise SystemExit(f"ERROR: Config {config_path}: {message}")


def _object(config_path: Path, value: Any, label: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(config_path, f"{label} must be an object")
    unknown = set(value) - allowed
    if unknown:
        _fail(config_path, f"{label} has unknown option(s): {', '.join(sorted(unknown))}")
    return value


def _parse_viewport(
    config_path: Path, raw: Any, label: str, default: tuple[int, int]
) -> tuple[int, int]:
    viewport = _object(config_path, raw, label, {"width", "height"})
    dimensions = (viewport.get("width", default[0]), viewport.get("height", default[1]))
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in dimensions):
        _fail(config_path, f"{label} width and height must be positive integers")
    return dimensions


def _parse_login_header(config_path: Path, raw: Any) -> LoginHeader | None:
    if raw is None:
        return None
    header = _object(config_path, raw, "web.login_header", {"name", "value"})
    name, value = header.get("name"), header.get("value")
    if not isinstance(name, str) or not name.strip():
        _fail(config_path, "web.login_header.name must be a non-empty string")
    if not isinstance(value, str) or not value.strip():
        _fail(config_path, "web.login_header.value must be a non-empty string")
    return LoginHeader(name=name, value=value)


def _parse_delay(config_path: Path, raw: Any, label: str) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            seconds = float(raw)
        except OverflowError:  # a huge JSON integer
            seconds = math.inf
        # The browser takes milliseconds, so the converted value must stay finite too.
        if seconds >= 0 and math.isfinite(seconds * 1000):
            return seconds
    _fail(config_path, f"{label} must be a finite, non-negative number of seconds")


def _parse_pages(config_path: Path, raw: Any) -> tuple[WebPage, ...]:
    if not isinstance(raw, list):
        _fail(config_path, "web.pages must be a list")
    pages: list[WebPage] = []
    names: set[str] = set()
    for index, item in enumerate(raw):
        page = _object(
            config_path,
            item,
            f"web.pages[{index}]",
            {"name", "path", "wait_until", "wait_for_video_frame", "delay_before_capture"},
        )
        name, path = page.get("name"), page.get("path")
        wait_until = page.get("wait_until", DEFAULT_PAGE_WAIT_UNTIL)
        wait_for_video_frame = page.get("wait_for_video_frame", False)
        if not isinstance(name, str) or not name.strip():
            _fail(config_path, f"web.pages[{index}].name must be a non-empty string")
        if name in names:
            _fail(config_path, "web.pages names must be unique")
        if not isinstance(path, str) or not path.startswith("/"):
            _fail(config_path, f"web.pages[{index}].path must start with '/'")
        if wait_until not in get_args(PageWaitUntil):
            allowed = ", ".join(get_args(PageWaitUntil))
            _fail(
                config_path,
                f"web.pages[{index}].wait_until must be one of: {allowed}",
            )
        if not isinstance(wait_for_video_frame, bool):
            _fail(
                config_path,
                f"web.pages[{index}].wait_for_video_frame must be a boolean",
            )
        names.add(name)
        pages.append(
            WebPage(
                name=name,
                path=path,
                wait_until=wait_until,
                wait_for_video_frame=wait_for_video_frame,
                delay_before_capture=_parse_delay(
                    config_path,
                    page.get("delay_before_capture", 0.0),
                    f"web.pages[{index}].delay_before_capture",
                ),
            )
        )
    return tuple(pages)


def _parse_color_scheme(config_path: Path, raw: Any) -> ColorScheme | None:
    if raw is None:
        return None
    if raw not in get_args(ColorScheme):
        _fail(config_path, "web.color_scheme must be one of: light, dark")
    return raw


def parse_web(config_path: Path, data: Any) -> WebSettings:
    """Validate web settings, including nested objects and origin URL."""
    values = _object(config_path, data, "web", _WEB_KEYS)
    raw_url = values.get("base_url")
    if not isinstance(raw_url, str) or not raw_url:
        _fail(config_path, "web.base_url must be an HTTP or HTTPS URL with a host")
    parsed = urlsplit(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        _fail(config_path, "web.base_url must be an HTTP or HTTPS URL with a host")
    try:
        _ = parsed.port
    except ValueError:
        _fail(config_path, "web.base_url must have a valid port")
    base_url = raw_url.rstrip("/")

    headless = values.get("headless", True)
    if not isinstance(headless, bool):
        _fail(config_path, "web.headless must be a boolean")
    ignore_https_errors = values.get("ignore_https_errors", False)
    if not isinstance(ignore_https_errors, bool):
        _fail(config_path, "web.ignore_https_errors must be a boolean")
    channel = values.get("channel", DEFAULT_CHANNEL)
    if not isinstance(channel, str) or not channel.strip():
        _fail(config_path, "web.channel must be a non-empty string")
    languages = values.get("languages", [])
    if not isinstance(languages, list) or not all(
        isinstance(language, str) and language for language in languages
    ):
        _fail(config_path, "web.languages must be a list of non-empty strings")

    return WebSettings(
        base_url=base_url,
        viewport=_parse_viewport(
            config_path, values.get("viewport", {}), "web.viewport", DEFAULT_VIEWPORT
        ),
        mobile_viewport=_parse_viewport(
            config_path,
            values.get("mobile_viewport", {}),
            "web.mobile_viewport",
            DEFAULT_MOBILE_VIEWPORT,
        ),
        headless=headless,
        channel=channel,
        ignore_https_errors=ignore_https_errors,
        languages=tuple(languages),
        pages=_parse_pages(config_path, values.get("pages", [])),
        login_header=_parse_login_header(config_path, values.get("login_header")),
        color_scheme=_parse_color_scheme(config_path, values.get("color_scheme")),
    )
