#!/usr/bin/env python3
"""Review-first Git backup helper. It stages an explicit source allowlist only.

The script stages an explicit source allowlist and audits outgoing history. It
rejects unrelated pre-staged changes, but permits staged private-file deletions
created by `git rm --cached` when the local working copies are still present.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROOT_FILES = {
    ".gitignore", "BACKUP_TO_GITHUB.bat", "BACKUP_AND_RELEASE.bat", "publish_release.py", "README.txt", "AUTO_UPDATE_SETUP.md", "BUILD_UPDATE_NOTICE.txt",
    "FEATURE_UPDATE_NOTES.md", "UNIFIED_INSTALLER_DEPLOYMENT.md", "UI_UX_Audit_Implementation_Notes.md",
    "WitAnime_UI_UX_Audit.md", "build_distribution.py", "build_update_package.py", "build_windows_release.py",
    "app.py", "app_backend.py", "app_data.py", "cooldown.py", "db.py", "dev_server.py", "gui_index.py",
    "index_core.py", "index_dl.py", "installer_gui.py", "launcher.py", "library_manager.py",
    "mediaserver_client.py", "profiles.py", "queue_manager.py", "security.py", "subtitle_manager.py",
    "tmdb_client.py", "tmdb_match.py", "unified_search.py", "updater.py", "watchlist_manager.py",
    "wit_search.py", "witanime_dl.py", "witanime_gui.py", "history_sync.py", "uninstaller.py", "requirements.txt",
    "library_metadata.py", "ratings.py", "wit_resolver.py",
    "requirements-test.txt", "WitAnime Downloader.spec", "WitAnime-Downloader-Setup.spec",
    "apply_update.py",
    "git_backup_safety.py", "RELEASE_NOTES_v2.1.2.md", "cleanup-reviewed-orphans.ps1",
}
UI_FILES = {
    "ui/index.html", "ui/app.js", "ui/styles.css", "ui/redesign.css", "ui/palettes.css",
    "ui/icon.ico", "ui/icon-window.ico", "ui/icon-sparkle.png",
    "ui/logo.svg", "ui/logo-black.svg", "ui/logo-white.svg", "ui/logo-with-sparkles.svg",
}
LOGO_FILES = {"logo-pack/favicon.ico", "logo-pack/color/logo-color-64.png", "logo-pack/white/logo-white-64.png"}
ALLOWED_TOP_DIRS = {"tests", "qa"}
PRIVATE_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".mpeg", ".mpg",
                      ".webm", ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg",
                      ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".dump", ".bak", ".old",
                      ".credentials", ".secret", ".token"}
PRIVATE_DIRS = {"downloads", "backups", "screenshots", "screen-shots", "captures", "recordings",
                "browser_profile", "browser_profile_111477", "index_cache", "logs", "reports",
                "artifacts", "results", "test_data", "fixtures", ".cache", "tmp", "temp"}
BLOCKED_TOP_DIRS = {"python", "browsers", "build", "dist", "release-staging", "release-build-work",
                    "downloads", "backups", "browser_profile", "browser_profile_111477", "index_cache",
                    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", "test_data", "logs"}
PRIVATE_NAMES = {".env", "settings.json", "session.json", "tmdb_config.json", "cooldown_state.json",
                "plan_111477.json", "witanime_media.db", "cookies.sqlite", "cookies.txt", "login data",
                "progress_handover.md",
                "local state", "secrets.json", "credentials.json", "token.json", "uninstall.spec"}
SECRET_PATTERNS = [
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(rb"(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\b\s*[:=]\s*[\"']([^\"']{8,})[\"']"),
    # Machine-specific user-profile paths do not belong in public source or metadata.
    re.compile(rb"(?i)\b[A-Z]:[\\/](?:Users|Documents and Settings)[\\/][A-Za-z0-9_. -]+[\\/](?:OneDrive|Documents|Desktop|Downloads|AppData)[\\/]"),
]


def git(*args: str, check=True, capture=True) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, check=False,
                            stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.PIPE if capture else None)
    if check and result.returncode:
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(detail or f"git {' '.join(args)} failed ({result.returncode})")
    return (result.stdout or b"").decode("utf-8", "surrogateescape") if capture else ""


def is_private_path(path: str) -> bool:
    p = Path(path.replace("\\", "/"))
    parts = [x.lower() for x in p.parts]
    name = parts[-1] if parts else ""
    if any(x in {".git", "__pycache__", ".pytest_cache", ".venv", "venv"} for x in parts):
        return True
    if any(x in PRIVATE_DIRS or "browser_profile" in x for x in parts):
        return True
    if p.suffix.lower() in PRIVATE_EXTENSIONS:
        return True
    if any(word in name for word in ("screenshot", "screen_capture", "screen-capture")):
        return True
    if name in PRIVATE_NAMES or name == ".env" or name.startswith(".env."):
        return True
    if name.endswith((".db", ".sqlite", ".sqlite3", ".log", ".pyc", ".pyo", ".bak", ".tmp", ".old",
                      "-wal", "-shm", "-journal")):
        return True
    if name.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".ppk", ".p8", ".kdbx")):
        return True
    if name in {".npmrc", ".pypirc", "id_rsa", "id_ed25519", "id_ecdsa"} or name.startswith(("id_rsa.", "id_ed25519.", "id_ecdsa.")):
        return True
    if any("cookie" in x or "profile" in x for x in parts[:-1]):
        return True
    if name in {"cookies", "cookies.txt", "cookies.json", "cookies.sqlite", "profile.json", "profiles.json",
                "browser-profile.json", "secrets.json", "credentials.json", "token.json"}:
        return True
    return False


def allowed_path(path: str) -> bool:
    p = Path(path.replace("\\", "/"))
    parts = p.parts
    if not parts or is_private_path(path) or parts[0].lower() in BLOCKED_TOP_DIRS:
        return False
    if path in ROOT_FILES or path in UI_FILES or path in LOGO_FILES:
        return True
    if parts[0] in ALLOWED_TOP_DIRS:
        # Auto-stage test/QA code only. Fixtures, reports and generated artifacts
        # are intentionally not eligible for broad automatic staging.
        return p.suffix.lower() == ".py"
    return False


def scan_staged_file(path: str) -> list[str]:
    try:
        data = subprocess.run(["git", "show", f":{path}"], cwd=ROOT, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    except subprocess.CalledProcessError:
        return []
    if b"\x00" in data[:4096]:
        return []
    return [pattern.pattern.decode("ascii", "replace") for pattern in SECRET_PATTERNS if pattern.search(data)]



def audit_outgoing_history() -> tuple[list[str], list[str], list[str]]:
    """Audit new commits that a subsequent push would transmit, not just the index.

    A private file can be added in one local commit and deleted in another; Git still
    uploads the blob in the earlier commit. This audit catches that case.
    """
    branch = git("branch", "--show-current").strip()
    upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False).strip()
    base = upstream or f"refs/remotes/origin/{branch}"
    if not base or not git("rev-parse", "--verify", base, check=False).strip():
        raise RuntimeError("No fetched origin tracking branch is available. Run `git fetch origin` and set the branch upstream before pushing.")

    commits = [value for value in git("rev-list", f"{base}..HEAD").splitlines() if value]
    exposed_paths: set[str] = set()
    secret_hits: list[str] = []
    for commit in commits:
        raw = git("diff-tree", "--no-commit-id", "--diff-filter=ACMRT", "--name-only",
                  "--no-renames", "-r", "-z", commit)
        paths = [value for value in raw.split("\0") if value]
        for path in paths:
            exposed_paths.add(path)
            if not allowed_path(path):
                secret_hits.append(f"{commit[:10]}: non-allowlisted path {path}")
                continue
            try:
                result = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, check=False,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if result.returncode == 0 and b"\x00" not in result.stdout[:4096]:
                    matched = [pattern.pattern.decode("ascii", "replace") for pattern in SECRET_PATTERNS
                               if pattern.search(result.stdout)]
                    if matched:
                        secret_hits.append(f"{commit[:10]}: possible credential pattern in {path}")
            except OSError as exc:
                secret_hits.append(f"{commit[:10]}: could not audit {path}: {exc}")
    return commits, sorted(exposed_paths, key=str.casefold), secret_hits


def _is_intentionally_untracked_deletion(path: str, approved_paths: set[str]) -> bool:
    """Permit only a deletion explicitly approved by the operator for untracking.

    `git rm --cached` deliberately leaves the private working copy in place while
    staging its removal from the index. Such a staged deletion is not a file being
    published; it is the privacy cleanup the operator just approved.
    """
    if path not in approved_paths:
        return False
    deleted = [item for item in git("diff", "--cached", "--diff-filter=D", "--name-only", "-z",
                                    "--", path).split("\0") if item]
    return path in deleted


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Review-first Git backup; optional guarded release automation.")
    parser.add_argument("--release-auto", action="store_true",
                        help="commit and push the safe allowlisted source changes after all safety audits pass")
    parser.add_argument("--commit-message", default="", help="commit message for --release-auto")
    args = parser.parse_args(argv)
    release_auto = bool(args.release_auto)

    try:
        git("rev-parse", "--is-inside-work-tree")
    except Exception:
        print("ERROR: This folder is not inside a Git repository.")
        return 2

    # A previous manual `git rm --cached` intentionally stages deletion from the
    # repository while preserving the local file. Accept ONLY that exact safe
    # shape; any staged edit/addition or ordinary deletion still blocks release.
    pre_staged = [p for p in git("diff", "--cached", "--name-only", "-z").split("\0") if p]
    staged_deletions = {
        p for p in git("diff", "--cached", "--diff-filter=D", "--name-only", "-z").split("\0") if p
    }
    approved_untrack_paths: set[str] = set()
    unexpected_staged = []
    for path in pre_staged:
        local_copy_exists = (ROOT / Path(path)).exists()
        if path in staged_deletions and is_private_path(path) and local_copy_exists:
            approved_untrack_paths.add(path)
        else:
            unexpected_staged.append(path)
    if unexpected_staged:
        print("STOP: The Git index contains staged changes other than approved private-file untracking.")
        print("Nothing was committed or pushed. Review/unstage these entries first:")
        for path in unexpected_staged:
            print("  " + path)
        return 2
    if approved_untrack_paths:
        print("\nApproved private-file removals already staged (local copies are preserved):")
        for path in sorted(approved_untrack_paths, key=str.casefold):
            print("  " + path)

    tracked = [p for p in git("ls-files", "-z").split("\0") if p]
    private_tracked = [p for p in tracked if is_private_path(p)]
    generated_tracked = [p for p in tracked if (p.split("/", 1)[0].lower() in BLOCKED_TOP_DIRS
                                                  or p.lower().endswith((".exe", ".dll", ".pyd", ".msi", ".msix")))
                        and p not in private_tracked]
    if private_tracked:
        print("\nWARNING: Git currently tracks these potentially private paths:")
        for path in private_tracked:
            print("  " + path)
        print("Removing them from the current index does not erase earlier commits or remote history.")
        print("If any contained credentials were pushed, revoke/rotate them immediately.")
        if release_auto:
            print("PUSH BLOCKED: release automation will not automatically untrack private files. Run the normal backup option to review this cleanup.")
            return 2
        answer = input("Type UNTRACK PRIVATE to stage their removal (working copies are kept): ").strip()
        if answer != "UNTRACK PRIVATE":
            print("Stopped. No commit or push was performed.")
            return 2
        git("rm", "--cached", "-r", "--ignore-unmatch", "--", *private_tracked)
        approved_untrack_paths.update(private_tracked)

    if generated_tracked:
        print("\nTracked runtime/build artifacts should not be in the public source repository:")
        for path in generated_tracked:
            print("  " + path)
        if release_auto:
            print("PUSH BLOCKED: release automation will not automatically untrack generated files. Run the normal backup option to review this cleanup.")
            return 2
        answer = input("Type UNTRACK GENERATED to stage their removal (local files are kept): ").strip()
        if answer != "UNTRACK GENERATED":
            print("Stopped. No commit or push was performed.")
            return 2
        targets = sorted({p.split("/", 1)[0] if "/" in p and p.split("/", 1)[0].lower() in BLOCKED_TOP_DIRS else p
                          for p in generated_tracked}, key=str.casefold)
        git("rm", "--cached", "-r", "--ignore-unmatch", "--", *targets)
        approved_untrack_paths.update(generated_tracked)

    # Build a list from tracked names plus safe untracked files, then pass only
    # explicitly allowlisted paths to git add. No `git add .` or broad pathspec.
    candidates = set(tracked)
    for root, dirs, files in os.walk(ROOT):
        relroot = Path(root).relative_to(ROOT)
        dirs[:] = [d for d in dirs if d.lower() not in BLOCKED_TOP_DIRS and d.lower() not in {"__pycache__", ".git"}]
        for name in files:
            path = (relroot / name).as_posix()
            candidates.add(path)
    allowlisted = sorted((p for p in candidates if allowed_path(p)), key=str.casefold)
    if not allowlisted:
        print("No allowlisted source files were found.")
        return 0
    git("add", "-A", "--", *allowlisted)

    staged = [p for p in git("diff", "--cached", "--name-only", "-z").split("\0") if p]
    unsafe = [p for p in staged
              if not allowed_path(p) and not _is_intentionally_untracked_deletion(p, approved_untrack_paths)]
    if unsafe:
        print("STOP: An unexpected or private path entered the staged changes:")
        for path in unsafe:
            print("  " + path)
        git("reset", "--", *staged)
        return 3
    secret_hits = [(p, scan_staged_file(p)) for p in staged]
    secret_hits = [(p, hits) for p, hits in secret_hits if hits]
    if secret_hits:
        print("STOP: Potential hardcoded credentials were found in staged source files:")
        for path, hits in secret_hits:
            print("  " + path + " (pattern matched)")
        git("reset", "--", *staged)
        return 3

    print("\nEXACT FILES STAGED FOR THE NEXT COMMIT (review this list):")
    for path in staged:
        print("  " + path)
    print(f"\nTotal staged paths: {len(staged)}")
    if not staged:
        print("No changes to commit.")
        if not release_auto:
            return 0
    else:
        if release_auto:
            message = (args.commit_message or "Automated release source backup").strip()
            print(f"\nRelease mode: committing the audited changes as {message!r}.")
        else:
            message = input("Commit message (blank cancels): ").strip()
            if not message:
                print("Cancelled. The reviewed source files remain staged; nothing was pushed.")
                return 0
            confirm = input("Type COMMIT to create the local commit: ").strip()
            if confirm != "COMMIT":
                print("Cancelled. Nothing was committed or pushed.")
                return 0
        git("commit", "-m", message, capture=False)
    branch = git("branch", "--show-current").strip()
    print(f"\nLocal commit created on branch {branch!r}.")
    print("Nothing has been uploaded to GitHub yet.")
    try:
        outgoing_commits, outgoing_paths, history_issues = audit_outgoing_history()
    except Exception as exc:
        print(f"\nPUSH BLOCKED: {exc}")
        print("The local commit is retained. No upload was performed.")
        return 4
    print("\nEXACT ADDED/MODIFIED PATHS IN THE COMMITS THAT WOULD BE PUSHED:")
    for path in outgoing_paths:
        print("  " + path)
    if history_issues:
        print("\nPUSH BLOCKED: the outgoing commit history contains unsafe content:")
        for issue in history_issues:
            print("  " + issue)
        print("The local commit is retained. No upload was performed.")
        return 4
    print(f"Outgoing commits: {len(outgoing_commits)}")
    if release_auto:
        print(f"\nRelease mode: pushing the audited commits to origin/{branch}.")
        git("push", "-u", "origin", branch, capture=False)
        print("Push completed.")
    else:
        confirm_push = input(f"Type PUSH to upload these commits to origin/{branch}: ").strip()
        if confirm_push == "PUSH":
            git("push", "-u", "origin", branch, capture=False)
            print("Push completed.")
        else:
            print("Push skipped. The commit remains local.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception as exc:
        print(f"ERROR: {exc}")
        raise SystemExit(1)
