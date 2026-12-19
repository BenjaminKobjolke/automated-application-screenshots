import subprocess
from contextlib import contextmanager
from unittest.mock import MagicMock

from screenshot_tool import emulator_process, windows_dll_search


def test_launch_passes_clean_environment_and_safe_cwd(monkeypatch, tmp_path):
    bundle = tmp_path / "fman"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    sdk_emulator = tmp_path / "sdk" / "emulator"
    sdk_emulator.mkdir(parents=True)
    process = MagicMock(spec=subprocess.Popen)
    runner = MagicMock()
    runner.Popen.return_value = process
    env = {"PATH": str(bundle), "ANDROID_HOME": str(tmp_path / "sdk"), "KEEP": "yes"}
    monkeypatch.setattr(emulator_process, "_cwd", lambda: str(bundle))
    monkeypatch.setattr(emulator_process, "emulator_dll_search_guard", lambda: _guard())

    result = emulator_process.launch_emulator(runner, [str(sdk_emulator / "emulator.exe")], env)

    assert result is process
    kwargs = runner.Popen.call_args.kwargs
    assert kwargs["env"] == {"ANDROID_HOME": env["ANDROID_HOME"], "KEEP": "yes"}
    assert kwargs["cwd"] == str(sdk_emulator)


def test_launch_cleans_bundle_known_only_from_the_dll_directory(monkeypatch, tmp_path):
    bundle = tmp_path / "fman"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    calls = []

    class Api:
        def get_dll_directory(self):
            return str(bundle / "_internal")

        def set_dll_directory(self, value):
            calls.append(value)

    monkeypatch.setattr(windows_dll_search, "_windows_api", lambda: Api())
    runner = MagicMock()
    # PYTHONHOME alone never identifies a bundle, so only the DLL directory can.
    env = {"PATH": str(tmp_path / "sdk"), "PYTHONHOME": str(bundle / "_internal")}

    emulator_process.launch_emulator(runner, ["emu"], env)

    assert runner.Popen.call_args.kwargs["env"] == {"PATH": str(tmp_path / "sdk")}
    assert calls == [None, str(bundle / "_internal")]


def test_launch_propagates_popen_failure_after_guard_cleanup(monkeypatch):
    runner = MagicMock()
    runner.Popen.side_effect = OSError("creation failed")
    state = []

    @contextmanager
    def guard():
        state.append("entered")
        try:
            yield
        finally:
            state.append("restored")

    monkeypatch.setattr(emulator_process, "emulator_dll_search_guard", guard)
    try:
        emulator_process.launch_emulator(runner, ["emu"], {"PATH": "clean"})
    except OSError as error:
        assert str(error) == "creation failed"
    else:
        raise AssertionError("Popen failure should propagate")
    assert state == ["entered", "restored"]


@contextmanager
def _guard():
    yield
