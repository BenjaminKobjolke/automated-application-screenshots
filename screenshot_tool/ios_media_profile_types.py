"""Typed scene values shared by media profile loading and scene validation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class MediaScene:
    """One store screenshot: the app screen and the text that proves it is showing."""

    name: str
    screen: str
    expected_text: Mapping[str, tuple[str, ...]]
    section: str | None = None
