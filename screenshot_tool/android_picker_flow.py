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


def _select_download_folder(screen: DeviceScreen) -> None:
    """Select the sole exact Download folder node in an actionable hierarchy row."""
    visible = screen.visible_text()
    matching_nodes = [
        (label, node)
        for label in _DOWNLOAD_FOLDER_LABELS
        for node in screen.matching_text_nodes(label, TextMatch.EXACT)
    ]
    matching_rows = [
        (label, node) for label, node in matching_nodes if node.actionable
    ]
    if len(matching_rows) != 1:
        labels = ", ".join(visible[:12]) or "none"
        candidates = "; ".join(
            f'{label}: {text_node_diagnostic(node)}'
            for label, node in matching_nodes[:10]
        ) or "none"
        message = (
            "Android picker did not show an actionable exact Download or "
            "Downloads folder row"
            if not matching_rows
            else "Android picker showed an ambiguous Download or Downloads folder row"
        )
        raise LiveError(
            f"{message}. Candidates: {candidates}. Visible labels: {labels}"
        )

    label, node = matching_rows[0]
    screen.tap_text(label, TextMatch.EXACT, index=node.index)


def capture_picker_flow(
    screen: DeviceScreen, provider_label: str, remote_directory: str
) -> tuple[bytes, bytes, list[str]]:
    """Capture the picker and caller result while verifying the selected fixture."""
    _wait_for_label(screen, "Show roots")
    picker_image = screen.capture_png()
    screen.tap_text("Show roots", TextMatch.CONTAINS)
    _wait_for_label(screen, provider_label)
    _open_provider_root(screen, provider_label)
    _select_download_folder(screen)
    folder_name = remote_directory.rsplit("/", 1)[-1]
    _wait_for_label(screen, folder_name)
    screen.tap_text(folder_name, TextMatch.EXACT)
    _wait_for_label(screen, FIXTURE_FILENAME)
    screen.tap_text(FIXTURE_FILENAME, TextMatch.EXACT)
    visible = _wait_for_result(screen)
    return picker_image, screen.capture_png(), visible
