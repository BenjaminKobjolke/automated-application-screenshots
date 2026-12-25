"""Record a window straight to an MP4: PrintWindow frames piped into ffmpeg.

The frame recorder (``recorder.py``) keeps every frame in memory and exports at
a nominal rate, which suits short GIFs. A narrated scene needs the opposite:
real-time timestamps, 30 fps and a file that grows on disk.

The frames are the window's client area, painted by the app itself on request
(plain PrintWindow, not the compositor). So a take needs no visible screen: it
records while Windows is locked or the window is covered, and nothing else can
get into the picture. The title bar is not part of it.
"""

from __future__ import annotations

import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

from .app_logger import AppLogger
from .capture import WindowCapture
from .compose import ffmpeg

# How long ffmpeg gets to finish the file after the last frame.
STOP_TIMEOUT_S = 15.0


def ffmpeg_command(size: tuple[int, int], fps: int, out: Path, audio: Path | None) -> list[str]:
    """The ffmpeg call that encodes raw frames of ``size`` from stdin into ``out``.

    Frames are stamped with their arrival time, so the take plays at true speed
    whatever rate the grabbing reaches. With ``audio`` the narration is muxed in
    from the first frame on.
    """
    command = [
        ffmpeg.binary(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr0", "-video_size", f"{size[0]}x{size[1]}",
        "-framerate", str(fps), "-use_wallclock_as_timestamps", "1", "-i", "pipe:0",
    ]  # fmt: skip
    if audio is not None:
        # -re reads the file at its own pace, next to the live frames. Not
        # -shortest: its 10 s sync buffer cuts a live recording off early.
        command += ["-re", "-i", str(audio), "-c:a", "aac"]
    encode = [
        # x264 with 4:2:0 chroma needs even sides; a window can have an odd one.
        "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2",
        # veryfast: the encoder has to keep up in real time.
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        # cfr: a missed frame repeats the last one, so time stays true.
        "-fps_mode", "cfr", "-r", str(fps),
    ]  # fmt: skip
    return [*command, *encode, str(out)]


def _has_video(path: Path) -> bool:
    """Whether ``path`` holds at least one decodable video frame."""
    try:
        ffmpeg.run(["-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"])
    except RuntimeError:
        return False
    return True


class WindowRecorder:
    """One ffmpeg recording of a window. A take replaces ``out`` only when it succeeded."""

    def __init__(self, hwnd: int, fps: int, out: Path, audio: Path | None) -> None:
        self._hwnd = hwnd
        self._fps = fps
        self._out = out
        self._audio = audio
        # Recorded beside the take, so a failed retake leaves the last good one.
        self._partial = out.with_name(f"{out.stem}.recording{out.suffix}")
        self._proc: subprocess.Popen[bytes] | None = None
        self._pump: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> bool:
        """Start recording; False (and logged) when it cannot be started."""
        self._partial.unlink(missing_ok=True)
        try:
            # Fixed for the whole take: a raw stream cannot change its frame size.
            size = WindowCapture.client_size(self._hwnd)
            command = ffmpeg_command(size, self._fps, self._partial, self._audio)
            AppLogger.debug(" ".join(command))
            self._proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except (OSError, RuntimeError) as error:
            AppLogger.error(f"Could not start the ffmpeg recording: {error}")
            return False
        self._pump = threading.Thread(target=self._pump_frames, args=(self._proc, size), daemon=True)
        self._pump.start()
        return True

    def _pump_frames(self, proc: subprocess.Popen[bytes], size: tuple[int, int]) -> None:
        """Grab the window at the frame rate and hand each frame to ffmpeg."""
        assert proc.stdin is not None
        interval = 1.0 / self._fps
        next_tick = time.perf_counter()
        while not self._stop.is_set():
            pixels = WindowCapture.client_pixels(self._hwnd, size)
            if pixels is not None:  # a failed grab: ffmpeg repeats the last frame
                try:
                    proc.stdin.write(pixels)
                except OSError:
                    return  # ffmpeg is gone; finish() reports why
            next_tick += interval
            delay = next_tick - time.perf_counter()
            if delay > 0:
                self._stop.wait(delay)
            else:
                # Grabbing slower than fps: skip missed ticks instead of drifting
                next_tick = time.perf_counter()

    def finish(self) -> bool:
        """Stop recording and keep the take; False (and logged) when it is unusable."""
        proc = self._end_frames()
        if proc is None:
            return False
        try:
            # The closed frame pipe ends the video; ffmpeg then finishes the file.
            _, stderr = proc.communicate(timeout=STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            AppLogger.error(f"ffmpeg did not finish within {STOP_TIMEOUT_S:.0f}s; killed it.")
            return self._discard()
        tail = "\n".join(stderr.decode("utf-8", "replace").strip().splitlines()[-12:])
        failed = (
            proc.returncode or not self._partial.is_file() or not self._partial.stat().st_size
        )
        if failed:
            AppLogger.error(f"ffmpeg recording failed ({proc.returncode}):\n{tail}")
            return self._discard()
        if not _has_video(self._partial):
            AppLogger.error(f"ffmpeg recorded no video: no frame of the window arrived.\n{tail}")
            return self._discard()
        try:
            self._partial.replace(self._out)
        except OSError as error:
            # Typically a player that still has the previous take open.
            AppLogger.error(
                f"Could not replace {self._out} ({error}). The new take is kept as {self._partial}"
            )
            return False
        AppLogger.info(f"  {self._out}")
        return True

    def abort(self) -> None:
        """Reap a recording that was never finished (the run failed on the way)."""
        proc = self._end_frames()
        if proc is not None:
            proc.kill()
            proc.communicate()
            self._discard()

    def _end_frames(self) -> subprocess.Popen[bytes] | None:
        """Stop the pump and close the frame pipe; the process, if one is running."""
        proc, self._proc = self._proc, None
        if proc is None:
            return None
        self._stop.set()
        if self._pump is not None:
            self._pump.join(timeout=5)
        if proc.stdin is not None:
            with suppress(OSError):
                proc.stdin.close()
        return proc

    def _discard(self) -> bool:
        self._partial.unlink(missing_ok=True)
        return False
