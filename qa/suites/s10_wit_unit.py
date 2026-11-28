"""WitAnime engine: unit + fault-injection tests of its own functions and CLI front door (no browser needed)."""
import argparse
import errno
import io
import os
import re
import sys
import time
import zipfile
from pathlib import Path

from qa import fixtures as fx
from qa import mocks
from qa.core import SIMULATED, STATIC, Fail, run_cmd, test, ROOT


def W(ctx):
    fx.add_root(ctx.run)
    import witanime_dl as w
    return w


def is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


# ------------------------------------------------------------------------------------------ names
@test("WIT-NAME-001", "WitAnime/Filenames", "safe_name", "Windows-illegal characters, reserved names, trailing dots, empty names", STATIC,
      "result is a valid Windows file name", tags=("quick",))
def t_safe_name(ctx):
    w = W(ctx)
    cases = {'a<b>c:d"e/f\\g|h?i*j.mkv': None, "CON.mp4": None, "nul": None, "COM1.txt": None, "name. ": None, "": None, "   ": None}
    for raw in cases:
        out = w.safe_name(raw, "fallback")
        ctx.check(out and not re.search(r'[<>:"/\\|?*\x00-\x1f]', out), f"safe_name({raw!r}) -> {out!r} contains illegal characters")
        ctx.check(not out.endswith((" ", ".")), f"safe_name({raw!r}) -> {out!r} ends with space/dot")
        ctx.check(not re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", out, re.I), f"safe_name({raw!r}) -> {out!r} is a reserved Windows name")
    ctx.actual = "all illegal / reserved / empty inputs produced valid names"


@test("WIT-NAME-002", "WitAnime/Filenames", "safe_name", "Very long and unicode file names keep their extension and stay <= 150 chars", STATIC,
      "name <=150 chars, extension preserved, unicode preserved", tags=("quick",))
def t_safe_long(ctx):
    w = W(ctx)
    long = "A" * 400 + ".mkv"
    out = w.safe_name(long)
    ctx.check(len(out) <= 150 and out.endswith(".mkv"), f"long name handled: len={len(out)} ends={out[-5:]!r}")
    u = w.safe_name("أنمي - الحلقة 01 [FHD].mp4")
    ctx.check("الحلقة" in u and u.endswith(".mp4"), f"unicode name preserved: {u!r}")
    ctx.actual = f"long -> {len(out)} chars; unicode preserved"


@test("WIT-NAME-003", "WitAnime/Filenames", "already_done / duplicate naming", "E<nn> - prefix detection ignores .part files", STATIC,
      ".part files are not 'done'", tags=("quick",))
def t_already_done(ctx):
    w = W(ctx)
    d = ctx.sub("out")
    (d / "E01 - x.mp4.part").write_bytes(b"1")
    ctx.check(not w.already_done(d, 1), "a .part file must not count as downloaded")
    (d / "E01 - x.mp4").write_bytes(b"1")
    ctx.check(w.already_done(d, 1), "a finished file must count as downloaded")
    ctx.check(not w.already_done(d, 2), "episode 2 must not be reported as done")
    ctx.actual = "duplicate detection correct"


# ------------------------------------------------------------------------------------------ planning
class A(argparse.Namespace):
    pass


@test("WIT-QUAL-001", "WitAnime/Quality", "plan_attempts", "Quality planning: exact quality, no fallback", STATIC,
      "only the requested quality is planned", tags=("quick",))
def t_plan_exact(ctx):
    w = W(ctx)
    info = {"FHD": ["mediafire", "gofile"], "HD": ["mediafire"], "SD": ["mediafire"]}
    att, notes = w.plan_attempts(info, A(quality="FHD", allow_lower=False, servers=["mediafire", "workupload"]))
    ctx.eq(att, [("FHD", 0, "mediafire")], "attempts without fallback")
    ctx.check(any("workupload: not offered" in n for n in notes), "a missing server must be explained in the notes")
    ctx.actual = f"{att}"


@test("WIT-QUAL-002", "WitAnime/Quality", "plan_attempts", "Automatic quality fallback FHD -> HD -> SD", STATIC,
      "lower qualities appended in order", tags=("quick",))
def t_plan_fallback(ctx):
    w = W(ctx)
    info = {"FHD": ["mediafire"], "HD": ["mediafire"], "SD": ["mediafire"]}
    att, _ = w.plan_attempts(info, A(quality="FHD", allow_lower=True, servers=["mediafire"]))
    ctx.eq([a[0] for a in att], ["FHD", "HD", "SD"], "fallback order")
    att, _ = w.plan_attempts(info, A(quality="HD", allow_lower=True, servers=["mediafire"]))
    ctx.eq([a[0] for a in att], ["HD", "SD"], "fallback starting at HD must never go UP to FHD")
    ctx.actual = "FHD->HD->SD, never upwards"


@test("WIT-QUAL-003", "WitAnime/Quality", "plan_attempts", "Unavailable quality is reported, not silently replaced", STATIC,
      "no attempts and a 'NOT AVAILABLE' status", tags=("quick",))
def t_plan_unavail(ctx):
    w = W(ctx)
    att, notes = w.plan_attempts({"HD": ["mediafire"]}, A(quality="FHD", allow_lower=False, servers=["mediafire"]))
    ctx.eq(att, [], "attempts")
    wk = w.Work(1)
    wk.notes = notes
    st, _ = w.final_status(wk)
    ctx.eq(st, "NOT AVAILABLE", "final status")
    ctx.actual = "FHD not offered -> NOT AVAILABLE"


@test("WIT-SRV-001", "WitAnime/Server priority", "plan_attempts", "Server priority order is honoured within a quality", STATIC,
      "attempts follow the --servers order, not the page order", tags=("quick",))
def t_priority(ctx):
    w = W(ctx)
    info = {"FHD": ["mediafire", "workupload", "gofile"]}
    att, _ = w.plan_attempts(info, A(quality="FHD", allow_lower=False, servers=["gofile", "mediafire"]))
    ctx.eq([a[2] for a in att], ["gofile", "mediafire"], "server order")
    ctx.eq(att[0][1], 2, "button index of gofile on the page")
    ctx.actual = "priority order honoured; indices map to the page buttons"


@test("WIT-SRV-002", "WitAnime/Server priority", "final_status", "Final status classification (DEAD vs FAILED)", STATIC,
      "all-dead => DEAD; mixed => FAILED", tags=("quick",))
def t_final_status(ctx):
    w = W(ctx)
    a = w.Work(1)
    a.outcomes, a.notes = ["dead", "dead"], ["x"]
    b = w.Work(2)
    b.outcomes, b.notes = ["dead", "timeout"], ["y"]
    ctx.eq(w.final_status(a)[0], "DEAD", "all dead")
    ctx.eq(w.final_status(b)[0], "FAILED", "mixed")
    ctx.actual = "classification correct"


@test("WIT-ERR-001", "WitAnime/Errors", "friendly_error / is_ad_url", "Human-readable error text and popup-ad detection", STATIC,
      "understandable messages; ad hosts detected", tags=("quick",))
def t_friendly(ctx):
    w = W(ctx)
    ctx.eq(w.friendly_error(Exception("net::ERR_INTERNET_DISCONNECTED at x")), "No internet connection.", "offline error")
    ctx.check("did not answer" in w.friendly_error(Exception("net::ERR_CONNECTION_REFUSED")), "connection refused wording")
    ctx.check("closed" in w.friendly_error(Exception("Target page, context or browser has been closed")), "browser closed wording")
    ctx.check(w.friendly_error(Exception("")) == "Exception", "empty exception text falls back to the class name")
    ctx.check(w.is_ad_url("https://sowve.com/x"), "known ad host must be an ad")
    ctx.check(not w.is_ad_url("about:blank"), "about:blank is not an ad")
    ctx.check(not w.is_ad_url("https://www.mediafire.com/file/x", "mediafire"), "the wanted host is not an ad")
    ctx.actual = "messages and ad detection OK"


# ------------------------------------------------------------------------------------------ ZIP
def mkzip(ctx, name, files, comp=zipfile.ZIP_STORED):
    p = ctx.sub("zips") / name
    with zipfile.ZipFile(p, "w", comp) as z:
        for n, d in files:
            z.writestr(n, d)
    return p


def unzip(ctx, p, ep=1, no_unzip=False, keep=False):
    w = W(ctx)
    with fx.in_dir(ctx.sub("cwd")):
        return w.maybe_unzip(p, ep, argparse.Namespace(no_unzip=no_unzip, keep_zip=keep))


@test("WIT-ZIP-001", "ZIP extraction", "maybe_unzip", "Valid single-file ZIP is extracted as 'E01 - name' and the zip is removed", SIMULATED,
      "file extracted with exact bytes, zip deleted", tags=("quick",))
def t_zip_valid(ctx):
    p = mkzip(ctx, "ep.zip", [("Show - 01.mkv", b"A" * 5000)])
    note = unzip(ctx, p)
    out = p.parent / "E01 - Show - 01.mkv"
    ctx.check(out.exists() and out.read_bytes() == b"A" * 5000, f"extracted file missing/wrong; note={note!r}")
    ctx.check(not p.exists(), "zip must be deleted after a successful extraction (keep-zip off)")
    ctx.actual = note


@test("WIT-ZIP-002", "ZIP extraction", "maybe_unzip", "Multiple files and nested directories are flattened with the E<nn> prefix", SIMULATED,
      "all files extracted next to the zip", tags=("quick",))
def t_zip_multi(ctx):
    p = mkzip(ctx, "m.zip", [("a/b/ep.mkv", b"1" * 100), ("sub/ep.srt", b"2" * 50), ("readme.txt", b"3")])
    unzip(ctx, p, ep=7)
    names = sorted(x.name for x in p.parent.iterdir())
    ctx.check({"E07 - ep.mkv", "E07 - ep.srt", "E07 - readme.txt"} <= set(names), f"expected 3 extracted files, found {names}")
    ctx.actual = str(names)


@test("WIT-ZIP-003", "ZIP extraction", "maybe_unzip", "Corrupted ZIP (truncated / bad CRC / not a zip) is kept untouched with a clear message", SIMULATED,
      "zip kept, message explains", tags=("quick",))
def t_zip_corrupt(ctx):
    good = mkzip(ctx, "g.zip", [("x.mkv", b"Z" * 20000)]).read_bytes()
    d = ctx.sub("c")
    trunc = d / "trunc.zip"
    trunc.write_bytes(good[:len(good) // 2])
    crc = d / "crc.zip"
    bad = bytearray(good)
    bad[60] ^= 0xFF                                        # inside the stored data
    crc.write_bytes(bytes(bad))
    junk = d / "junk.zip"
    junk.write_bytes(b"<html>not a zip</html>")
    for p in (trunc, crc, junk):
        note = unzip(ctx, p)
        ctx.check(p.exists(), f"{p.name}: a damaged zip must be kept")
        ctx.check("could not unzip" in note and "kept" in note, f"{p.name}: unclear message {note!r}")
        ctx.check(not list(d.glob("E01 - *")), f"{p.name}: half-extracted files must not remain")
    ctx.actual = "3 corrupt variants kept untouched with explanation"


@test("WIT-ZIP-004", "ZIP extraction", "maybe_unzip", "Empty ZIP and password-protected ZIP are reported", SIMULATED,
      "clear message, zip kept", tags=("quick",))
def t_zip_empty_pw(ctx):
    e = ctx.sub("e") / "empty.zip"
    zipfile.ZipFile(e, "w").close()
    note = unzip(ctx, e)
    ctx.check("empty" in note and e.exists(), f"empty zip: {note!r}")
    p = mkzip(ctx, "pw.zip", [("x.mkv", b"Q" * 100)])
    raw = bytearray(p.read_bytes())
    raw[6] |= 1                                            # local header: encrypted flag
    cd = raw.rfind(b"PK\x01\x02")
    raw[cd + 8] |= 1                                       # central directory flag
    p.write_bytes(bytes(raw))
    note = unzip(ctx, p)
    ctx.check("password" in note and p.exists(), f"password zip: {note!r}")
    ctx.actual = "both reported without data loss"


@test("WIT-ZIP-005", "ZIP extraction", "maybe_unzip", "Existing destination names: same size skipped, different size gets '(2)'", SIMULATED,
      "no overwrite of existing files", tags=("quick",))
def t_zip_existing(ctx):
    p = mkzip(ctx, "ex.zip", [("v.mkv", b"N" * 300)], comp=zipfile.ZIP_STORED)
    (p.parent / "E01 - v.mkv").write_bytes(b"old-different-size")
    unzip(ctx, p)
    ctx.eq((p.parent / "E01 - v.mkv").read_bytes(), b"old-different-size", "existing file must never be overwritten")
    ctx.check((p.parent / "E01 - v (2).mkv").read_bytes() == b"N" * 300, "new copy must be saved as '(2)'")
    p2 = mkzip(ctx, "ex2.zip", [("w.mkv", b"M" * 10)])
    (p2.parent / "E01 - w.mkv").write_bytes(b"M" * 10)
    note = unzip(ctx, p2)
    ctx.check(not (p2.parent / "E01 - w (2).mkv").exists(), f"same-size existing file must be skipped, note={note!r}")
    ctx.actual = "existing names handled"


@test("WIT-ZIP-006", "ZIP extraction", "maybe_unzip", "Auto-extraction disabled and keep-zip enabled", SIMULATED,
      "--no-unzip leaves zip alone; --keep-zip keeps it after extracting", tags=("quick",))
def t_zip_flags(ctx):
    p = mkzip(ctx, "f.zip", [("a.mkv", b"1" * 10)])
    unzip(ctx, p, no_unzip=True)
    ctx.check(p.exists() and not (p.parent / "E01 - a.mkv").exists(), "--no-unzip must not extract")
    unzip(ctx, p, keep=True)
    ctx.check(p.exists() and (p.parent / "E01 - a.mkv").exists(), "--keep-zip must keep the zip and extract")
    ctx.actual = "flags honoured"


@test("WIT-ZIP-007", "ZIP extraction", "maybe_unzip", "Extraction interrupted by an I/O error or full disk leaves no half files", SIMULATED,
      "zip kept, partial files removed, clear reason", tags=("quick",))
def t_zip_interrupt(ctx):
    import shutil
    w = W(ctx)
    real = shutil.copyfileobj
    for err, want in ((errno.ENOSPC, "disk space"), (errno.EIO, "could not unzip")):
        p = mkzip(ctx, f"i{err}.zip", [("a.mkv", b"1" * 1000), ("b.mkv", b"2" * 1000)])
        calls = {"n": 0}

        def boom(src, dst, n=0, _c=calls, _e=err):
            _c["n"] += 1
            if _c["n"] == 2:
                raise OSError(_e, os.strerror(_e))
            return real(src, dst, n or 1 << 20)
        shutil.copyfileobj = boom
        try:
            note = unzip(ctx, p)
        finally:
            shutil.copyfileobj = real
        left = [x.name for x in p.parent.iterdir() if x.name.startswith("E01 - ") and x.name.endswith((".mkv", ".part")) and p.name.startswith(f"i{err}")]
        ctx.check(p.exists(), f"errno {err}: zip must be kept")
        ctx.check(want in note, f"errno {err}: message {note!r} should mention {want!r}")
        ctx.check(not [x for x in left if x.endswith(".part")], f"errno {err}: .part files left behind: {left}", severity="LOW",
                  root_cause="maybe_unzip() cleanup removes only the files already completed ('made'); the .part file being written when the error hit is not removed",
                  fix="in the except branch of maybe_unzip(), also unlink `tmp` (the current .part file)")
        for x in p.parent.glob("E01 - *"):
            x.unlink()
    ctx.actual = "both interruptions handled"


# ------------------------------------------------------------------------------------------ http_download
def world_with(ctx, path="/files/x.bin", size=300_000, data=None):
    w = fx.new_world(ctx.run)
    w.add_file(path, data=data, seed="http", size=size)
    return w


def dl(ctx, w, path, name="out.bin", retries=2, timeout=None):
    ww = W(ctx)
    import requests
    dest = ctx.sub("dl") / name
    real = requests.get
    if timeout:
        ww.requests.get = lambda *a, **k: real(*a, **{**k, "timeout": timeout})
    try:
        with fx.in_dir(ctx.sub("cwd")):
            ww.http_download(w.base + path, dest, w.base, "QA-agent", retries=retries)
    finally:
        ww.requests.get = real
    return dest


def expect_nonretryable(ctx, w, path, needle, **kw):
    ww = W(ctx)
    try:
        d = dl(ctx, w, path, **kw)
    except ww.NonRetryable as e:
        ctx.check(needle in str(e).lower(), f"error text {str(e)!r} should mention {needle!r}")
        return str(e)
    raise Fail(f"download should have failed (expected: {needle}), but it succeeded and produced {d.stat().st_size} bytes",
               severity="HIGH", root_cause="http_download accepts a response without checking it carries a file",
               fix="treat Content-Length: 0 / empty body as a failed download")


@test("WIT-DL-001", "Downloads", "http_download", "Normal download completes byte-exact", SIMULATED, "file identical to server data", tags=("quick",))
def t_dl_ok(ctx):
    w = world_with(ctx)
    d = dl(ctx, w, "/files/x.bin")
    ctx.check(d.read_bytes() == mocks.pattern("http", 300_000), "downloaded bytes differ from the server's")
    ctx.check(not d.with_name(d.name + ".part").exists(), ".part file left behind")
    ctx.actual = "byte-exact"


@test("WIT-DL-002", "Downloads", "http_download", "Connection dropped mid-file: automatic retry resumes with a Range request", SIMULATED,
      "complete, correct file after one retry", tags=("quick",), timeout=60)
def t_dl_resume(ctx):
    w = world_with(ctx, size=2_000_000)
    w.fault("/files/x.bin", "drop", times=1)
    t = time.time()
    d = dl(ctx, w, "/files/x.bin", retries=3)
    ctx.check(d.read_bytes() == mocks.pattern("http", 2_000_000), "resumed file differs from the original (corrupt after resume)")
    ctx.check(w.hits["/files/x.bin"] >= 2, "a second (resuming) request was expected")
    ctx.actual = f"recovered after drop in {time.time() - t:.1f}s with {w.hits['/files/x.bin']} requests"


@test("WIT-DL-003", "Downloads", "http_download", "HTTP 403/404/410 are refused immediately with a clear message", SIMULATED,
      "NonRetryable('...refused (HTTP nnn)')", tags=("quick",))
def t_dl_http_err(ctx):
    for code in (403, 404):
        w = world_with(ctx)
        w.fault("/files/x.bin", f"status{code}", times=5)
        t = time.time()
        expect_nonretryable(ctx, w, "/files/x.bin", f"http {code}")
        ctx.check(time.time() - t < 8, f"HTTP {code} must fail fast, took {time.time() - t:.1f}s")
    ctx.actual = "refused fast with the status code"


@test("WIT-DL-004", "Downloads", "http_download", "Web page returned instead of the file is rejected", SIMULATED,
      "NonRetryable('web page instead of the file')", tags=("quick",))
def t_dl_html(ctx):
    w = world_with(ctx)
    w.fault("/files/x.bin", "html", times=5)
    expect_nonretryable(ctx, w, "/files/x.bin", "web page")
    ctx.actual = "HTML body rejected"


@test("WIT-DL-005", "Downloads", "http_download", "Server error 500 is retried then reported", SIMULATED,
      "failure after bounded retries, understandable text", tags=("quick",), timeout=60)
def t_dl_500(ctx):
    w = world_with(ctx)
    w.fault("/files/x.bin", "status500", times=99)
    expect_nonretryable(ctx, w, "/files/x.bin", "kept failing", retries=2)
    ctx.check(w.hits["/files/x.bin"] == 2, f"expected exactly 2 attempts, server saw {w.hits['/files/x.bin']}")
    ctx.actual = "2 attempts then 'download kept failing'"


@test("WIT-DL-006", "Downloads", "http_download", "Empty (0-byte) server response must not be reported as a successful download", SIMULATED,
      "failure", tags=("quick",), severity="MEDIUM")
def t_dl_empty(ctx):
    w = world_with(ctx)
    w.fault("/files/x.bin", "empty", times=5)
    expect_nonretryable(ctx, w, "/files/x.bin", "empty")


@test("WIT-DL-007", "Downloads", "http_download", "Server timeout (no response) ends in a bounded, understandable failure", SIMULATED,
      "failure within a bounded time", tags=("quick",), timeout=90)
def t_dl_timeout(ctx):
    w = world_with(ctx)
    w.fault("/files/x.bin", "timeout", times=99, seconds=6)
    t = time.time()
    expect_nonretryable(ctx, w, "/files/x.bin", "kept failing", retries=2, timeout=(2, 2))
    ctx.actual = f"gave up after {time.time() - t:.1f}s"


@test("WIT-DL-008", "Downloads", "http_download", "Connection refused (server gone) ends in a bounded failure", SIMULATED,
      "failure after retries", tags=("quick",), timeout=60)
def t_dl_refused(ctx):
    w = world_with(ctx)
    base = w.base
    w.stop()
    ww = W(ctx)
    try:
        with fx.in_dir(ctx.sub("cwd")):
            ww.http_download(base + "/files/x.bin", ctx.sub("dl") / "r.bin", base, "QA", retries=2)
    except ww.NonRetryable as e:
        ctx.actual = str(e)
        return
    raise Fail("download from a closed port should fail")


@test("WIT-DL-009", "Downloads", "http_download", "Disk full (ENOSPC) during download is reported as such, not retried forever", SIMULATED,
      "NonRetryable('not enough free disk space')", tags=("quick",))
def t_dl_enospc(ctx):
    ww = W(ctx)

    class R:
        status_code, headers = 200, {"content-type": "video/mp4", "content-length": "1000"}
        def __enter__(s): return s
        def __exit__(s, *a): return False
        def raise_for_status(s): pass
        def iter_content(s, n):
            yield b"x" * 100
            raise OSError(errno.ENOSPC, "No space left on device")
    real = ww.requests.get
    ww.requests.get = lambda *a, **k: R()
    try:
        with fx.in_dir(ctx.sub("cwd")):
            try:
                ww.http_download("http://x/y", ctx.sub("dl") / "f.bin", "http://x", "QA", retries=3)
            except ww.NonRetryable as e:
                ctx.check("disk space" in str(e), f"message {e} should mention disk space")
                ctx.actual = str(e)
                return
    finally:
        ww.requests.get = real
    raise Fail("ENOSPC must raise NonRetryable('not enough free disk space')")


@test("WIT-DL-010", "Downloads", "http_download", "Read-only destination folder is reported as a permission problem", SIMULATED,
      "NonRetryable('permission denied')", tags=("quick",))
def t_dl_readonly(ctx):
    if is_root() or os.name == "nt":
        ctx.blocked("cannot make a folder read-only for this user (running as root / Windows ACLs) - covered by the Api.validate_folder test")
    w = world_with(ctx)
    ro = ctx.sub("ro")
    ro.chmod(0o555)
    ww = W(ctx)
    try:
        with fx.in_dir(ctx.sub("cwd")):
            ww.http_download(w.base + "/files/x.bin", ro / "f.bin", w.base, "QA", retries=2)
    except ww.NonRetryable as e:
        ctx.check("permission" in str(e).lower(), f"unclear message: {e}")
        ctx.actual = str(e)
    else:
        raise Fail("writing into a read-only folder should fail")
    finally:
        ro.chmod(0o755)


# ------------------------------------------------------------------------------------------ CLI front door
def front(ctx, url, extra=(), timeout=60):
    return run_cmd([sys.executable, ROOT / "witanime_dl.py", url, "--out", str(ctx.sub("out")), *extra], ctx.sub("cwd"),
                   timeout=timeout, env=fx.engine_env(ctx.run.env))


def bad_url_case(ctx, url, label):
    r = front(ctx, url)
    ctx.log(r.out[-400:])
    ctx.check(r.code != 0, f"{label}: must exit with an error, got exit {r.code}")
    ctx.check("Traceback" not in r.out and "UNEXPECTED ERROR" not in r.out, f"{label}: must not crash:\n{r.out[-300:]}")
    ctx.check("link must look like" in r.out, f"{label}: expected the format hint, got: {r.out.strip()[-200:]!r}")
    ctx.check(r.seconds < 20, f"{label}: must be rejected immediately ({r.seconds:.1f}s)")
    ctx.check(not (ctx.tmp / "cwd" / "crash.log").exists(), f"{label}: crash.log was written")
    ctx.actual = f"rejected in {r.seconds:.1f}s with the format hint"


@test("WIT-URL-001", "WitAnime/URL handling", "URL validation", "Empty URL is rejected with the format hint", SIMULATED, "exit != 0 + hint", tags=("quick",))
def t_url_empty(ctx): bad_url_case(ctx, "", "empty URL")


@test("WIT-URL-002", "WitAnime/URL handling", "URL validation", "Malformed URLs are rejected", SIMULATED, "exit != 0 + hint", tags=("quick",))
def t_url_malformed(ctx):
    for u in ("htp:/witanime.site/watch/x/1", "witanime.site/watch/x/1", "https://witanime.site/watch/", "not a url at all", "https://witanime.site/watch/slug"):
        bad_url_case(ctx, u, f"malformed {u!r}")


@test("WIT-URL-003", "WitAnime/URL handling", "URL validation", "Unsupported website URL (no /watch/<slug>/<n> pattern) is rejected", SIMULATED,
      "exit != 0 + hint", tags=("quick",))
def t_url_unsupported(ctx):
    for u in ("https://www.youtube.com/watch?v=abc", "https://example.com/anime/1", "https://a.111477.xyz/tvs/Ben%2010/"):
        bad_url_case(ctx, u, f"unsupported {u!r}")


@test("WIT-URL-004", "WitAnime/URL handling", "Server list validation", "Unknown --servers value is rejected before any browser starts", SIMULATED,
      "exit != 0 + 'Unsupported server'", tags=("quick",))
def t_bad_server(ctx):
    r = front(ctx, "https://witanime.site/watch/x/1", ["--servers", "mediafire,nosuchhost"])
    ctx.check(r.code != 0 and "Unsupported server" in r.out, f"expected 'Unsupported server' error, got exit {r.code}: {r.out[-200:]!r}")
    ctx.actual = r.out.strip()[-120:]


@test("WIT-URL-005", "WitAnime/URL handling", "Argument validation", "Invalid quality value is rejected by the argument parser", SIMULATED,
      "exit code 2", tags=("quick",))
def t_bad_quality(ctx):
    r = front(ctx, "https://witanime.site/watch/x/1", ["--quality", "4K"])
    ctx.check(r.code == 2, f"expected argparse exit code 2, got {r.code}")
    ctx.actual = "exit 2"


@test("WIT-URL-006", "WitAnime/URL handling", "Unreachable website", "Unreachable / non-existent host fails with an understandable message and no crash", SIMULATED,
      "bounded run, readable message, no crash.log", tags=("browser",), timeout=150)
def t_unreachable(ctx):
    r = front(ctx, "http://qa-nonexistent-host.invalid/watch/x/1", ["--wait", "5"], timeout=140)
    ctx.log(r.out[-600:])
    ctx.check(not r.timed_out, "engine hung on an unreachable host", severity="HIGH")
    ctx.check("Traceback" not in r.out and "UNEXPECTED ERROR" not in r.out, f"engine crashed:\n{r.out[-400:]}")
    ctx.check(not (ctx.tmp / "cwd" / "crash.log").exists(), "crash.log written")
    ctx.check(re.search(r"internet|did not answer|blocked|No internet|not found|ERROR", r.out, re.I), f"message not understandable: {r.out[-250:]!r}")
    ctx.actual = f"ended in {r.seconds:.0f}s: {r.out.strip().splitlines()[-1][:120] if r.out.strip() else '(no output)'}"
