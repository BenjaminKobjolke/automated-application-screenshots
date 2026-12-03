"""Tests for foreground activity package parsing."""


def test_parse_foreground_package_reads_top_resumed_activity():
    from screenshot_tool.device_screen import parse_foreground_package

    output = (
        "topResumedActivity=ActivityRecord{1a2b u0 "
        "com.google.android.documentsui/com.android.documentsui.picker.PickActivity t12}"
    )

    assert parse_foreground_package(output) == "com.google.android.documentsui"


def test_parse_foreground_package_reads_older_resumed_activity_form():
    from screenshot_tool.device_screen import parse_foreground_package

    output = "mResumedActivity: ActivityRecord{123 u0 com.example.app/.Main t4}"

    assert parse_foreground_package(output) == "com.example.app"


def test_parse_foreground_package_returns_none_without_activity():
    from screenshot_tool.device_screen import parse_foreground_package

    assert parse_foreground_package("no resumed activity") is None
