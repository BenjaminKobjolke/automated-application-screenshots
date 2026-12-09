"""Parse visible Android UI hierarchy nodes and their tap context."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass

from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

_BOUNDS_PATTERN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
_ACTIVITY_PATTERN = re.compile(
    r"ActivityRecord\{[^}]*?\bu\d+\s+([A-Za-z0-9_.]+)/[^\s}]+"
)


@dataclass(frozen=True)
class HierarchyNodeContext:
    """Useful identity and action attributes for one hierarchy element."""

    class_name: str
    resource_id: str
    text: str
    content_description: str
    clickable: str
    bounds: str


@dataclass(frozen=True)
class TextNode:
    """Visible label, device-pixel center, and match context for one UI node."""

    label: str
    center: tuple[int, int]
    index: int = 0
    actionable: bool = False
    ancestry: tuple[HierarchyNodeContext, ...] = ()


def parse_foreground_package(output: str) -> str | None:
    """Extract the package from a resumed activity in ``dumpsys activity`` output."""
    for line in output.splitlines():
        if not any(
            marker in line
            for marker in ("topResumedActivity=", "mResumedActivity:", "ResumedActivity:")
        ):
            continue
        match = _ACTIVITY_PATTERN.search(line)
        if match is not None:
            return match.group(1)
    return None


def extract_visible_text(xml: str) -> list[str]:
    """Return unique text and accessibility labels in an Android UI hierarchy."""
    root = _parse_hierarchy(xml)
    labels: list[str] = []
    seen: set[str] = set()
    for element in root.iter():
        for label in (element.attrib.get("text", ""), element.attrib.get("content-desc", "")):
            if label and label not in seen:
                seen.add(label)
                labels.append(label)
    return labels


def find_text_node(
    xml: str,
    text: str,
    match: TextMatch | None,
    index: int | None,
) -> TextNode:
    """Find one UI node by its text/content description and return its center."""
    visible, matched = matching_text_nodes(xml, text, match)
    if index is not None:
        if index >= len(matched):
            raise LiveError(_not_found_message(text, visible))
        return matched[index]
    if not matched:
        raise LiveError(_not_found_message(text, visible))
    if len(matched) > 1:
        labels = ", ".join(f'"{node.label}"' for node in matched[:10])
        raise LiveError(f'Multiple Android UI nodes match "{text}": {labels}; provide index')
    return matched[0]


def matching_text_nodes(
    xml: str, text: str, match: TextMatch | None
) -> tuple[list[tuple[str, tuple[int, int]]], list[TextNode]]:
    """Return visible labels and matching nodes in Android hierarchy order."""
    root = _parse_hierarchy(xml)
    visible: list[tuple[str, tuple[int, int]]] = []
    matched: list[TextNode] = []
    strategy = match or TextMatch.EXACT
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in root.iter():
        text_label = element.attrib.get("text", "")
        content_description = element.attrib.get("content-desc", "")
        label = text_label or content_description
        if not label:
            continue
        bounds = _BOUNDS_PATTERN.fullmatch(element.attrib.get("bounds", ""))
        if bounds is None:
            continue
        left, top, right, bottom = (int(value) for value in bounds.groups())
        center = ((left + right) // 2, (top + bottom) // 2)
        visible.append((label, center))
        candidates = (text_label, content_description)
        is_match = any(
            candidate == text if strategy is TextMatch.EXACT else text in candidate
            for candidate in candidates
            if candidate
        )
        if is_match:
            actionable = any(
                ancestor.attrib.get("clickable", "").lower() == "true"
                for ancestor in _ancestors(element, parents)
            )
            ancestry = tuple(
                _context_for(ancestor)
                for ancestor in _ancestors(element, parents)
                if ancestor.tag != "hierarchy"
            )
            matched.append(TextNode(label, center, len(matched), actionable, ancestry))
    return visible, matched


def text_node_diagnostic(node: TextNode) -> str:
    """Format a matched node's actionability and ancestry for safe error messages."""
    ancestry = ", ".join(_context_diagnostic(context) for context in node.ancestry)
    return f"index={node.index} actionable={str(node.actionable).lower()} ancestry=[{ancestry}]"


def _context_for(element: ET.Element) -> HierarchyNodeContext:
    """Keep the stable, useful attributes from one UI hierarchy element."""
    return HierarchyNodeContext(
        class_name=element.attrib.get("class", ""),
        resource_id=element.attrib.get("resource-id", ""),
        text=element.attrib.get("text", ""),
        content_description=element.attrib.get("content-desc", ""),
        clickable=element.attrib.get("clickable", "").lower(),
        bounds=element.attrib.get("bounds", ""),
    )


def _context_diagnostic(context: HierarchyNodeContext) -> str:
    """Format non-empty hierarchy attributes without losing their names."""
    attributes = [f"class={context.class_name}" if context.class_name else ""]
    for name, value in (
        ("resource-id", context.resource_id),
        ("text", context.text),
        ("content-desc", context.content_description),
    ):
        if value:
            attributes.append(f'{name}="{value}"')
    if context.clickable:
        attributes.append(f"clickable={context.clickable}")
    if context.bounds:
        attributes.append(f'bounds="{context.bounds}"')
    return ",".join(attribute for attribute in attributes if attribute)


def _parse_hierarchy(xml: str) -> ET.Element:
    try:
        return ET.fromstring(xml)
    except ET.ParseError as error:
        raise LiveError(f"Could not read Android UI hierarchy: {error}") from error


def _ancestors(
    element: ET.Element, parents: dict[ET.Element, ET.Element]
) -> Iterator[ET.Element]:
    """Yield a UI element followed by its parents, up to the hierarchy root."""
    current: ET.Element | None = element
    while current is not None:
        yield current
        current = parents.get(current)


def _not_found_message(text: str, visible: list[tuple[str, tuple[int, int]]]) -> str:
    """Describe a missing label and the visible labels available to the caller."""
    labels = ", ".join(f'"{label}"' for label, _ in visible[:10]) or "none"
    return f'No Android UI node matches "{text}". Visible labels: {labels}'
