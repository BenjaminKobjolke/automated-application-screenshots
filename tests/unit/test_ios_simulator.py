"""Exact simulator selection, ownership-aware boot and atomic native capture."""

import os
from pathlib import Path

import pytest
from fake_simctl import PRO_UDID, RUNTIME, FakeSimctl, device
from PIL import Image

from screenshot_tool.ios_simulator import SimulatorError, SimulatorInventory
from screenshot_tool.ios_simulator_device import SimulatorDeviceControl

OTHER_UDID = "0012F75E-D463-4FF7-A5C8-138328841C1F"


def test_resolve_by_exact_name_and_by_udid():
    inventory = SimulatorInventory(FakeSimctl())
    assert inventory.resolve("Media Pro").udid == PRO_UDID
    assert inventory.resolve(PRO_UDID.lower()).name == "Media Pro"
    assert inventory.resolve("Media Pro").runtime_version == "26.3"


@pytest.mark.parametrize("selector", ["booted", "BOOTED", "", "Media"])
def test_resolve_refuses_generic_or_partial_selection(selector):
    with pytest.raises(SimulatorError):
        SimulatorInventory(FakeSimctl()).resolve(selector)


def test_resolve_refuses_ambiguous_names_and_lists_candidates():
    fake = FakeSimctl({RUNTIME: [device(PRO_UDID, "Twin"), device(OTHER_UDID, "Twin")]})
    with pytest.raises(SimulatorError, match="2 simulators are named 'Twin'") as error:
        SimulatorInventory(fake).resolve("Twin")
    assert OTHER_UDID in str(error.value)


def test_resolve_refuses_unavailable_device():
    fake = FakeSimctl({RUNTIME: [device(PRO_UDID, "Old", available=False)]})
    with pytest.raises(SimulatorError, match="unavailable"):
        SimulatorInventory(fake).resolve("Old")


def test_non_ios_runtimes_are_not_candidates():
    fake = FakeSimctl(
        {"com.apple.CoreSimulator.SimRuntime.watchOS-11-0": [device(PRO_UDID, "Watch")]}
    )
    with pytest.raises(SimulatorError, match="no iOS simulator"):
        SimulatorInventory(fake).resolve("Watch")


def test_unreadable_listing_is_an_error():
    fake = FakeSimctl()
    fake.handlers["list"] = lambda _call: (0, "not json", "")
    with pytest.raises(SimulatorError, match="unreadable"):
        SimulatorInventory(fake).devices()


def _control(fake: FakeSimctl, state: str = "Shutdown") -> SimulatorDeviceControl:
    fake.devices[RUNTIME][0]["state"] = state
    return SimulatorDeviceControl(SimulatorInventory(fake).resolve("Media Pro"), fake)


def test_boot_reports_ownership_and_waits_for_readiness():
    fake = FakeSimctl()
    assert _control(fake).boot(timeout=5) is True
    assert fake.calls[-2:] == [["boot", PRO_UDID], ["bootstatus", PRO_UDID, "-b"]]


def test_booted_device_is_reused_without_taking_ownership():
    fake = FakeSimctl()
    assert _control(fake, "Booted").boot(timeout=5) is False
    assert ["boot", PRO_UDID] not in fake.calls


def test_boot_race_with_another_booter_is_not_owned():
    fake = FakeSimctl()
    fake.handlers["boot"] = lambda _c: (149, "", "Unable to boot device in current state: Booted")
    assert _control(fake).boot(timeout=5) is False


def test_failed_readiness_is_an_error():
    fake = FakeSimctl()
    fake.handlers["bootstatus"] = lambda _c: (1, "", "device failed to boot")
    with pytest.raises(SimulatorError, match="boot readiness"):
        _control(fake).boot(timeout=5)


def test_launch_returns_pid_and_restarts_running_instance():
    fake = FakeSimctl()
    pid = _control(fake).launch("de.example.app", ["-AppleLanguages", "(de)"])
    assert pid == os.getpid()
    assert fake.calls[-1][:3] == ["launch", "--terminate-running-process", PRO_UDID]


def test_screenshot_is_atomic_and_opaque(tmp_path: Path):
    fake = FakeSimctl()
    target = _control(fake).screenshot(tmp_path / "raw" / "home.png")
    with Image.open(target) as image:
        assert image.size == (1206, 2622)
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == (20, 40, 60)
    # The full rectangular display, without the rounded device-corner mask.
    assert "--mask=ignored" in fake.calls[-1]
    assert sorted(p.name for p in target.parent.iterdir()) == ["home.png"]


def test_screenshot_with_transparent_pixels_is_refused(tmp_path: Path):
    target = tmp_path / "home.png"
    target.write_bytes(b"previous good")
    fake = FakeSimctl()
    fake.screenshot_alpha = 0
    with pytest.raises(SimulatorError, match="not fully opaque"):
        _control(fake).screenshot(target)
    assert target.read_bytes() == b"previous good"
    assert [p.name for p in tmp_path.iterdir()] == ["home.png"]


def test_failed_screenshot_keeps_previous_file_and_leaves_no_partial(tmp_path: Path):
    target = tmp_path / "home.png"
    target.write_bytes(b"previous good")
    fake = FakeSimctl()
    fake.handlers["io"] = lambda call: (Path(call[-1]).write_bytes(b"\x89PNG broken") and 0, "", "")
    with pytest.raises(SimulatorError, match="readable PNG"):
        _control(fake).screenshot(target)
    assert target.read_bytes() == b"previous good"
    assert [p.name for p in tmp_path.iterdir()] == ["home.png"]


def test_simctl_failure_is_reported_with_step_and_device():
    fake = FakeSimctl()
    fake.handlers["install"] = lambda _c: (1, "", "app bundle not found")
    with pytest.raises(SimulatorError, match="install on Media Pro failed: app bundle not found"):
        _control(fake).install(Path("missing.app"))


def test_appearance_rejects_unknown_style():
    with pytest.raises(SimulatorError):
        _control(FakeSimctl()).set_appearance("sepia")


def test_failed_readiness_after_an_owned_boot_shuts_the_device_down():
    fake = FakeSimctl()
    fake.handlers["bootstatus"] = lambda _c: (1, "", "timed out")
    with pytest.raises(SimulatorError, match="boot readiness"):
        _control(fake).boot(5)
    assert fake.calls[-1] == ["shutdown", PRO_UDID]


def test_readiness_wait_on_a_reused_device_never_boots_it():
    fake = FakeSimctl()
    _control(fake, "Booted").boot(5)
    assert fake.calls[-1] == ["bootstatus", PRO_UDID]
