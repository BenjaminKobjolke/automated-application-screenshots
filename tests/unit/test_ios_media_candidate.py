"""Producer-side provenance: candidate record, framed digest and verification of an export."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fake_simctl import PRO_UDID
from ios_media_helpers import Harness, needs_posix_signals
from PIL import Image

from screenshot_tool import ios_media_cli
from screenshot_tool.ios_media_candidate import candidate_path, media_digest, verify_export
from screenshot_tool.ios_media_export import ExportError, export_run


@pytest.fixture
def exported(tmp_path: Path):
    harness = Harness(tmp_path)
    run = harness.batch().capture(harness.out).run_directory
    result = export_run(harness.profile(), run, tmp_path / "export")
    return harness, run, tmp_path / "export", result


def _framed(root: Path) -> str:
    """The digest recipe written out independently of the implementation."""
    sets = json.loads((root / "sets.json").read_text())
    digest = hashlib.sha256(b"gr-media-digest-1\n")
    for name in ["sets.json"] + [f for s in sets["sets"] for f in s["files"]]:
        data = (root / name).read_bytes()
        digest.update(name.encode() + b"\x00" + len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def test_fixed_test_vector():
    """A tiny export with known bytes. The updater's own ``lint --media`` reported the same
    value for these files on 2026-12-18 (consumer revision ea0c4b4)."""
    root = Path(__file__).parent / "data" / "media_digest_vector"
    assert media_digest(root / "sets.json") == _framed(root)
    assert media_digest(root / "sets.json") == (
        "9040e405f54bd9c1bbf640c51206e4dd96b3562d7fc45d0e000c6f7f4ec17048"
    )


def test_export_writes_an_unapproved_candidate_record_outside_the_media_folder(exported):
    harness, run, root, result = exported

    record = json.loads(result.candidate.read_text())

    assert result.candidate == candidate_path(root, "1.0.0")
    assert result.candidate.parent == root  # never inside media/<version>
    assert "owner approval not recorded" in record["status"]
    assert record["run_id"] == run.name
    assert (
        record["media_digest"]["value"] == result.media_digest == _framed(result.sets_file.parent)
    )
    assert record["environment"]["status_bar"]["time"] == "9:41"
    assert [s["files"][0] for s in record["sets"]][0] == "en-US/APP_IPHONE_61/01-home.png"
    assert set(record["files"]) == {
        f for s in json.loads(result.sets_file.read_text())["sets"] for f in s["files"]
    }


def test_verify_accepts_the_untouched_export(exported):
    harness, run, root, result = exported

    issues, digest = verify_export(harness.profile(), run, root)

    assert issues == [] and digest == result.media_digest


def test_verify_rejects_substituted_bytes_with_valid_dimensions(exported):
    harness, run, root, result = exported
    target = result.sets_file.parent / "de-DE/APP_IPHONE_61/01-home.png"
    image = Image.open(target).convert("RGB")
    image.putpixel((5, 5), (255, 0, 0))
    image.save(target)

    issues, digest = verify_export(harness.profile(), run, root)

    assert "de-DE/APP_IPHONE_61/01-home.png: bytes differ from the reviewed capture" in issues
    assert any("differs from the candidate record" in issue for issue in issues)
    assert digest != result.media_digest


def test_verify_rejects_a_reordered_or_extended_export(exported):
    harness, run, root, result = exported
    sets = json.loads(result.sets_file.read_text())
    sets["sets"][0]["files"].reverse()
    result.sets_file.write_text(json.dumps(sets))
    (result.sets_file.parent / "en-US/APP_IPHONE_61/99-extra.png").write_bytes(b"x")

    issues, _digest = verify_export(harness.profile(), run, root)

    assert any("differs from what the profile exports" in issue for issue in issues)
    assert "en-US/APP_IPHONE_61/99-extra.png: not listed in sets.json" in issues


def test_a_replaced_export_keeps_its_candidate_record(exported):
    harness, run, root, result = exported

    again = export_run(harness.profile(), run, root, replace=True)

    assert again.replaced is not None
    kept = root / f"{again.replaced.name}.candidate.json"  # beside the active record
    assert kept.is_file() and again.candidate.is_file()


def test_a_stray_candidate_record_blocks_a_fresh_export(exported):
    harness, run, root, result = exported
    other = root.parent / "other"
    other.mkdir()
    candidate_path(other, "1.0.0").write_text("{}")

    with pytest.raises(ExportError, match="exists without its export"):
        export_run(harness.profile(), run, other)
    assert not (other / "media").exists()  # refused before anything was written


def test_verify_reports_an_absent_unknown_file_without_crashing(exported):
    harness, run, root, result = exported
    sets = json.loads(result.sets_file.read_text())
    sets["sets"][0]["files"].append("en-US/APP_IPHONE_61/04-not-captured.png")
    result.sets_file.write_text(json.dumps(sets))

    issues, digest = verify_export(harness.profile(), run, root)

    assert "en-US/APP_IPHONE_61/04-not-captured.png: missing" in issues
    assert digest is None


def test_cli_verify_prints_the_digest(exported, caplog):
    harness, run, root, result = exported

    code = ios_media_cli.main(
        ["verify", "--profile", str(harness.profile_path), "--run", str(run), "--export", str(root)]
    )

    assert code == 0
    assert result.media_digest in caplog.text


def test_scoped_capture_reports_incomplete_not_failed(tmp_path: Path, monkeypatch, caplog):
    harness = Harness(tmp_path)
    monkeypatch.setattr(ios_media_cli, "SimulatorInventory", lambda: harness.batch()._inventory)
    monkeypatch.setattr(
        ios_media_cli,
        "MediaBatch",
        lambda profile, inventory: type(harness.batch())(profile, inventory, harness._server),
    )
    args = ["capture", "--profile", str(harness.profile_path), "--out", str(harness.out)]

    code = ios_media_cli.main([*args, "--locale", "en-US"])

    assert code == ios_media_cli.EXIT_INCOMPLETE == 3
    assert "Exit 3 = incomplete, not an error" in caplog.text
    harness.hidden = {"Heute"}
    assert ios_media_cli.main([*args, "--locale", "de-DE"]) == ios_media_cli.EXIT_PROBLEMS


@pytest.mark.parametrize("command", ["plan", "validate", "verify"])
def test_offline_commands_never_touch_a_simulator(exported, monkeypatch, command):
    harness, run, root, _result = exported

    def forbidden(*_args, **_kwargs):
        raise AssertionError("simctl must not run")

    monkeypatch.setattr("screenshot_tool.ios_simulator.run_simctl", forbidden)
    monkeypatch.setattr(ios_media_cli, "SimulatorInventory", forbidden)
    args = {
        "plan": [],
        "validate": ["--run", str(run)],
        "verify": ["--run", str(run), "--export", str(root)],
    }

    assert (
        ios_media_cli.main([command, "--profile", str(harness.profile_path), *args[command]]) == 0
    )


def test_the_updaters_own_test_vector():
    """MEDIA_CONTRACT.md's vector (updater 3e1e5b1): sets.json, a.png = b"AB", b.png = b"C"."""
    root = Path(__file__).parent / "data" / "media_digest_vector_updater"
    assert (root / "en-US/APP_IPHONE_61/a.png").read_bytes() == b"AB"
    assert media_digest(root / "sets.json") == (
        "f3810d407b652919048540045e9a8db69836d086f1c5570b8a0d3220db599ff9"
    )


