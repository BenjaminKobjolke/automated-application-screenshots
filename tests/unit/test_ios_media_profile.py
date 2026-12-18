"""Store-media profile validation."""

import copy
from pathlib import Path

import pytest
from ios_media_helpers import profile_data, write_profile

from screenshot_tool.ios_media_profile import ProfileError, load_profile


def _load(tmp_path: Path, data: dict, **kwargs):
    return load_profile(write_profile(tmp_path, data), **kwargs)


def test_valid_profile_resolves_bundle_relative_to_profile(tmp_path: Path):
    profile = _load(tmp_path, profile_data())

    assert profile.app_bundle == (tmp_path / "app" / "build" / "Runner.app").resolve()
    assert [locale.store_locale for locale in profile.locales] == ["en-US", "de-DE"]
    assert profile.locales[1].launch_args == ("-AppleLanguages", "(de)", "-AppleLocale", "de_DE")
    assert profile.device("APP_IPHONE_61").simulator == "Media Pro"
    assert profile.scenes[0].expected_text["de-DE"] == ("Morgenspaziergang",)
    assert profile.appearance == "light" and profile.status_bar_time == "9:41"


def test_simulator_override_replaces_the_profile_choice(tmp_path: Path):
    profile = _load(tmp_path, profile_data(), simulators={"APP_IPHONE_61": "Other Pro"})
    assert profile.device("APP_IPHONE_61").simulator == "Other Pro"


def _broken(change) -> dict:
    data = copy.deepcopy(profile_data())
    change(data)
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["devices"].update({"APP_IPHONE_61": {"simulator": "booted"}}), "not 'booted'"),
        (lambda d: d["devices"].update({"APP_WATCH": {"simulator": "x"}}), "unsupported slot"),
        (lambda d: d["app"].update({"app_bundle": "/Users/me/Runner.app"}), "no machine paths"),
        (lambda d: d["scenes"][0].update({"name": "Home"}), "must look like '01-home'"),
        (lambda d: d["scenes"].append(dict(d["scenes"][0])), "listed twice"),
        (lambda d: d["scenes"][1]["expected_text"].pop("de-DE"), "expected_text.de-DE"),
        (
            lambda d: d["locales"].update({"de_DE": {"language": "de", "region": "de_DE"}}),
            "App Store Connect locale",
        ),
        (
            lambda d: d["locales"].update({"de-AT": {"language": "de", "region": "de_AT"}}),
            "App Store Connect locale",
        ),
        (lambda d: d.update({"version": "../../escaped"}), "app version"),
        (lambda d: d.update({"version": "1"}), "app version"),
        (lambda d: d.pop("dedicated_simulator_prefix"), "dedicated_simulator_prefix"),
        (lambda d: d.update({"dedicated_simulator_prefix": "iPh"}), "4\\+ characters"),
        (lambda d: d.update({"dedicated_simulator_prefix": "iPhone 17"}), "default simulator"),
        (lambda d: d.update({"dedicated_simulator_prefix": "iPad"}), "default simulator"),
        (lambda d: d.update({"port": 0}), "AUTOMATION_HOST port"),
        (lambda d: d.update({"appearance": "auto"}), "light' or 'dark"),
        (lambda d: d.update({"upload": True}), "unknown profile keys: upload"),
        (
            lambda d: d.update(
                {"scenes": [dict(d["scenes"][0], name=f"{i:02d}-s") for i in range(11)]}
            ),
            "at most 10",
        ),
    ],
)
def test_invalid_profiles_are_refused(tmp_path: Path, change, message):
    with pytest.raises(ProfileError, match=message):
        _load(tmp_path, _broken(change))


def test_override_for_an_unknown_slot_is_refused(tmp_path: Path):
    with pytest.raises(ProfileError, match="not in the profile"):
        _load(tmp_path, profile_data(), simulators={"APP_IPHONE_67": "Max"})
