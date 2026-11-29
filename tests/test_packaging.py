"""
Unit tests for Priority 1, 5, 6: Windows Packaging, Distribution, Installer,
and Uninstaller Safety verification.
"""
import json
import os
import shutil
import tempfile
import unittest
import winreg
from pathlib import Path

from installer_gui import (
    DEFAULT_INSTALL_DIR,
    REG_UNINSTALL_PATH,
    get_shell_folder,
    perform_install,
    register_in_add_remove,
)
from uninstaller import remove_registry, remove_shortcuts


class TestPackagingAndInstallation(unittest.TestCase):
    """Priority 1 & Priority 6: Clean installation, updates, and packaging."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.install_target = Path(self.tmp_dir.name) / "WitAnime Test Install"

    def tearDown(self):
        self.tmp_dir.cleanup()
        # Ensure test registry key is cleaned up
        remove_registry()

    def test_get_shell_folder_resolution(self):
        desktop = get_shell_folder("Desktop")
        programs = get_shell_folder("Programs")
        self.assertIsNotNone(desktop)
        self.assertIsNotNone(programs)
        self.assertTrue(desktop.exists())
        self.assertTrue(programs.exists())

    def test_clean_installation_and_file_verification(self):
        # Run perform_install targeting the test folder
        res = perform_install(self.install_target)
        self.assertTrue(res)

        # Check core files exist in destination
        self.assertTrue((self.install_target / "app.py").exists())
        self.assertTrue((self.install_target / "app_backend.py").exists())
        self.assertTrue((self.install_target / "witanime_gui.py").exists())
        self.assertTrue((self.install_target / "ui" / "index.html").exists())
        self.assertTrue((self.install_target / "ui" / "app.js").exists())
        self.assertTrue((self.install_target / "ui" / "styles.css").exists())
        self.assertTrue((self.install_target / "ui" / "icon.ico").exists())
        self.assertTrue((self.install_target / "launcher.py").exists())
        self.assertTrue((self.install_target / "uninstaller.py").exists())

    def test_update_preserves_existing_user_settings_and_db(self):
        """Priority 1 & 5: Never overwrite existing settings during update."""
        self.install_target.mkdir(parents=True, exist_ok=True)
        settings_path = self.install_target / "settings.json"
        db_path = self.install_target / "witanime_media.db"

        # Create pre-existing user settings
        custom_user_data = {"wizard_completed": True, "quality": "HD", "custom_key": "my_val"}
        settings_path.write_text(json.dumps(custom_user_data), encoding="utf-8")
        db_path.write_text("pre-existing sqlite database content")

        # Perform install over existing directory (simulating an application update)
        perform_install(self.install_target)

        # Verify settings.json was NOT overwritten or wiped out
        reloaded_settings = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(reloaded_settings["custom_key"], "my_val")
        self.assertEqual(reloaded_settings["quality"], "HD")
        self.assertTrue(reloaded_settings["wizard_completed"])

        # Verify database was preserved
        self.assertEqual(db_path.read_text(), "pre-existing sqlite database content")

    def test_registry_registration_and_removal(self):
        """Verify Windows Add/Remove Programs integration."""
        register_in_add_remove(self.install_target)

        # Verify registry entry
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_PATH) as k:
            display_name, _ = winreg.QueryValueEx(k, "DisplayName")
            version, _ = winreg.QueryValueEx(k, "DisplayVersion")
            location, _ = winreg.QueryValueEx(k, "InstallLocation")
            uninst, _ = winreg.QueryValueEx(k, "UninstallString")

            self.assertEqual(display_name, "WitAnime Downloader")
            self.assertEqual(version, "2.1.0")
            self.assertEqual(location, str(self.install_target))
            self.assertTrue(len(uninst) > 5)

        # Remove registry entry
        remove_registry()

        # Verify entry no longer exists
        with self.assertRaises(OSError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_PATH)


if __name__ == "__main__":
    unittest.main()
