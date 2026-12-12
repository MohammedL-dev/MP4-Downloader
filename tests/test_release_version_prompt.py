import pytest

from publish_release import Stop, confirm_release_version


def test_confirm_next_patch_from_latest_release():
    prompts = []
    result = confirm_release_version("2.1.2", "2.1.2", lambda prompt: prompts.append(prompt) or "y")
    assert result == "2.1.3"
    assert "2.1.2 -> 2.1.3" in prompts[0]


def test_uses_local_version_if_already_newer_than_latest():
    prompts = []
    result = confirm_release_version("2.1.4", "2.1.2", lambda prompt: prompts.append(prompt) or "yes")
    assert result == "2.1.4"
    assert "Publish version 2.1.4" in prompts[0]


def test_first_release_uses_configured_version():
    result = confirm_release_version("2.1.2", None, lambda prompt: "y")
    assert result == "2.1.2"


def test_declining_cancels_without_selecting_version():
    with pytest.raises(Stop, match="Cancelled"):
        confirm_release_version("2.1.2", "2.1.2", lambda prompt: "n")


def test_empty_answer_defaults_to_cancel():
    with pytest.raises(Stop, match="Cancelled"):
        confirm_release_version("2.1.2", "2.1.2", lambda prompt: "")
