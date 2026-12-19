from contextlib import contextmanager
from threading import Event, Thread
from time import sleep

from screenshot_tool import windows_dll_search


def test_guard_resets_confirmed_bundle_and_restores_directory(monkeypatch, tmp_path):
    bundle = tmp_path / "fman"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    calls = []

    class Api:
        def get_dll_directory(self):
            calls.append("get")
            return str(bundle)

        def set_dll_directory(self, value):
            calls.append(value)

    monkeypatch.setattr(windows_dll_search, "_windows_api", lambda: Api())
    with windows_dll_search.emulator_dll_search_guard():
        assert calls == ["get", None]
    assert calls == ["get", None, str(bundle)]


def test_guard_leaves_unrelated_directory_untouched(monkeypatch):
    calls = []

    class Api:
        def get_dll_directory(self):
            return r"C:\Windows\System32"

        def set_dll_directory(self, value):
            calls.append(value)

    monkeypatch.setattr(windows_dll_search, "_windows_api", lambda: Api())
    with windows_dll_search.emulator_dll_search_guard():
        pass
    assert calls == []


def test_guard_serializes_process_global_changes(monkeypatch, tmp_path):
    bundle = tmp_path / "fman"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    entered = Event()
    release = Event()
    calls = []

    class Api:
        def get_dll_directory(self):
            calls.append("get")
            return str(bundle)

        def set_dll_directory(self, value):
            calls.append(value)

    monkeypatch.setattr(windows_dll_search, "_windows_api", lambda: Api())

    def first():
        with windows_dll_search.emulator_dll_search_guard():
            entered.set()
            release.wait(2)

    thread = Thread(target=first)
    thread.start()
    assert entered.wait(1)
    second = Thread(target=lambda: _enter_guard())
    monkeypatch.setattr(windows_dll_search, "emulator_dll_search_guard", windows_dll_search.emulator_dll_search_guard)
    second.start()
    sleep(0.05)
    assert calls == ["get", None]
    release.set()
    thread.join(1)
    second.join(1)
    assert calls == ["get", None, str(bundle), "get", None, str(bundle)]


def _enter_guard():
    with windows_dll_search.emulator_dll_search_guard():
        pass
