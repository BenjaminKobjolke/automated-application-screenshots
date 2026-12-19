"""Guard Windows' process-global DLL directory while creating emulator processes."""

from __future__ import annotations

import ctypes
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from screenshot_tool.emulator_launch_environment import build_emulator_environment

_LOCK = threading.RLock()


class _WindowsApi:
    def __init__(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._get = kernel32.GetDllDirectoryW
        self._get.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar)]
        self._get.restype = ctypes.c_uint32
        self._set = kernel32.SetDllDirectoryW
        self._set.argtypes = [ctypes.c_wchar_p]
        self._set.restype = ctypes.c_int

    def get_dll_directory(self) -> str:
        size = self._get(0, None)
        if not size:
            # GetDllDirectoryW returns zero when no custom directory is set.
            return ""
        buffer = ctypes.create_unicode_buffer(size + 1)
        if not self._get(len(buffer), buffer):
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)
        return buffer.value

    def set_dll_directory(self, value: str | None) -> None:
        if not self._set(value):
            raise ctypes.WinError(ctypes.get_last_error())


def _windows_api() -> _WindowsApi:
    if os.name != "nt":
        raise OSError("Windows DLL directory APIs are unavailable")
    return _WindowsApi()


def _is_confirmed_bundle(directory: str) -> bool:
    cleaned = build_emulator_environment({"PATH": directory}, platform="nt")
    return not cleaned


@contextmanager
def emulator_dll_search_guard() -> Iterator[str]:
    """Clear a verified FMAN DLL directory during process creation; yield the original one."""
    if os.name != "nt":
        yield ""
        return
    with _LOCK:
        api = _windows_api()
        original = api.get_dll_directory()
        if not original or not _is_confirmed_bundle(original):
            yield original
            return
        api.set_dll_directory(None)
        try:
            yield original
        finally:
            api.set_dll_directory(original)
