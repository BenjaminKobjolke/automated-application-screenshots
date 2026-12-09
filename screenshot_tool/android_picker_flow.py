"""Navigate Android's system document picker and capture its result screen."""

from __future__ import annotations

import time
from collections.abc import Callable

from screenshot_tool.device_hierarchy import text_node_diagnostic
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

FIXTURE_FILENAME = "sample.txt"
RESULT_PREFIX = "DOCUMENT_READ_OK:"
_RESULT_TIMEOUT_SECONDS = 30
_PROVIDER_ROOT_TIMEOUT_SECONDS = 10
_DOWNLOAD_FOLDER_LABELS = ("Download", "Downloads")


class _VisibleTextTimeout(LiveError):
    """A visible-text wait expired without matching its success condition."""


def _wait_for_visible_text(
    screen: DeviceScreen,
    success_predicate: Callable[[list[str]], bool],
    timeout_message: Callable[[list[str]], str],
    timeout: float = _RESULT_TIMEOUT_SECONDS,
) -> list[str]:
    deadline = time.monotonic() + timeout
    last_visible: list[str] = []
    while time.monotonic() < deadline:
        last_visible = screen.visible_text()
        if success_predicate(last_visible):
            return last_visible
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    raise _VisibleTextTimeout(timeout_message(last_visible))


def _wait_for_result(screen: DeviceScreen) -> list[str]:
    return _wait_for_visible_text(
        screen,
        lambda visible: RESULT_PREFIX in " ".join(visible)
        or "DOCUMENT_READ_FAILED" in " ".join(visible),
        lambda visible: (
            "Caller did not report the selected document result within 30 seconds; "
            f"visible labels: {', '.join(visible[:12]) or 'none'}"
        ),
    )


def _wait_for_label(screen: DeviceScreen, expected: str) -> None:
    """Wait until one visible UI label contains the requested text."""
    _wait_for_visible_text(
        screen,
        lambda visible: any(expected in label for label in visible),
        lambda _visible: f'Android picker did not show "{expected}" within 30 seconds',
    )


def _open_provider_root(screen: DeviceScreen, provider_label: str) -> None:
    """Try duplicate provider rows in hierarchy order until Downloads is visible."""
    count = screen.count_matching_text_nodes(provider_label, TextMatch.CONTAINS)
    for index in range(count):
        screen.tap_text(provider_label, TextMatch.CONTAINS, index=index)
        try:
            _wait_for_visible_text(
                screen,
                lambda visible: any(
                    label in _DOWNLOAD_FOLDER_LABELS for label in visible
                ),
                lambda _visible: "Provider root did not show Download or Downloads",
                timeout=_PROVIDER_ROOT_TIMEOUT_SECONDS,
            )
            return
        except _VisibleTextTimeout:
            if index + 1 < count:
                screen.tap_text("Show roots", TextMatch.CONTAINS)
                _wait_for_label(screen, provider_label)

    visible = screen.visible_text()
    labels = ", ".join(visible[:12]) or "none"
    raise LiveError(
        f'No "{provider_label}" entry showed Download or Downloads '
        f"after trying {count} entries. "
        f"Visible labels: {labels}"
    )


def _select_fixture_folder(screen: DeviceScreen, folder_name: str) -> None:
    """Select the unique fixture folder only when its hierarchy row is actionable."""
    visible = screen.visible_text()
    matching_nodes = screen.matching_text_nodes(folder_name, TextMatch.EXACT)
    if len(matching_nodes) != 1 or not matching_nodes[0].actionable:
        labels = ", ".join(visible[:12]) or "none"
        candidates = "; ".join(
            text_node_diagnostic(node) for node in matching_nodes[:10]
        ) or "none"
        message = (
            "Android picker did not show one actionable exact fixture folder row"
            if len(matching_nodes) <= 1
            else "Android picker showed an ambiguous exact fixture folder row"
        )
        raise LiveError(
            f'{message} for "{folder_name}". Candidates: {candidates}. '
            f"Visible labels: {labels}"
        )

    node = matching_nodes[0]
    screen.tap_text(folder_name, TextMatch.EXACT, index=node.index)


def capture_picker_flow(
    screen: DeviceScreen, provider_label: str, remote_directory: str
) -> tuple[bytes, bytes, list[str]]:
    """Capture the picker and caller result while verifying the selected fixture."""
    _wait_for_label(screen, "Show roots")
    picker_image = screen.capture_png()
    folder_name = remote_directory.rsplit("/", 1)[-1]
    initial_visible = screen.visible_text()
    if not any(label in _DOWNLOAD_FOLDER_LABELS for label in initial_visible):
        screen.tap_text("Show roots", TextMatch.CONTAINS)
        _wait_for_label(screen, provider_label)
        _open_provider_root(screen, provider_label)
    _select_fixture_folder(screen, folder_name)
    _wait_for_label(screen, FIXTURE_FILENAME)
    screen.tap_text(FIXTURE_FILENAME, TextMatch.EXACT)
    visible = _wait_for_result(screen)
    return picker_image, screen.capture_png(), visible
