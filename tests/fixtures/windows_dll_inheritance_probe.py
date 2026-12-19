"""Child probe for inherited Windows DLL-directory state."""

from __future__ import annotations

import ctypes
import json
import os
import sys
from pathlib import Path


def dll_directory() -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_directory = kernel32.GetDllDirectoryW
    get_directory.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar)]
    get_directory.restype = ctypes.c_uint32
    size = get_directory(0, None)
    if not size:
        return ""
    buffer = ctypes.create_unicode_buffer(size + 1)
    get_directory(len(buffer), buffer)
    return buffer.value


def main() -> int:
    mode, output_name = sys.argv[1], sys.argv[2]
    output = Path(output_name)
    if mode == "intermediate":
        from screenshot_tool.emulator_process import launch_emulator

        grandchild = output.with_name("grandchild.json")
        process = launch_emulator(
            __import__("subprocess"),
            [sys.executable, str(Path(__file__).resolve()), "leaf", str(grandchild)],
            os.environ.copy(),
        )
        exit_code = process.wait(timeout=15)
        output.write_text(
            json.dumps({"dll_directory": dll_directory(), "grandchild_exit": exit_code}),
            encoding="utf-8",
        )
        return exit_code
    output.write_text(json.dumps({"dll_directory": dll_directory()}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
