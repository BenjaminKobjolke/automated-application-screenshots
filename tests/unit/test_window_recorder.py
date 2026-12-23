"""Unit tests for the ffmpeg window recorder: its command line, frame pump and process handling."""

import subprocess
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from screenshot_tool import window_recorder
from screenshot_tool.capture import WindowCapture
from screenshot_tool.window_recorder import WindowRecorder, ffmpeg_command

HWND = 7
SIZE = (1400, 1001)
FRAME = b"bgr0" * 4


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(window_recorder.ffmpeg, "binary", lambda: "ffmpeg")
    # The fake takes are not real MP4s; say what a probe of them would find.
    monkeypatch.setattr(window_recorder, "_has_video", lambda _path: True)
    monkeypatch.setattr(WindowCapture, "client_size", lambda _hwnd: SIZE)
    monkeypatch.setattr(WindowCapture, "client_pixels", lambda _hwnd, _size: FRAME)


def test_command_reads_raw_frames_stamped_with_their_arrival_time():
    command = ffmpeg_command(SIZE, 30, Path("out.mp4"), None)

    assert command[0] == "ffmpeg"
    source = command[command.index("-f") : command.index("pipe:0") + 1]
    assert source == [
        "-f", "rawvideo", "-pix_fmt", "bgr0", "-video_size", "1400x1001", "-framerate", "30",
        "-use_wallclock_as_timestamps", "1", "-i", "pipe:0",
    ]  # fmt: skip
    assert "aac" not in command
    assert command[-1] == "out.mp4"


def test_command_writes_even_sized_constant_rate_h264():
    command = ffmpeg_command(SIZE, 30, Path("out.mp4"), None)

    # x264 with 4:2:0 chroma needs even sides; a window can have an odd one.
    assert command[command.index("-vf") + 1] == "crop=trunc(iw/2)*2:trunc(ih/2)*2"
    assert command[command.index("-fps_mode") + 1] == "cfr"
    assert command[command.index("-r") + 1] == "30"


def test_command_muxes_the_narration_at_its_own_pace():
    command = ffmpeg_command(SIZE, 30, Path("out.mp4"), Path("scene.wav"))

    audio = command.index("scene.wav")
    assert command[audio - 2 : audio] == ["-re", "-i"]
    assert command.index("pipe:0") < audio
    # -shortest buffers 10 s and cuts a live recording off early.
    assert "-shortest" not in command


def _process(returncode: int = 0, stderr: bytes = b"") -> MagicMock:
    proc = MagicMock(spec=subprocess.Popen)
    proc.stdin = MagicMock()
    proc.communicate.return_value = (b"", stderr)
    proc.returncode = returncode
    return proc


def _recorder(tmp_path, monkeypatch, proc, writes: bytes = b"video"):
    out = tmp_path / "demo.mp4"
    recorder = WindowRecorder(HWND, 200, out, None)

    def popen(command, **_kwargs):
        if writes:
            Path(command[-1]).write_bytes(writes)
        return proc

    monkeypatch.setattr(window_recorder.subprocess, "Popen", popen)
    return recorder, out


def test_frames_of_the_window_are_pumped_into_ffmpeg_until_the_take_ends(tmp_path, monkeypatch):
    proc = _process()
    first_frame = threading.Event()
    proc.stdin.write.side_effect = lambda _data: first_frame.set()
    recorder, _out = _recorder(tmp_path, monkeypatch, proc)

    assert recorder.start()
    assert first_frame.wait(timeout=5)
    assert recorder.finish()

    proc.stdin.write.assert_called_with(FRAME)
    # Closing the frame pipe is what ends the recording.
    proc.stdin.close.assert_called()


def test_a_clean_recording_replaces_the_take(tmp_path, monkeypatch):
    proc = _process()
    recorder, out = _recorder(tmp_path, monkeypatch, proc)
    out.write_bytes(b"old take")

    assert recorder.start()
    assert out.read_bytes() == b"old take"  # untouched while recording
    assert recorder.finish()

    proc.communicate.assert_called_once_with(timeout=window_recorder.STOP_TIMEOUT_S)
    assert out.read_bytes() == b"video"
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize(("returncode", "writes"), [(1, b"video"), (0, b"")])
def test_a_failed_recording_keeps_the_previous_take(tmp_path, monkeypatch, returncode, writes):
    recorder, out = _recorder(tmp_path, monkeypatch, _process(returncode, b"boom"), writes)
    out.write_bytes(b"old take")

    assert recorder.start()
    assert not recorder.finish()

    assert out.read_bytes() == b"old take"


