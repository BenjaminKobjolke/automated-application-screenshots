"""Simulator settings come back after partial writes, failed reboots, kills and interrupts."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fake_simctl import PRO_UDID
from ios_media_helpers import Harness

ORIGINAL = {"AppleLanguages": ["en-DE", "de-DE"], "AppleLocale": "en_DE"}


def _state_file(tmp_path: Path) -> Path:
    return tmp_path / "simulator-locks" / f"{PRO_UDID}.display.json"


def test_a_partial_locale_write_is_still_restored(tmp_path: Path):
    harness = Harness(tmp_path)
    answer = harness.simctl.answer_default

    def spawn(call):
        if call[2:4] == ["defaults", "write"] and call[5] == "AppleLocale" and call[6] == "en_US":
            return 1, "", "timed out"  # the language was written, the region was not
        return answer(call)

    harness.simctl.handlers["spawn"] = spawn
    harness.batch().capture(harness.out)

    assert harness.simctl.global_defaults == ORIGINAL


def test_a_failed_reboot_is_repaired_before_restoring(tmp_path: Path):
    harness = Harness(tmp_path)
    answer = harness.simctl.answer_default
    boots = []

    def boot(call):
        boots.append(call)
        return (1, "", "boot failed") if len(boots) == 2 else answer(call)  # the reboot's boot

    harness.simctl.handlers["boot"] = boot
    harness.batch().capture(harness.out)

    assert len(boots) >= 3  # first boot, failed reboot, the restore's boot
    assert harness.simctl.global_defaults == ORIGINAL
    assert harness.calls("shutdown")  # booted by the run, shut down again
    assert not _state_file(tmp_path).exists()


def test_settings_left_by_a_killed_run_are_restored_by_the_next_run(tmp_path: Path):
    harness = Harness(tmp_path)
    state = _state_file(tmp_path)
    state.parent.mkdir(parents=True)
    state.write_text(
        json.dumps(
            {
                "appearance": "light",
                "content_size": "large",
                "languages": ["fr-FR"],
                "region": "fr_FR",
            }
        )
    )
    harness.simctl.global_defaults = {
        "AppleLanguages": ["de-DE"],
        "AppleLocale": "de_DE",
    }  # leftover

    harness.batch().capture(harness.out)

    assert harness.simctl.global_defaults == {"AppleLanguages": ["fr-FR"], "AppleLocale": "fr_FR"}
    assert not state.exists()


def test_keys_that_were_absent_are_deleted_again(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.global_defaults = {}

    harness.batch().capture(harness.out)

    assert harness.simctl.global_defaults == {}


def test_an_interrupt_during_restore_still_runs_every_step(tmp_path: Path):
    harness = Harness(tmp_path)
    answer = harness.simctl.answer_default
    calls = {"n": 0}

    def status_bar(call):
        if call[-1] == "clear":
            calls["n"] += 1
            raise KeyboardInterrupt  # e.g. the deadline firing during cleanup
        return answer(call)

    harness.simctl.handlers["status_bar"] = status_bar
    with pytest.raises(KeyboardInterrupt):
        harness.batch().capture(harness.out)

    assert calls["n"] == 1
    assert harness.simctl.global_defaults == ORIGINAL  # later steps still ran
    assert harness.calls("shutdown")
    assert _state_file(tmp_path).exists()  # not fully restored: kept for the next run
    assert os.environ["SCREENSHOT_TOOL_SIMULATOR_LOCKS"].endswith("simulator-locks")


def test_the_deadline_waits_until_every_restore_step_ran(tmp_path: Path):
    import signal

    harness = Harness(tmp_path)
    answer = harness.simctl.answer_default
    blocked = []

    def status_bar(call):
        if call[-1] == "clear":
            blocked.append(signal.SIGALRM in signal.pthread_sigmask(signal.SIG_BLOCK, set()))
        return answer(call)

    harness.simctl.handlers["status_bar"] = status_bar
    harness.batch().capture(harness.out)

    assert blocked == [True]
    assert signal.SIGALRM not in signal.pthread_sigmask(signal.SIG_BLOCK, set())


def test_a_deadline_during_restore_still_clears_the_saved_state(tmp_path: Path):
    import signal

    harness = Harness(tmp_path)
    answer = harness.simctl.answer_default

    def status_bar(call):
        if call[-1] == "clear":
            signal.raise_signal(signal.SIGALRM)  # held back until restore is done
        return answer(call)

    class Fired(BaseException):
        pass

    def on_alarm(_signum, _frame):
        raise Fired

    previous = signal.signal(signal.SIGALRM, on_alarm)
    try:
        harness.simctl.handlers["status_bar"] = status_bar
        with pytest.raises(Fired):
            harness.batch().capture(harness.out)
    finally:
        signal.signal(signal.SIGALRM, previous)

    assert not _state_file(tmp_path).exists()
    assert harness.simctl.global_defaults == ORIGINAL
