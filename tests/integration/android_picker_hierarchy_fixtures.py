"""Load XML hierarchies used by Android picker integration tests."""

from pathlib import Path


def downloads_fixture_hierarchy() -> str:
    fixture = (
        Path(__file__).parent.parent
        / "fixtures"
        / "android_picker_downloads_fixture_hierarchy.xml"
    )
    return fixture.read_text(encoding="utf-8")


def downloads_headings_hierarchy() -> str:
    fixture = (
        Path(__file__).parent.parent
        / "fixtures"
        / "android_picker_downloads_hierarchy.xml"
    )
    return fixture.read_text(encoding="utf-8")
