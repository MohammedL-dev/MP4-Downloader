"""Regression checks for the review-first Git backup allowlist and push gate."""
import subprocess
from pathlib import Path
from unittest.mock import patch

import git_backup_safety as safety


def test_private_media_archives_and_screenshot_paths_are_rejected():
    for name in ("movie.mkv", "download.mp4", "backup.zip", "archive.7z", "screenshot_001.png",
                 "screenshots/capture.png", "downloads/episode.mkv", "browser_profile/Cookies",
                 "witanime_media.db-wal", "session.sqlite-shm", "api.pem", "id_ed25519",
                 ".npmrc", "client.credentials", "PROGRESS_HANDOVER.md", "uninstall.spec"):
        assert safety.is_private_path(name), name


def test_only_explicit_sources_and_selected_ui_files_are_allowed():
    assert safety.allowed_path("app.py")
    assert safety.allowed_path("ui/app.js")
    assert safety.allowed_path("tests/test_backend.py")
    assert safety.allowed_path("qa/safety_audit.py")
    assert not safety.allowed_path("tests/fixtures/private_token.txt")
    assert not safety.allowed_path("qa/reports/last_run.md")
    assert safety.allowed_path("profiles.py")
    assert safety.allowed_path("RELEASE_NOTES_v2.1.2.md")
    assert safety.allowed_path("cleanup-reviewed-orphans.ps1")
    assert safety.is_private_path("profile.json")
    assert not safety.allowed_path("random.py")
    assert not safety.allowed_path("downloads/movie.mkv")
    assert not safety.allowed_path("python/python.exe")
    assert not safety.allowed_path("PROGRESS_HANDOVER.md")


def _git(cwd: Path, *args: str):
    return subprocess.run(["git", *args], cwd=cwd, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout.decode("utf-8", "replace").strip()

def _repo_pair(tmp_path: Path):
    repo = tmp_path / "repo"; remote = tmp_path / "remote.git"
    repo.mkdir()
    _git(tmp_path, "init", "--bare", str(remote))
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "remote", "add", "origin", str(remote))
    (repo / "app.py").write_text("print('safe')\n", encoding="utf-8")
    _git(repo, "add", "app.py"); _git(repo, "commit", "-m", "base")
    _git(repo, "push", "-u", "origin", "main")
    return repo

def test_outgoing_history_catches_private_file_even_when_deleted_later(tmp_path):
    repo = _repo_pair(tmp_path)
    (repo / "movie.mkv").write_bytes(b"private media")
    _git(repo, "add", "movie.mkv"); _git(repo, "commit", "-m", "accidental media")
    (repo / "movie.mkv").unlink()
    _git(repo, "add", "-A"); _git(repo, "commit", "-m", "remove media")
    with patch.object(safety, "ROOT", repo):
        commits, paths, issues = safety.audit_outgoing_history()
    assert len(commits) == 2
    assert "movie.mkv" in paths
    assert any("non-allowlisted path movie.mkv" in item for item in issues)

def test_outgoing_deletion_of_old_binary_does_not_block_safe_untracking(tmp_path):
    repo = _repo_pair(tmp_path)
    (repo / "dist").mkdir()
    (repo / "dist" / "old.exe").write_bytes(b"old binary")
    _git(repo, "add", "dist/old.exe"); _git(repo, "commit", "-m", "old binary")
    _git(repo, "push", "origin", "main")
    (repo / "dist" / "old.exe").unlink(); (repo / "dist").rmdir()
    _git(repo, "add", "-A"); _git(repo, "commit", "-m", "untrack old binary")
    with patch.object(safety, "ROOT", repo):
        commits, paths, issues = safety.audit_outgoing_history()
    assert len(commits) == 1
    assert paths == []
    assert issues == []


def test_staged_source_scan_detects_machine_specific_windows_paths(tmp_path):
    repo = _repo_pair(tmp_path)
    candidate = repo / "safe.py"
    # Assemble the sample path so the repository's own scanner does not
    # mistake this test fixture literal for a real machine-specific path.
    sample_path = "C:/" + "Users/" + "SomeUser/" + "OneDrive/" + "Documents/" + "private-project"
    candidate.write_text(f'ROOT = "{sample_path}"\\n', encoding="utf-8")
    _git(repo, "add", "safe.py")
    with patch.object(safety, "ROOT", repo):
        assert safety.scan_staged_file("safe.py")


def test_review_workflow_can_untrack_private_file_without_deleting_local_copy(tmp_path):
    repo = _repo_pair(tmp_path)
    private_file = repo / "settings.json"
    private_file.write_text('{"private":"keep on this PC"}\\n', encoding="utf-8")
    _git(repo, "add", "settings.json")
    _git(repo, "commit", "-m", "accidentally track local settings")
    _git(repo, "push", "origin", "main")

    # Approve untracking, create the local cleanup commit, then decline the push.
    answers = iter(["y", "Remove tracked private settings", "y", "n"])
    with patch.object(safety, "ROOT", repo), patch("builtins.input", side_effect=lambda _="": next(answers)):
        result = safety.main([])

    assert result == 0
    assert private_file.is_file()
    assert "private" in private_file.read_text(encoding="utf-8")
    assert _git(repo, "ls-files", "settings.json") == ""
    assert _git(repo, "diff", "--cached", "--name-only") == ""
    assert _git(repo, "rev-list", "--count", "origin/main..HEAD") == "1"


def test_old_private_addition_in_outgoing_history_still_blocks_push(tmp_path):
    repo = _repo_pair(tmp_path)
    private_file = repo / "session.json"
    private_file.write_text('{"session":"private"}\\n', encoding="utf-8")
    _git(repo, "add", "session.json")
    _git(repo, "commit", "-m", "accidentally commit private session")
    private_file.unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "delete private session")
    with patch.object(safety, "ROOT", repo):
        commits, paths, issues = safety.audit_outgoing_history()
    assert len(commits) == 2
    assert "session.json" in paths
    assert any("non-allowlisted path session.json" in item for item in issues)



def test_release_auto_requires_approval_then_untracks_private_and_generated_without_deleting(tmp_path):
    repo = _repo_pair(tmp_path)
    private_file = repo / "settings.json"
    generated_file = repo / "WitAnime Downloader.exe"
    private_file.write_text('{"private":"keep"}\\n', encoding="utf-8")
    generated_file.write_bytes(b"local executable")
    _git(repo, "add", "settings.json", "WitAnime Downloader.exe")
    _git(repo, "commit", "-m", "track local-only files")
    _git(repo, "push", "origin", "main")

    answers = iter(["y", "y"])
    with patch.object(safety, "ROOT", repo), patch("builtins.input", side_effect=lambda _="": next(answers)):
        result = safety.main(["--release-auto", "--commit-message", "Release backup"])

    assert result == 0
    assert private_file.is_file()
    assert generated_file.is_file()
    assert _git(repo, "ls-files", "settings.json", "WitAnime Downloader.exe") == ""
    assert _git(repo, "rev-list", "--count", "origin/main..HEAD") == "0"