@needs_posix_signals
def test_a_stuck_simulator_command_stops_at_its_deadline_and_cleans_up(tmp_path: Path, monkeypatch):
    import time

    from screenshot_tool.ios_media_deadline import DeadlineExceeded, deadline

    harness = Harness(tmp_path)

    def stuck(_call):
        time.sleep(30)  # a system call that never comes back
        return 0, "", ""

    harness.simctl.handlers["install"] = stuck
    with pytest.raises(DeadlineExceeded, match="0.02-minute deadline"):
        with deadline(0.02, "capture"):
            harness.batch().capture(harness.out)
    assert harness.calls("status_bar")[-1][-1] == "clear"  # display restored
    from screenshot_tool.ios_media_ownership import SimulatorLock

    with SimulatorLock(PRO_UDID, "next"):
        pass  # the lock was released


@needs_posix_signals
def test_an_inner_deadline_gives_the_outer_one_back():
    import signal
    import time

    from screenshot_tool.ios_media_deadline import DeadlineExceeded, deadline

    with deadline(10, "outer"):
        before, _ = signal.getitimer(signal.ITIMER_REAL)
        with deadline(5, "inner"):
            time.sleep(0.05)
        left, _ = signal.getitimer(signal.ITIMER_REAL)
        assert 300 < left < before - 0.04  # the outer timer, less the time spent inside
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)

    with pytest.raises(DeadlineExceeded, match="outer exceeded"), deadline(0.001, "outer"):
        with deadline(5, "inner"):
            time.sleep(0.1)  # the outer deadline passes in here
        time.sleep(5)


def test_cli_offers_a_deadline_for_simulator_commands():
    parser = ios_media_cli.build_parser()
    args = parser.parse_args(
        ["record", "--profile", "p", "--out", "o", "--slot", "s", "--locale", "l"]
    )
    assert args.deadline_minutes is None
    with pytest.raises(SystemExit):
        parser.parse_args(["plan", "--profile", "p", "--deadline-minutes", "1"])