def test_a_take_without_video_is_a_failure(tmp_path, monkeypatch, caplog):
    recorder, out = _recorder(tmp_path, monkeypatch, _process(0, b"nothing to encode"))
    monkeypatch.setattr(window_recorder, "_has_video", lambda _path: False)
    out.write_bytes(b"old take")

    assert recorder.start()
    with caplog.at_level("ERROR"):
        assert not recorder.finish()

    assert out.read_bytes() == b"old take"
    assert "no video" in caplog.text
    assert "nothing to encode" in caplog.text


def test_a_take_that_cannot_replace_an_open_file_is_kept_beside_it(tmp_path, monkeypatch, caplog):
    # A player holding demo.mp4 open: Windows refuses to replace it.
    recorder, out = _recorder(tmp_path, monkeypatch, _process())
    out.write_bytes(b"old take")

    def refuse(_self, _target):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(Path, "replace", refuse)

    assert recorder.start()
    with caplog.at_level("ERROR"):
        assert not recorder.finish()

    assert out.read_bytes() == b"old take"
    assert (tmp_path / "demo.recording.mp4").read_bytes() == b"video"
    assert "demo.recording.mp4" in caplog.text


def test_has_video_asks_ffmpeg_for_the_first_video_frame(monkeypatch):
    monkeypatch.undo()  # the real probe, with only ffmpeg itself faked
    calls: list[list[str]] = []
    monkeypatch.setattr(window_recorder.ffmpeg, "run", lambda args: calls.append(args))
    assert window_recorder._has_video(Path("take.mp4"))
    assert calls[0][calls[0].index("-map") + 1] == "0:v:0"

    def fail(_args):
        raise RuntimeError("Stream map '0:v:0' matches no streams.")

    monkeypatch.setattr(window_recorder.ffmpeg, "run", fail)
    assert not window_recorder._has_video(Path("take.mp4"))


def test_an_encoder_that_will_not_stop_is_killed(tmp_path, monkeypatch):
    proc = _process()
    proc.communicate.side_effect = [subprocess.TimeoutExpired("ffmpeg", 1), (b"", b"")]
    recorder, _out = _recorder(tmp_path, monkeypatch, proc)

    assert recorder.start()
    assert not recorder.finish()

    proc.kill.assert_called_once()


def test_an_encoder_that_cannot_start_is_reported(tmp_path, monkeypatch):
    recorder = WindowRecorder(HWND, 30, tmp_path / "demo.mp4", None)

    def popen(*_args, **_kwargs):
        raise OSError("no ffmpeg")

    monkeypatch.setattr(window_recorder.subprocess, "Popen", popen)

    assert not recorder.start()
    assert not recorder.finish()


def test_a_window_without_a_client_area_is_reported(tmp_path, monkeypatch):
    def no_size(_hwnd):
        raise RuntimeError("Invalid window dimensions: 0x0")

    monkeypatch.setattr(WindowCapture, "client_size", no_size)

    assert not WindowRecorder(HWND, 30, tmp_path / "demo.mp4", None).start()


def test_a_dead_encoder_stops_the_pump_instead_of_raising(tmp_path, monkeypatch):
    proc = _process(returncode=1, stderr=b"boom")
    proc.stdin.write.side_effect = BrokenPipeError()
    recorder, _out = _recorder(tmp_path, monkeypatch, proc)

    assert recorder.start()
    assert not recorder.finish()


def test_abort_reaps_a_running_encoder_and_is_harmless_afterwards(tmp_path, monkeypatch):
    proc = _process()
    recorder, _out = _recorder(tmp_path, monkeypatch, proc)

    assert recorder.start()
    recorder.abort()
    recorder.abort()

    proc.kill.assert_called_once()
