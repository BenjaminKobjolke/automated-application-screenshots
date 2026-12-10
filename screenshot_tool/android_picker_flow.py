"""Navigate Android's system document picker and capture its result screen."""

from __future__ import annotations

import time
from collections.abc import Callable

from screenshot_tool.app_logger import AppLogger
from screenshot_tool.device_hierarchy import TextNode, text_node_diagnostic
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

FIXTURE_FILENAME = "sample.txt"
RESULT_PREFIX = "DOCUMENT_READ_OK:"
_RESULT_TIMEOUT_SECONDS = 30
_PROVIDER_ROOT_TIMEOUT_SECONDS = 10
_DOWNLOAD_FOLDER_LABELS = ("Download", "Downloads")
_ROOTS_LIST_ID_SUFFIX = ":id/roots_list"


def _labels_text(visible: list[str]) -> str:
    """Format the short label sample included in picker diagnostics."""
    return ", ".join(visible[:12]) or "none"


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
            f"visible labels: {_labels_text(visible)}"
        ),
    )


def _wait_for_label(screen: DeviceScreen, expected: str) -> None:
    """Wait until one visible UI label contains the requested text."""
    _wait_for_visible_text(
        screen,
        lambda visible: any(expected in label for label in visible),
        lambda visible: (
            f'Android picker did not show "{expected}" within 30 seconds; '
            f"visible labels: {_labels_text(visible)}"
        ),
    )


def _in_roots_drawer(node: TextNode) -> bool:
    return any(context.resource_id.endswith(_ROOTS_LIST_ID_SUFFIX) for context in node.ancestry)


def _drawer_entries(screen: DeviceScreen, provider_label: str) -> list[TextNode]:
    """Return provider rows in the roots drawer, not the app chips the open drawer covers."""
    return [
        node
        for node in screen.matching_text_nodes(provider_label, TextMatch.CONTAINS)
        if _in_roots_drawer(node)
    ]


def _wait_for_drawer_entries(screen: DeviceScreen, provider_label: str) -> list[TextNode]:
    """Wait until the open roots drawer lists at least one provider row."""
    entries: list[TextNode] = []

    def has_entries(_visible: list[str], found: list[TextNode] = entries) -> bool:
        found[:] = _drawer_entries(screen, provider_label)
        return bool(found)

    _wait_for_visible_text(
        screen,
        has_entries,
        lambda visible: (
            f'Android picker roots did not show "{provider_label}" within 30 seconds; '
            f"visible labels: {_labels_text(visible)}"
        ),
    )
    return entries


def _open_provider_root(screen: DeviceScreen, provider_label: str) -> None:
    """Open the first matching provider root with one actionable Download row."""
    entries = _wait_for_drawer_entries(screen, provider_label)
    count = len(entries)
    for position in range(count):
        if position:
            screen.tap_text("Show roots", TextMatch.CONTAINS)
            entries = _wait_for_drawer_entries(screen, provider_label)
            if position >= len(entries):
                break
        screen.tap_text(provider_label, TextMatch.CONTAINS, index=entries[position].index)
        download_rows: list[TextNode] = []

        def has_one_download_row(
            _visible: list[str], rows: list[TextNode] = download_rows
        ) -> bool:
            matching_rows = [
                node
                for label in _DOWNLOAD_FOLDER_LABELS
                for node in screen.actionable_text_nodes(label, TextMatch.EXACT)
                # A closing drawer still lists Android's own Downloads root.
                if not _in_roots_drawer(node)
            ]
            if len(matching_rows) != 1:
                return False
            rows[:] = matching_rows
            return True

        try:
            _wait_for_visible_text(
                screen,
                has_one_download_row,
                lambda _visible: (
                    "Provider root did not show one actionable Download or Downloads row"
                ),
                timeout=_PROVIDER_ROOT_TIMEOUT_SECONDS,
            )
            row = download_rows[0]
            screen.tap_text(row.label, TextMatch.EXACT, index=row.index)
            return
        except _VisibleTextTimeout:
            continue

    visible = screen.visible_text()
    labels = _labels_text(visible)
    raise LiveError(
        f'No "{provider_label}" entry showed Download or Downloads '
        f"after trying {count} entries. "
        f"Visible labels: {labels}"
    )


def _select_fixture_folder(screen: DeviceScreen, folder_name: str) -> None:
    """Select the unique actionable fixture row or fail closed."""
    visible = screen.visible_text()
    matching_nodes = screen.matching_text_nodes(folder_name, TextMatch.EXACT)
    if len(matching_nodes) != 1 or not matching_nodes[0].actionable:
        labels = _labels_text(visible)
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
    screen.tap_text("Show roots", TextMatch.CONTAINS)
    _open_provider_root(screen, provider_label)
    _select_fixture_folder(screen, folder_name)
    AppLogger.info(f"Picker after fixture folder tap: {_labels_text(screen.visible_text())}")
    _wait_for_label(screen, FIXTURE_FILENAME)
    screen.tap_text(FIXTURE_FILENAME, TextMatch.EXACT)
    visible = _wait_for_result(screen)
    return picker_image, screen.capture_png(), visible
