import unittest
from types import SimpleNamespace
from unittest.mock import patch
import updater


class UpdaterTests(unittest.TestCase):
    def release(self, tag="v2.2.0", assets=None):
        if assets is None:
            assets = [
            {"name": updater.SETUP_EXE, "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/{tag}/{updater.SETUP_EXE}"},
            {"name": updater.PACKAGE_ASSET, "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/{tag}/{updater.PACKAGE_ASSET}", "digest": "sha256:" + "a" * 64},
            {"name": updater.CHECKSUM_ASSET, "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/{tag}/{updater.CHECKSUM_ASSET}"},
        ]
        return {"tag_name": tag, "name": tag, "body": "Bug fixes", "html_url": f"https://github.com/{updater.REPOSITORY}/releases/tag/{tag}", "assets": assets, "draft": False, "prerelease": False}

    @patch.object(updater.requests, "get")
    def test_check_update_detects_release_with_required_assets(self, get):
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release(), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertTrue(result["ok"])
        self.assertTrue(result["available"])
        self.assertEqual(result["latest_version"], "v2.2.0")

    @patch.object(updater.requests, "get")
    def test_v212_is_detected_as_newer_than_v211(self, get):
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release("v2.1.2"), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.1")
        self.assertTrue(result["ok"])
        self.assertTrue(result["available"])
        self.assertEqual(result["latest_version"], "v2.1.2")

    @patch.object(updater.requests, "get")
    def test_current_version_does_not_show_update(self, get):
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release("v2.1.0"), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertTrue(result["ok"])
        self.assertFalse(result["available"])

    @patch.object(updater.requests, "get")
    def test_missing_package_or_checksum_fails_closed(self, get):
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release(assets=[]), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertFalse(result["ok"])
        self.assertFalse(result["available"])

    @patch.object(updater.requests, "get")
    def test_prerelease_like_tag_is_rejected_even_if_github_flag_is_missing(self, get):
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release("v2.2.0-rc1"), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertFalse(result["ok"])
        self.assertFalse(result["available"])

    @patch.object(updater.requests, "get")
    def test_unexpected_release_asset_fails_closed(self, get):
        release = self.release()
        release["assets"].append({"name": "Source.zip", "browser_download_url": "https://example.invalid/Source.zip"})
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: release, raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertFalse(result["ok"])
        self.assertIn("unexpected asset", result["error"])

    @patch.object(updater.requests, "get")
    def test_release_url_must_be_https_and_expected_repo(self, get):
        bad = [{"name": updater.SETUP_EXE, "browser_download_url": "https://github.com/x/y/setup.exe"},
               {"name": updater.PACKAGE_ASSET, "browser_download_url": "https://evil.example/app.zip"},
               {"name": updater.CHECKSUM_ASSET, "browser_download_url": "https://github.com/x/y/checksum"}]
        get.return_value = SimpleNamespace(status_code=200, headers={}, json=lambda: self.release(assets=bad), raise_for_status=lambda: None)
        result = updater.check_for_update("2.1.0")
        self.assertFalse(result["ok"])
        self.assertIn("untrusted URL", result["error"])


    def test_development_mode_cannot_launch_the_updater(self):
        import os
        old = os.environ.pop("WITDL_MANAGED_INSTALL", None)
        try:
            result = updater.download_and_launch_update({"latest_version": "v2.2.0"}, "2.1.1")
            self.assertFalse(result["ok"])
            self.assertIn("development/source mode", result["error"])
        finally:
            if old is not None:
                os.environ["WITDL_MANAGED_INSTALL"] = old

if __name__ == "__main__":
    unittest.main()
