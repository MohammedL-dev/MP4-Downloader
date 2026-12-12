#!/usr/bin/env python3
"""Publish the three Windows files in dist\\ as a new GitHub Release.

* Tag is built from APP_VERSION in app_backend.py ("2.1.2" -> "v2.1.2").
* Exactly three assets are uploaded, nothing else.
* The release is created as a DRAFT, filled, verified, and only then published,
  so users never see a half-uploaded release.
* GitHub creates the version tag automatically when the release is created.
* --one-click asks before selecting the release version, backs up/pushes the
  source, rebuilds, and publishes the verified release.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
SETUP_EXE = "WitAnime-Downloader-Setup.exe"
PACKAGE = "WitAnime-Downloader-Windows.zip"
CHECKSUM = PACKAGE + ".sha256"
EXPECTED = (SETUP_EXE, PACKAGE, CHECKSUM)
CONTENT_TYPES = {SETUP_EXE: "application/octet-stream", PACKAGE: "application/zip", CHECKSUM: "text/plain"}
API = "https://api.github.com"
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class Stop(Exception):
    """A problem the user must fix; nothing was published."""


def say(text=""):
    print(text, flush=True)


def vt(version: str):
    return tuple(int(x) for x in version.split("."))


def read_match(path: Path, pattern: str, what: str) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Stop(f"Cannot read {path.name}: {exc}")
    found = re.search(pattern, text, re.M)
    if not found:
        raise Stop(f"Could not find {what} in {path.name}.")
    return found.group(1)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def human(size: int) -> str:
    return f"{size / 1048576:,.1f} MB"


# ---------------------------------------------------------------- local checks
def check_dist(version: str, dist: Path = DIST, root: Path = ROOT) -> dict:
    files = {}
    for name in EXPECTED:
        path = dist / name
        if not path.is_file() or path.stat().st_size == 0:
            raise Stop(f"Missing or empty: dist\\{name}\nBuild first: python\\python.exe build_windows_release.py")
        files[name] = path
    zip_sha = sha256_of(files[PACKAGE])
    sidecar = re.search(r"\b([0-9a-fA-F]{64})\b", files[CHECKSUM].read_text(encoding="utf-8", errors="replace"))
    if not sidecar or sidecar.group(1).lower() != zip_sha:
        raise Stop("The .sha256 file does not match the zip. Rebuild so all three files come from the same build.")
    # Strongest check: the installer's own validator (same code users will run).
    validator = None
    try:
        sys.path.insert(0, str(root))
        import installer_gui  # noqa: WPS433
        validator = installer_gui.validate_release_archive
    except Exception:
        validator = None
    if validator:
        try:
            validator(files[PACKAGE], version)
        except Exception as exc:
            raise Stop(f"The zip does not pass the installer's own check for version {version}:\n{exc}")
    else:
        with zipfile.ZipFile(files[PACKAGE]) as archive:
            names = archive.namelist()
            backend = next((n for n in names if n.endswith("app_backend.py")), None)
            if not backend or SETUP_EXE not in names:
                raise Stop("The zip does not look like a WitAnime release (missing app_backend.py or Setup.exe).")
            inside = re.search(r"^APP_VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]",
                               archive.read(backend).decode("utf-8", "replace"), re.M)
            if not inside or inside.group(1) != version:
                raise Stop(f"The zip contains version {inside.group(1) if inside else '?'} but app_backend.py says "
                           f"{version}. Rebuild.")
    files["sha"] = zip_sha
    return files


# ---------------------------------------------------------------- authentication
def find_token() -> tuple[str, str]:
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        return token, "environment variable"
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip(), "GitHub CLI"
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        out = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, text=True, timeout=90, env=env)
        match = re.search(r"^password=(.+)$", out.stdout, re.M)
        if out.returncode == 0 and match:
            return match.group(1).strip(), "your saved Git login"
    except (OSError, subprocess.SubprocessError):
        pass
    raise Stop("No GitHub login found.\nEasiest fix: create a token at https://github.com/settings/tokens "
               "(classic, tick 'repo'), then run in PowerShell:\n  $env:GITHUB_TOKEN = \"your_token\"\n"
               "and start this again.")


class GitHub:
    def __init__(self, session, token: str, repo: str):
        self.s, self.repo = session, repo
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "WitAnime-Release-Publisher"}

    def call(self, method, path, ok=(200, 201, 204), **kw):
        url = path if path.startswith("http") else API + path
        headers = dict(self.headers, **kw.pop("headers", {}))
        r = self.s.request(method, url, headers=headers, timeout=kw.pop("timeout", (15, 60)), **kw)
        if r.status_code not in ok:
            hint = ""
            if r.status_code in (401, 403):
                hint = "\nThe login has no permission to publish releases here (needs 'repo' / Contents: write)."
            if r.status_code == 404:
                hint = "\nGitHub says not found: wrong repository name, or the login can't see it."
            try:
                detail = r.json().get("message", "")
            except Exception:
                detail = r.text[:200]
            raise Stop(f"GitHub error {r.status_code} on {method} {path}: {detail}{hint}")
        return r

    def releases(self) -> list[dict]:
        found = []
        for page in range(1, 6):
            batch = self.call("GET", f"/repos/{self.repo}/releases?per_page=100&page={page}").json()
            found += batch
            if len(batch) < 100:
                break
        return found


class _Upload:
    """File wrapper that prints progress and lets requests send Content-Length."""

    def __init__(self, path: Path, label: str):
        self.f, self.size, self.sent, self.label, self.shown = path.open("rb"), path.stat().st_size, 0, label, -1

    def __len__(self):
        return self.size

    def __iter__(self):
        return iter(lambda: self.read(1024 * 1024), b"")

    def read(self, n=-1):
        chunk = self.f.read(n if n and n > 0 else 1024 * 1024)
        self.sent += len(chunk)
        pct = int(self.sent * 100 / self.size) if self.size else 100
        if pct != self.shown:
            self.shown = pct
            print(f"\r  uploading {self.label}: {pct:3d}%  ({human(self.sent)} / {human(self.size)})", end="", flush=True)
        return chunk

    def close(self):
        self.f.close()


def upload_asset(gh: GitHub, release: dict, name: str, path: Path, attempts=3):
    base = release["upload_url"].split("{")[0]
    for attempt in range(1, attempts + 1):
        # remove a partial/old asset with the same name before (re)trying
        for old in gh.call("GET", f"/repos/{gh.repo}/releases/{release['id']}/assets?per_page=100").json():
            if old["name"] == name:
                gh.call("DELETE", old["url"])
        body = _Upload(path, name)
        try:
            gh.call("POST", f"{base}?name={name}", ok=(201,), data=body,
                    headers={"Content-Type": CONTENT_TYPES[name], "Content-Length": str(body.size)},
                    timeout=(30, 3600))
            say()
            return
        except Stop:
            raise
        except Exception as exc:  # network drop etc.
            say(f"\n  attempt {attempt} failed: {exc}")
            if attempt == attempts:
                raise Stop(f"Upload of {name} failed after {attempts} attempts. The release is still a DRAFT "
                           "(invisible to users). Run this again to retry.")
            time.sleep(5 * attempt)
        finally:
            body.close()


# ---------------------------------------------------------------- main flow
def local_head(root: Path = ROOT) -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=20)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def current_version(root: Path = ROOT) -> str:
    return read_match(root / "app_backend.py", r"^APP_VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", "APP_VERSION")


def write_version(root: Path, version: str) -> None:
    path = root / "app_backend.py"
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(
        r"^(APP_VERSION\s*=\s*['\"])(\d+\.\d+\.\d+)(['\"])$",
        lambda match: match.group(1) + version + match.group(3), text, count=1, flags=re.M,
    )
    if count != 1:
        raise Stop("Could not safely update APP_VERSION in app_backend.py.")
    temporary = path.with_name(path.name + ".release-tmp")
    temporary.write_text(updated, encoding="utf-8", newline="")
    os.replace(temporary, path)


def next_patch(version: str) -> str:
    major, minor, patch = vt(version)
    return f"{major}.{minor}.{patch + 1}"


def confirm_release_version(version_before: str, latest_version: str | None, ask=input) -> str:
    """Choose a safe version and require explicit approval before changing files."""
    if latest_version and vt(version_before) <= vt(latest_version):
        proposed = next_patch(latest_version)
    else:
        # A locally configured version newer than GitHub is already the intended
        # next release; do not skip an extra patch number unnecessarily.
        proposed = version_before

    if proposed != version_before:
        prompt = f"Create new release version {version_before} -> {proposed}? [y/N]: "
    else:
        prompt = f"Publish version {proposed}? [y/N]: "
    if ask(prompt).strip().lower() not in ("y", "yes"):
        raise Stop("Cancelled. No version, source, build, or release files were changed.")
    return proposed


def run_one_click(args, root: Path = ROOT) -> int:
    """Safe one-click flow: version, build, source backup/push, then publish."""
    import struct
    if os.name != "nt":
        raise Stop("The Windows one-click release must be run on your Windows development PC.")
    if sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise Stop(f"Use 64-bit Python 3.12 for publishing; this process is {sys.version.split()[0]}. "
                   "Run BACKUP_AND_RELEASE.bat, which selects Python 3.12 automatically.")

    repo = read_match(root / "installer_gui.py", r"^REPOSITORY\s*=\s*['\"]([^'\"]+)['\"]", "REPOSITORY")
    version_before = current_version(root)
    try:
        import requests
    except ImportError as exc:
        raise Stop("The Python 3.12 environment is missing requests. Install the project requirements first: "
                   "py -3.12 -m pip install -r requirements.txt -r requirements-test.txt pyinstaller") from exc
    if importlib.util.find_spec("PyInstaller") is None:
        raise Stop("PyInstaller is not installed for Python 3.12. Install the build requirements first: "
                   "py -3.12 -m pip install -r requirements.txt -r requirements-test.txt pyinstaller")
    missing_runtime = [name for name in ("python", "browsers") if not (root / name).is_dir()]
    if missing_runtime:
        raise Stop("The release builder is missing required runtime folder(s): " + ", ".join(missing_runtime) +
                   ". Restore the bundled Python 3.12 and browser runtime folders before publishing.")

    session = requests.Session()
    token, source = find_token()
    gh = GitHub(session, token, repo)
    login = gh.call("GET", "/user").json().get("login", "?")
    info = gh.call("GET", f"/repos/{repo}").json()
    if info.get("private"):
        raise Stop("The repository is private. The in-app updater requires a public release repository.")
    if not info.get("permissions", {}).get("push", False):
        raise Stop(f"{login} has no write access to {repo}.")

    stable_versions = []
    for release in gh.releases():
        tag_version = str(release.get("tag_name") or "").removeprefix("v")
        if not release.get("draft") and not release.get("prerelease") and SEMVER.fullmatch(tag_version):
            stable_versions.append(tag_version)
    latest_version = max(stable_versions, key=vt) if stable_versions else None

    version = confirm_release_version(version_before, latest_version)
    if version != version_before:
        write_version(root, version)
        say(f"Updated app version: {version_before} -> {version}.")
    else:
        say(f"Keeping app version {version}.")

    say(f"\n--- Building release {version} with Python {sys.version.split()[0]} ---")
    build = subprocess.run([sys.executable, str(root / "build_windows_release.py")], cwd=root, check=False)
    if build.returncode != 0:
        raise Stop("The release build failed. Source was not pushed and no release was published.")

    # The release-specific mode still enforces the existing allowlist, credential
    # scan, outgoing-history audit, and push checks, but removes repetitive prompts.
    say("\n--- Source backup and GitHub push ---")
    backup = subprocess.run(
        [sys.executable, str(root / "git_backup_safety.py"), "--release-auto",
         "--commit-message", f"Release backup v{version}"], cwd=root, check=False
    )
    if backup.returncode != 0:
        raise Stop(f"Source backup stopped (exit code {backup.returncode}); no release was published.")

    branch = subprocess.run(["git", "branch", "--show-current"], cwd=root,
                            capture_output=True, text=True, timeout=20)
    if branch.returncode != 0 or not branch.stdout.strip():
        raise Stop("Could not determine the Git branch. No release was published.")
    branch_name = branch.stdout.strip()
    default_branch = str(info.get("default_branch") or "main")
    if branch_name != default_branch:
        raise Stop(f"Your current branch is '{branch_name}', but GitHub's default branch is '{default_branch}'. "
                   "Switch to the default branch and run the one-click publisher again.")
    local_commit = local_head(root)
    remote_commit = gh.call("GET", f"/repos/{repo}/commits/{quote(default_branch, safe='/')}").json().get("sha", "")
    if not local_commit or remote_commit != local_commit:
        raise Stop("The source backup was not pushed to GitHub. No release was published; this prevents the tag "
                   "from pointing at outdated source code.")

    args.yes = True
    return run(args, session=session, token=token, token_source=source, dist=root / "dist", root=root)


def run(args, session=None, token=None, dist: Path = DIST, root: Path = ROOT, ask=input, token_source=None) -> int:
    version = read_match(root / "app_backend.py", r"^APP_VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", "APP_VERSION")
    repo = read_match(root / "installer_gui.py", r"^REPOSITORY\s*=\s*['\"]([^'\"]+)['\"]", "REPOSITORY")
    tag = f"v{version}"
    say(f"App version : {version}\nRelease tag : {tag}\nRepository  : {repo}\n")
    say("Checking the three files in dist (this reads the zip once, about a minute)...")
    files = check_dist(version, dist, root)
    for name in EXPECTED:
        say(f"  ok  {name}  ({human(files[name].stat().st_size)})")

    if session is None:
        import requests
        session = requests.Session()
    if token:
        source = token_source or "authenticated session"
    else:
        token, source = find_token()
    gh = GitHub(session, token, repo)
    login = gh.call("GET", "/user").json().get("login", "?")
    info = gh.call("GET", f"/repos/{repo}").json()
    say(f"\nLogged in as {login} (via {source}).")
    if info.get("private"):
        raise Stop("The repository is private. The installer downloads releases anonymously, so it would fail "
                   "for your friend. Make the repository public first.")
    if not info.get("permissions", {}).get("push", False):
        raise Stop(f"{login} has no write access to {repo}.")
    branch = info.get("default_branch", "main")

    releases = gh.releases()
    existing = next((r for r in releases if r.get("tag_name") == tag), None)
    for r in releases:
        if r is existing:
            continue
        t = (r.get("tag_name") or "").lstrip("v")
        if not r.get("draft") and not r.get("prerelease") and SEMVER.match(t) and vt(t) >= vt(version):
            raise Stop(f"Release {r['tag_name']} is already published and is the same or newer than {tag}. "
                       "Raise APP_VERSION in app_backend.py, rebuild, and run again.")
    for r in releases:
        if r is not existing and (r.get("draft") or r.get("prerelease") or not SEMVER.match((r.get("tag_name") or "").lstrip("v"))):
            say(f"  note: leftover release '{r.get('name') or r.get('tag_name')}' "
                f"(tag {r.get('tag_name')}, {'draft' if r.get('draft') else 'pre-release/odd tag'}). "
                "It does not block this, but delete it on GitHub if it was a mistake.")

    head = local_head(root)
    if head:
        remote = gh.call("GET", f"/repos/{repo}/commits/{branch}", ok=(200, 404, 409)).json().get("sha", "")
        if remote and remote != head:
            say(f"\nWARNING: your latest local commit is not what GitHub has on '{branch}'.\n"
                "         The release tag will point at GitHub's version. Run the source backup first if you want "
                "the tag to match your current code.")

    say(f"\nAbout to {'REPLACE the files of' if existing else 'create'} release {tag}:")
    for name in EXPECTED:
        say(f"  - {name}")
    say(f"  zip SHA-256: {files['sha']}")
    if args.dry_run:
        say("\nDry run: everything checks out. Nothing was created.")
        return 0
    if not getattr(args, "yes", False):
        if ask(f"\nType {tag} to publish (anything else cancels): ").strip() != tag:
            say("Cancelled. Nothing was changed.")
            return 1
    else:
        say("\nGitHub will create the release tag automatically; confirmation prompt skipped.")

    body = (f"## WitAnime Downloader {tag}\n\n"
            f"**Install:** download `{SETUP_EXE}` and run it. Installed copies update from inside the app.\n\n"
            f"SHA-256 of `{PACKAGE}`:\n```\n{files['sha']}\n```\n")
    if existing:
        rid = existing["id"]
        if not existing.get("draft"):
            say("Hiding the existing release while its files are replaced...")
            gh.call("PATCH", f"/repos/{repo}/releases/{rid}", json={"draft": True})
        release = gh.call("GET", f"/repos/{repo}/releases/{rid}").json()
        for asset in release.get("assets", []):
            gh.call("DELETE", asset["url"])
    else:
        say("Creating draft release...")
        release = gh.call("POST", f"/repos/{repo}/releases", json={
            "tag_name": tag, "target_commitish": branch, "name": f"WitAnime Downloader {tag}",
            "body": body, "draft": True, "prerelease": False}).json()
    for name in EXPECTED:
        upload_asset(gh, release, name, files[name])

    say("Verifying uploaded files...")
    fresh = gh.call("GET", f"/repos/{repo}/releases/{release['id']}").json()
    got = {a["name"]: a for a in fresh.get("assets", [])}
    if sorted(got) != sorted(EXPECTED):
        raise Stop(f"Unexpected asset list on GitHub: {sorted(got)}. Release left as draft.")
    for name in EXPECTED:
        if got[name].get("state") != "uploaded" or got[name].get("size") != files[name].stat().st_size:
            raise Stop(f"{name} did not upload completely. Release left as draft; run again.")

    say("Publishing...")
    gh.call("PATCH", f"/repos/{repo}/releases/{release['id']}", json={
        "draft": False, "prerelease": False, "make_latest": "true", "body": body,
        "name": f"WitAnime Downloader {tag}", "tag_name": tag, "target_commitish": branch})
    latest = gh.call("GET", f"/repos/{repo}/releases/latest").json()
    if latest.get("tag_name") != tag or len(latest.get("assets", [])) != 3:
        raise Stop(f"Published, but GitHub's 'latest' is {latest.get('tag_name')}. Check the Releases page.")
    say(f"\nDONE. {tag} is live with exactly 3 files.\n{latest.get('html_url')}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="check everything, create nothing")
    parser.add_argument("--yes", action="store_true", help="skip the tag-typing confirmation")
    parser.add_argument("--one-click", action="store_true",
                        help="auto-version, back up/push source, rebuild, and publish")
    args = parser.parse_args(argv)
    if args.dry_run and args.one_click:
        parser.error("--dry-run and --one-click cannot be used together")
    try:
        if args.one_click:
            return run_one_click(args)
        return run(args)
    except Stop as exc:
        say(f"\nSTOPPED: {exc}")
        return 2
    except KeyboardInterrupt:
        say("\nInterrupted. If a draft release was started it is invisible to users; run again to continue.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
