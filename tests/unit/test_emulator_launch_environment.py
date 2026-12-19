"""Tests for removing confirmed FMAN runtime paths from child environments."""

from pathlib import Path

from screenshot_tool.emulator_launch_environment import build_emulator_environment


def _bundle(root: Path) -> Path:
    (root / "_internal").mkdir(parents=True)
    (root / "fman.exe").touch()
    return root


def test_removes_bundle_paths_from_path_lists_and_runtime_overrides(tmp_path: Path):
    bundle = _bundle(tmp_path / "Fmän Bundle")
    unrelated = tmp_path / "other"
    unrelated.mkdir()
    source = {
        "pAtH": f'"{bundle}";{unrelated};{bundle / "_internal"}',
        "QT_PLUGIN_PATH": f"{bundle / '_internal'};{unrelated}",
        "QT_QPA_PLATFORM_PLUGIN_PATH": str(bundle / "_internal"),
        "QML2_IMPORT_PATH": str(unrelated),
        "PYTHONPATH": f"{unrelated};{bundle}",
        "QT_QPA_PLATFORM_PLUGIN_PATH_EXTRA": "preserve",
        "ANDROID_HOME": str(tmp_path / "sdk"),
        "OWNER_ID": "owner",
    }

    result = build_emulator_environment(source, platform="win32")

    assert result["pAtH"] == str(unrelated)
    assert result["QT_PLUGIN_PATH"] == str(unrelated)
    assert "QT_QPA_PLATFORM_PLUGIN_PATH" not in result
    assert result["QML2_IMPORT_PATH"] == str(unrelated)
    assert result["PYTHONPATH"] == str(unrelated)
    assert result["QT_QPA_PLATFORM_PLUGIN_PATH_EXTRA"] == "preserve"
    assert result["ANDROID_HOME"] == source["ANDROID_HOME"]
    assert result["OWNER_ID"] == "owner"
    assert source["pAtH"].startswith('"')


def test_finds_roots_from_dll_directory_and_verified_frozen_root(tmp_path: Path):
    bundle = _bundle(tmp_path / "bundle")
    assert build_emulator_environment({}, str(bundle), str(bundle), platform="win32") == {}


def test_sibling_prefix_is_not_removed_and_missing_or_clean_paths_are_unchanged(
    tmp_path: Path,
):
    bundle = _bundle(tmp_path / "fman")
    sibling = tmp_path / "fman-tools"
    sibling.mkdir()
    clean = {"PATH": str(sibling), "PYTHONPATH": ""}

    assert build_emulator_environment(clean, platform="win32") == clean
    assert build_emulator_environment({"PATH": str(tmp_path / "missing")}, platform="win32")[
        "PATH"
    ] == str(tmp_path / "missing")
    assert build_emulator_environment(
        {"PATH": str(sibling / ".." / "fman-tools")}, platform="win32"
    )["PATH"]
    assert bundle.exists()


def test_non_windows_environment_is_equivalent_copy():
    source = {"PATH": "/opt/fman/_internal", "QT_PLUGIN_PATH": "/opt/fman/plugins"}
    result = build_emulator_environment(source, platform="linux")

    assert result == source
    assert result is not source
