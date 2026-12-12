"""Safety tests for installer target identity and the exact release-asset contract."""
from pathlib import Path

import pytest

import installer_gui


def _release_assets():
    return [
        {"name": installer_gui.SETUP_EXE,
         "browser_download_url": f"https://github.com/{installer_gui.REPOSITORY}/releases/download/v2.1.1/{installer_gui.SETUP_EXE}"},
        {"name": installer_gui.PACKAGE_ASSET,
         "browser_download_url": f"https://github.com/{installer_gui.REPOSITORY}/releases/download/v2.1.1/{installer_gui.PACKAGE_ASSET}"},
        {"name": installer_gui.CHECKSUM_ASSET,
         "browser_download_url": f"https://github.com/{installer_gui.REPOSITORY}/releases/download/v2.1.1/{installer_gui.CHECKSUM_ASSET}"},
    ]


def test_release_requires_exactly_three_unique_assets():
    assets = installer_gui._asset_map({"assets": _release_assets()})
    assert set(assets) == {installer_gui.SETUP_EXE, installer_gui.PACKAGE_ASSET, installer_gui.CHECKSUM_ASSET}


def test_release_asset_contract_rejects_extra_or_duplicate_assets():
    with pytest.raises(RuntimeError, match="unexpected assets"):
        installer_gui._asset_map({"assets": _release_assets() + [{"name": "Source.zip"}]})
    with pytest.raises(RuntimeError, match="duplicate asset"):
        installer_gui._asset_map({"assets": _release_assets() + [_release_assets()[0]]})


def test_unrelated_default_folder_is_never_accepted_as_an_installation(tmp_path):
    target = tmp_path / "Programs" / "WitAnime Downloader"
    target.mkdir(parents=True)
    (target / "family-photos.txt").write_text("preserve", encoding="utf-8")
    with pytest.raises(RuntimeError, match="recognizable"):
        installer_gui.validate_install_target(target, registered=False)
    assert (target / "family-photos.txt").read_text(encoding="utf-8") == "preserve"


def test_known_legacy_installation_is_recognized_without_registry(tmp_path):
    target = tmp_path / "WitAnime Downloader"
    (target / "ui").mkdir(parents=True)
    (target / "app_backend.py").write_text('APP_VERSION = "2.1.1"\\n', encoding="utf-8")
    (target / "witanime_gui.py").write_text("# legacy GUI\\n", encoding="utf-8")
    (target / "witanime_dl.py").write_text("# downloader\\n", encoding="utf-8")
    (target / "ui" / "index.html").write_text("<html></html>", encoding="utf-8")
    assert installer_gui.is_known_installation(target)
    installer_gui.validate_install_target(target, registered=False)


def test_reparse_point_install_target_is_rejected(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    link = tmp_path / "Programs" / "WitAnime Downloader"
    link.parent.mkdir()
    try:
        link.symlink_to(source, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available in this environment")
    with pytest.raises(RuntimeError, match="symbolic link or junction"):
        installer_gui.validate_install_target(link, registered=True)


def test_registered_but_unrelated_folder_is_also_rejected(tmp_path):
    target = tmp_path / "Programs" / "WitAnime Downloader"
    target.mkdir(parents=True)
    (target / "important.txt").write_text("do not replace", encoding="utf-8")
    with pytest.raises(RuntimeError, match="recognizable"):
        installer_gui.validate_install_target(target, registered=True)
    assert (target / "important.txt").read_text(encoding="utf-8") == "do not replace"
