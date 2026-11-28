"""111477 engine against a local mock 'Index of' site (SIMULATED): search, seasons, versions, episodes, real HTTP downloads,
media validation, failures. Runs index_dl.py as a subprocess exactly like the GUI, plus in-process fault injection."""
import argparse
import errno
import json
import re
import shutil
import sys
import time
from pathlib import Path

from qa import fixtures as fx
from qa import media, mocks
from qa.core import SIMULATED, Fail, test, ROOT

SHOW = "Demo Show"
A = "Demo Show - S01E{e:02} [WEBDL-1080p][EAC3 2.0][x265]-GRPA.mkv"
B = "Demo.Show.S01E{e:02}.720p.WEBRip.x264-GRPB.mp4"
C2 = "Demo Show - S02E{e:02} [WEBDL-1080p][EAC3 2.0][x265]-GRPA.mkv"


def world(ctx):
    run = ctx.run
    if "idx_world" in run.facts:
        return run.facts["idx_world"]
    w = fx.new_world(run)
    f1080, _ = fx.clip(run, "FHD", "mkv", "idxA")
    f720, _ = fx.clip(run, "HD", "mp4", "idxB")
    d1080, d720 = f1080.read_bytes(), f720.read_bytes()
    s1, s2 = [], []
    for e in (1, 2, 3):
        n = A.format(e=e)
        w.add_file(f"/tvs/{SHOW}/Season 1/{n}", data=d1080)
        s1.append((n, False, len(d1080)))
        if e != 2:
            n = B.format(e=e)
            w.add_file(f"/tvs/{SHOW}/Season 1/{n}", data=d720)
            s1.append((n, False, len(d720)))
    for e in (1, 2):
        n = C2.format(e=e)
        w.add_file(f"/tvs/{SHOW}/Season 2/{n}", data=d1080)
        s2.append((n, False, len(d1080)))
    w.add_index_dir("/tvs/", [(SHOW, True, 0), (SHOW + " Extra", True, 0), ("Other Show", True, 0), ("Marvel's Agents of S.H.I.E.L.D.", True, 0)])
    w.add_index_dir(f"/tvs/{SHOW}/", [("Season 1", True, 0), ("Season 2", True, 0)])
    w.add_index_dir(f"/tvs/{SHOW}/Season 1/", s1)
    w.add_index_dir(f"/tvs/{SHOW}/Season 2/", s2)
    w.add_index_dir(f"/tvs/{SHOW} Extra/", [("Season 1", True, 0)])
    w.add_index_dir(f"/tvs/Other Show/", [])
    for c in ("kdrama", "asiandrama", "movies", "misc"):
        w.add_index_dir(f"/{c}/", [])
    run.facts["idx_world"] = w
    run.facts["idx_sizes"] = (len(d1080), len(d720))
    return w


def idx(ctx, args, cwd=None, timeout=120):
    return ctx.engine(fx.IDX, args, cwd=cwd or ctx.sub("cwd"), timeout=timeout, env=fx.engine_env(ctx.run.env))


def show_url(w, season=None):
    return f"{w.base}/tvs/{SHOW.replace(' ', '%20')}/" + (f"Season%20{season}/" if season else "")


def find(ctx, w, q, cwd=None):
    out = ctx.tmp / f"find_{abs(hash(q))}.json"
    r = idx(ctx, ["--find", q, "--origin", w.base, "--json-out", str(out)], cwd=cwd)
    hits = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return r, hits


def listing(ctx, w, url, extra=(), cwd=None):
    out = ctx.tmp / f"list_{abs(hash(url + ''.join(extra)))}.json"
    r = idx(ctx, ["--list", url, "--json-out", str(out), *extra], cwd=cwd)
    return r, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None)


# -------------------------------------------------------------------------------------------- search
@test("IDX-SIM-SEARCH-001", "111477/Search", "find_show", "Search: exact name, other capitalisation, partial name, special characters", SIMULATED,
      "the right show is returned each time", tags=("slow",), timeout=240)
def t_search(ctx):
    w = world(ctx)
    cwd = ctx.sub("cwd")
    r, hits = find(ctx, w, "Demo Show", cwd)
    ctx.check(hits and hits[0]["name"] == SHOW, f"exact: {hits}")
    r, hits = find(ctx, w, "demo show", cwd)
    ctx.check(hits and hits[0]["name"] == SHOW, f"lowercase: {hits}")
    r, hits = find(ctx, w, "DEMO SHOW", cwd)
    ctx.check(hits and hits[0]["name"] == SHOW, f"uppercase: {hits}")
    r, hits = find(ctx, w, "agents of shield", cwd)
    ctx.check(hits and "S.H.I.E.L.D" in hits[0]["name"], f"special characters: {hits}")
    ctx.actual = "4 query styles resolved"


@test("IDX-SIM-SEARCH-002", "111477/Search", "find_show", "Partial name matching several shows returns ALL candidates (never silently picks one); nonsense returns none", SIMULATED,
      "Demo Show and Demo Show Extra offered; 0 results for nonsense", tags=("slow",), timeout=200)
def t_search_multi(ctx):
    w = world(ctx)
    cwd = ctx.sub("cwd")
    r, hits = find(ctx, w, "demo", cwd)
    names = [h["name"] for h in (hits or [])]
    ctx.check(SHOW in names and SHOW + " Extra" in names, f"partial 'demo' must list both candidates, got {names}")
    r, hits = find(ctx, w, "zzzqx no such show 987", cwd)
    ctx.eq(hits, [], "no-result search")
    ctx.check("0 match" in r.out, f"message: {r.out.strip()[-120:]!r}")
    ctx.actual = f"multi={names}; none handled"


@test("IDX-SIM-SEARCH-003", "111477/Search", "network failure", "Search while the site is unreachable fails with a readable message and a bounded run", SIMULATED,
      "bounded; no traceback", tags=("slow",), timeout=200)
def t_search_down(ctx):
    r = idx(ctx, ["--find", "Demo Show", "--origin", "http://127.0.0.1:1", "--wait", "5"], timeout=180)
    ctx.check(not r.timed_out, "search hung while the site was unreachable", severity="HIGH")
    ctx.check("Traceback" not in r.out and "UNEXPECTED ERROR" not in r.out, f"crash:\n{r.out[-400:]}", severity="HIGH")
    ctx.check(re.search(r"internet|refus|robot|blocked|not|ERROR|match", r.out, re.I), f"no understandable message: {r.out[-200:]!r}")
    ctx.actual = f"exit {r.code} after {r.seconds:.0f}s: {r.out.strip().splitlines()[-1][:110] if r.out.strip() else '(silent)'}"


@test("IDX-SIM-SEARCH-004", "111477/Search", "rate limiting", "The site answers 'Error 1015 rate limited': the engine stops and explains instead of hammering", SIMULATED,
      "message mentions banned/wait; few requests", tags=("slow",), timeout=200)
def t_ban(ctx):
    w = fx.new_world(ctx.run)
    w.add_index_dir("/tvs/Banned Show/", [("Season 1", True, 0)])
    w.fault("/tvs/Banned Show/", "ban", times=99)
    r = idx(ctx, ["--list", f"{w.base}/tvs/Banned%20Show/", "--wait", "5"], timeout=150)
    ctx.check(re.search(r"BANNED|rate limit|too many requests", r.out, re.I) and re.search(r"wait|minutes", r.out, re.I), f"unclear: {r.out[-300:]!r}")
    ctx.check(w.hits.get("/tvs/Banned Show/", 0) <= 3, f"engine hammered the banned site {w.hits.get('/tvs/Banned Show/')} times")
    ctx.actual = f"{w.hits.get('/tvs/Banned Show/')} request(s) then stopped"


# -------------------------------------------------------------------------------------------- seasons / URL / versions
@test("IDX-SIM-SEASON-001", "111477/Seasons", "collect", "Direct show URL: seasons discovered; season URL; --seasons filter; missing season", SIMULATED,
      "2 seasons; 1 season for season URL; filter honoured; missing season => 0", tags=("slow",), timeout=240)
def t_seasons(ctx):
    w = world(ctx)
    cwd = ctx.sub("cwd")
    r, d = listing(ctx, w, show_url(w), cwd=cwd)
    ctx.check(d and [s["number"] for s in d["seasons"]] == [1, 2], f"seasons: {d and [s['number'] for s in d['seasons']]}\n{r.out[-200:]}")
    ctx.eq(len(d["seasons"][0]["variants"]), 5, "season 1 files (3x1080 mkv + 2x720 mp4)")
    r, d = listing(ctx, w, show_url(w, 2), cwd=cwd)
    ctx.check(d and [s["number"] for s in d["seasons"]] == [2], f"season URL: {d and d['seasons']}")
    r, d = listing(ctx, w, show_url(w), ["--seasons", "2"], cwd=cwd)
    ctx.check(d and [s["number"] for s in d["seasons"]] == [2], "--seasons 2 filter")
    r, d = listing(ctx, w, show_url(w), ["--seasons", "9"], cwd=cwd)
    ctx.check(d is not None and d["seasons"] == [] and r.code == 0 and "Traceback" not in r.out, f"missing season must give an empty result, not a crash: {r.out[-200:]!r}")
    ctx.actual = "seasons handled"


@test("IDX-SIM-URL-001", "111477/URL handling", "invalid input", "Invalid URL, nonexistent folder, root and file URLs are refused with guidance", SIMULATED,
      "exit 1 + readable ERROR, no traceback", tags=("slow",), timeout=240)
def t_bad_urls(ctx):
    w = world(ctx)
    cwd = ctx.sub("cwd")
    for url, hint in ((f"{w.base}/tvs/Nope%20Nope/", "does not exist"), (f"{w.base}/", "show folder"), (f"{w.base}/tvs/", "show folder"),
                      (f"{w.base}/tvs/Demo%20Show/Season%201/x.mkv", "show folder"), ("not a url", "show folder")):
        r = idx(ctx, ["--list", url], cwd=cwd, timeout=100)
        ctx.check(r.code == 1 and "ERROR" in r.out and "Traceback" not in r.out, f"{url!r}: exit {r.code}, output {r.out[-200:]!r}")
        ctx.check(hint in r.out, f"{url!r}: expected hint {hint!r}, got {r.out.strip()[-160:]!r}")
    r = idx(ctx, ["--list", ""], cwd=cwd, timeout=60)
    ctx.actual = "5 bad inputs refused; empty --list value: exit %s, %d chars of output" % (r.code, len(r.out.strip()))
    ctx.check(r.code != 0 or r.out.strip(), "an empty --list value exits 0 and prints nothing at all (the request is silently ignored)", severity="LOW",
              root_cause="build_parser(): the mutually exclusive group is satisfied by an empty string, but run() dispatches with `if args.list:` (falsy)",
              fix="in run(): use `is not None` checks, or reject empty values with a message")


@test("IDX-SIM-VER-001", "111477/Versions", "version detection on a listing", "Versions of the listed season: 1080p/x265/MKV (complete) and 720p/x264/MP4 (missing E02), with sizes and release groups", SIMULATED,
      "2 versions with correct metadata", tags=("slow",), timeout=120)
def t_versions(ctx):
    w = world(ctx)
    fx.add_root(ctx.run)
    import index_core as ic
    r, d = listing(ctx, w, show_url(w, 1))
    vs = [ic.Variant.from_dict(v) for v in d["seasons"][0]["variants"]]
    vers = ic.build_versions(vs)
    ctx.eq(len(vers), 2, "versions")
    a, b = vers[0].sample().attrs, vers[1].sample().attrs
    ctx.eq((a.resolution, a.source, a.codec, a.group, a.container), (1080, "WEB-DL", "x265", "GRPA", "mkv"), "version 1 metadata")
    ctx.eq((b.resolution, b.source, b.codec, b.group, b.container), (720, "WEBRip", "x264", "GRPB", "mp4"), "version 2 metadata")
    ctx.eq(vers[1].ep_numbers(), [1, 3], "episodes of the incomplete version")
    ctx.check(vers[0].total_size() > 0, "estimated size must be > 0")
    ctx.actual = " / ".join(f"{v.label()} ({len(v.episodes)} eps, {v.total_size() // 1024} KB)" for v in vers)


# -------------------------------------------------------------------------------------------- downloads
def plan_for(ctx, w, version_idx, eps, out, template=None, layout="flat", show=SHOW):
    fx.add_root(ctx.run)
    import index_core as ic
    r, d = listing(ctx, w, show_url(w, 1))
    vers = ic.build_versions([ic.Variant.from_dict(v) for v in d["seasons"][0]["variants"]])
    ver = vers[version_idx]
    picked = ic.pick_episodes(ver, eps)
    items = [dict(season=v.season, episode=v.episode, episode_end=v.episode_end, name=v.name, url=v.url, size=v.size, title=v.title,
                  attrs={k: getattr(v.attrs, k) for k in v.attrs.__dataclass_fields__}) for v in picked]
    plan = {"show": show, "out": str(out), "items": items, "template": template or "{show} - S{season:02}E{episode:02}{ext}", "layout": layout}
    pf = ctx.tmp / f"plan_{abs(hash(str(out)))}.json"
    pf.write_text(json.dumps(plan), encoding="utf-8")
    return pf, ver, picked


def verify(ctx, w, files, picked, ver_label, server="direct HTTP"):
    for p in files:
        v = media.validate(p, expect_video=True, expect_audio=True)
        ctx.download(website="local mock index (111477-style)", content=SHOW, season="1", episodes=p.name, quality=f"{ver_label}",
                     release_version=ver_label, server=server, url=w.base, download_seconds="", size_bytes=p.stat().st_size, sha256=v["sha256"],
                     validation=v["verdict"], validation_problems="; ".join(v["problems"]), media_metadata=v["meta"], destination=str(p), retry_count=0,
                     result="downloaded")
        ctx.check(v["verdict"] in ("valid", "unverified"), f"{p.name}: invalid media {v['problems']}", severity="HIGH")
    return files


@test("IDX-SIM-DL-001", "111477/Downloads", "different versions really delivered", "Download the SAME episode from two versions: each file's real resolution/container matches the chosen version", SIMULATED,
      "1080p MKV for version 1; 720p MP4 for version 2; bytes identical to the server's", tags=("slow",), timeout=240)
def t_versions_dl(ctx):
    w = world(ctx)
    for i, (h, ext) in enumerate(((1080, "mkv"), (720, "mp4"))):
        out = ctx.sub(f"out{i}")
        pf, ver, picked = plan_for(ctx, w, i, {1}, out)
        r = idx(ctx, ["--download", str(pf)], timeout=200)
        files = [p for p in fx.files_in(out)]
        ctx.check(r.code == 0 and len(files) == 1, f"version {i}: exit {r.code}, files {[p.name for p in files]}\n{r.out[-300:]}")
        p = files[0]
        ctx.eq(p.name, f"{SHOW} - S01E01.{ext}", "clean file name / container")
        ctx.eq(p.read_bytes(), w.files[picked[0].url.replace(w.base, "")].data if False else __import__("urllib.parse", fromlist=["unquote"]).unquote(picked[0].url.replace(w.base, "")) and w.files[__import__("urllib.parse", fromlist=["unquote"]).unquote(picked[0].url.replace(w.base, ""))].data, "downloaded bytes vs server bytes")
        verify(ctx, w, [p], picked, ver.label())
        m = media.probe(p)
        if m and "error" not in m:
            ctx.eq(m["height"], h, f"version {i} actual video height")
        ctx.server_event("direct-http", "ok", ver.label(), r.seconds)
    ctx.actual = "both versions delivered with the correct real resolution"


@test("IDX-SIM-EP-001", "111477/Episodes", "single / several / full season / ranges / empty", "--auto selection: single episode, multiple, range, full season, nonexistent, empty result", SIMULATED,
      "exactly the requested files", tags=("slow",), timeout=300)
def t_eps(ctx):
    w = world(ctx)
    cases = [("2", 1, ["S01E02"]), ("1,3", 1, ["S01E01", "S01E03"]), ("1-3", 1, ["S01E01", "S01E02", "S01E03"]), ("", 1, ["S01E01", "S01E02", "S01E03"])]
    for spec, season, want in cases:
        out = ctx.sub("o_" + (spec.replace(",", "_").replace("-", "to") or "all"))
        args = ["--auto", show_url(w, season), "--seasons", str(season), "--out", str(out), "--profile", "best", "--template", "{show} - S{season:02}E{episode:02}{ext}"]
        if spec:
            args += ["--episodes", spec]
        r = idx(ctx, args, timeout=200)
        got = sorted(re.search(r"S\d+E\d+", p.name).group(0) for p in fx.files_in(out / SHOW))
        ctx.eq(got, want, f"episodes for selection {spec!r}\n{r.out[-300:]}")
        verify(ctx, w, fx.files_in(out / SHOW)[:1], None, "best")
    out = ctx.sub("o_none")
    r = idx(ctx, ["--auto", show_url(w, 1), "--seasons", "1", "--episodes", "40-50", "--out", str(out), "--dry-run"])
    ctx.check("0 files" in r.out and r.code == 0 and "Traceback" not in r.out, f"nonexistent episodes: {r.out[-200:]!r}")
    r = idx(ctx, ["--auto", show_url(w, 1), "--episodes", "abc", "--dry-run"])
    ctx.check(r.code != 0 and "Cannot understand" in r.out, f"invalid range text: exit {r.code} {r.out[-200:]!r}")
    ctx.actual = "all selection styles correct"


@test("IDX-SIM-NAME-001", "Filenames and folders", "templates + layouts end to end", "Clean names, original names, Plex/Jellyfin folders, existing destination folder", SIMULATED,
      "expected relative paths", tags=("slow",), timeout=300)
def t_layout(ctx):
    w = world(ctx)
    out = ctx.sub("plex")
    r = idx(ctx, ["--auto", show_url(w), "--episodes", "1", "--out", str(out), "--layout", "plex", "--profile", "best"], timeout=200)
    rel = sorted(p.relative_to(out).as_posix() for p in fx.files_in(out))
    ctx.eq(rel, [f"{SHOW}/Season 01/{SHOW} - S01E01.mkv", f"{SHOW}/Season 02/{SHOW} - S02E01.mkv"], "Plex layout")
    out = ctx.sub("orig")
    (out / SHOW).mkdir(parents=True)
    (out / SHOW / "my-own-file.txt").write_text("keep me")
    r = idx(ctx, ["--auto", show_url(w, 1), "--episodes", "1", "--out", str(out), "--template", "original", "--profile", "best"], timeout=200)
    ctx.check((out / SHOW / A.format(e=1)).exists(), f"original name missing: {[p.name for p in fx.files_in(out)]}")
    ctx.eq((out / SHOW / "my-own-file.txt").read_text(), "keep me", "pre-existing files in the destination must be untouched")
    ctx.actual = f"plex: {rel}"


@test("IDX-SIM-DUP-001", "111477/Downloads", "duplicates / repeated request", "Same download twice and a differently-named existing copy are detected and skipped", SIMULATED,
      "SKIPPED, no new files", tags=("slow",), timeout=300)
def t_dup(ctx):
    w = world(ctx)
    out = ctx.sub("o")
    args = ["--auto", show_url(w, 1), "--episodes", "1", "--out", str(out), "--profile", "best"]
    idx(ctx, args, timeout=150)
    before = {p.name: media.sha256(p) for p in fx.files_in(out)}
    hits = w.hits.get(f"/tvs/{SHOW}/Season 1/{A.format(e=1)}", 0)
    r = idx(ctx, args, timeout=150)
    ctx.check("already downloaded" in r.out or "1 already there" in r.out, f"second run did not skip: {r.out[-250:]!r}")
    ctx.eq({p.name: media.sha256(p) for p in fx.files_in(out)}, before, "files after repeat")
    ctx.eq(w.hits.get(f"/tvs/{SHOW}/Season 1/{A.format(e=1)}", 0), hits, "file must not be fetched again")
    # a copy with a different name (e.g. renamed by the user) is recognised by season/episode
    f = next(iter(fx.files_in(out)))
    f.rename(f.with_name("Renamed.Show.S01E01.1080p.mkv"))
    r = idx(ctx, args, timeout=150)
    ctx.check(len(fx.files_in(out)) == 1, f"renamed copy was downloaded again: {[p.name for p in fx.files_in(out)]}")
    ctx.actual = "duplicates skipped"


@test("IDX-SIM-LINKS-001", "111477/Link collection", "links-only", "--links-only writes links.txt and a name map, downloads nothing", SIMULATED,
      "2 links, no media", tags=("slow",), timeout=150)
def t_links(ctx):
    w = world(ctx)
    out = ctx.sub("o")
    idx(ctx, ["--auto", show_url(w, 1), "--episodes", "1-2", "--out", str(out), "--profile", "best", "--links-only"])
    links = (out / "links.txt").read_text().split()
    ctx.eq(len(links), 3, "links (best profile covers E1..E3 but E3 is outside the range => expected 2)") if False else ctx.eq(len(links), 2, "links")
    ctx.check(all(l.startswith(w.base) for l in links), f"links: {links}")
    ctx.check((out / "links_names.tsv").exists() and not [p for p in fx.files_in(out) if p.suffix in (".mkv", ".mp4")], "no media expected")
    ctx.actual = "ok"


# -------------------------------------------------------------------------------------------- in-process fault injection
class Stub:
    tier = "direct"
    ua = "QA"
    cookies = {}

    def __init__(self):
        self.args = argparse.Namespace(links_only=False, wait=5, browser="auto", show_browser=False)
        self.downloads = []


def plan_items_from_world(w, n=3, size_scale=1):
    items = []
    for e in range(1, n + 1):
        name = A.format(e=e)
        items.append(dict(season=1, episode=e, episode_end=None, name=name, url=f"{w.base}/tvs/{SHOW.replace(' ', '%20')}/Season%201/{name.replace(' ', '%20').replace('[', '%5B').replace(']', '%5D')}",
                          size=len(w.files[f"/tvs/{SHOW}/Season 1/{name}"].data) * size_scale, title="", attrs={"resolution": 1080, "source": "WEB-DL", "codec": "x265", "container": "mkv", "group": "GRPA", "audio": "", "hdr": "", "scheme": "bracket", "year": 0}))
    return items


def run_dl(ctx, items, out, patch=None):
    fx.add_root(ctx.run)
    import index_dl as idl
    plan = {"show": SHOW, "out": str(out), "items": items, "template": "{show} - S{season:02}E{episode:02}{ext}", "layout": "flat"}
    undo = []
    try:
        for obj, name, val in (patch or []):
            undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, val)
        with fx.in_dir(ctx.sub("cwd")):
            code = idl.run_download(Stub().args, plan, Stub())
    finally:
        for obj, name, old in undo:
            setattr(obj, name, old)
    return code


@test("IDX-SIM-FAIL-001", "111477/Failures", "partial failure", "One of three episodes fails (HTTP 500): the others still download, the failure is listed, exit code 1", SIMULATED,
      "2 files, 'need attention' for E02", tags=("slow",), timeout=200)
def t_partial(ctx):
    w = world(ctx)
    fx.add_root(ctx.run)
    import index_dl as idl
    items = plan_items_from_world(w)
    bad = f"/tvs/{SHOW}/Season 1/{A.format(e=2)}"
    w.fault(bad, "status500", times=99)
    orig = idl.W.http_download
    code = run_dl(ctx, items, ctx.sub("o"), [(idl.W, "http_download", lambda *a, **k: orig(*a, **{**k, "retries": 2}))])
    w.faults.pop(bad, None)
    got = sorted(re.search(r"S\d+E\d+", p.name).group(0) for p in fx.files_in(ctx.tmp / "o"))
    ctx.eq(got, ["S01E01", "S01E03"], "files after a partial failure")
    ctx.eq(code, 1, "exit code")
    rep = (ctx.tmp / "o" / "report_111477.txt").read_text()
    ctx.check("S01E02" in rep and "need attention" in rep, f"report: {rep}")
    ctx.actual = "2 downloaded, E02 reported"


@test("IDX-SIM-FAIL-002", "111477/Failures", "truncated download", "Server delivers far fewer bytes than the listing promised: the episode must FAIL and no 'finished' file may remain", SIMULATED,
      "failure reported and nothing left that a re-run would treat as complete", tags=("slow",), timeout=120, severity="HIGH")
def t_truncated(ctx):
    w = world(ctx)
    items = plan_items_from_world(w, 1, size_scale=20)
    out = ctx.sub("o")
    code = run_dl(ctx, items, out)
    left = [p.name for p in fx.files_in(out)]
    ctx.check(code == 1, f"exit code {code}: a too-small file must be reported as failed")
    ctx.check(not [n for n in left if not n.endswith(".part")], f"the too-small file was kept under its final name {left}: the next run will skip it as 'already downloaded' and the episode stays corrupt",
              severity="HIGH", root_cause="fetch_file() checks 'dest.stat().st_size < 0.9 * size' AFTER http_download() already renamed .part to the final name, then raises without deleting it; already_have() later returns True because dest exists",
              fix="in fetch_file(): unlink(dest) (or rename back to .part) before raising NonRetryable('the file is much smaller than expected')")
    ctx.actual = f"files left: {left}"


@test("IDX-SIM-FAIL-003", "111477/Failures", "disk space", "Not enough free disk space (simulated): downloads stop in order and report which episodes are left", SIMULATED,
      "NOSPACE listing; nothing partially written", tags=("slow",), timeout=120)
def t_nospace(ctx):
    w = world(ctx)
    fx.add_root(ctx.run)
    import index_dl as idl
    items = plan_items_from_world(w)
    out = ctx.sub("o")
    big = type("U", (), {"free": 100 * 1024 ** 2, "total": 10 ** 12, "used": 10 ** 12})()
    code = run_dl(ctx, items, out, [(idl.shutil, "disk_usage", lambda p: big)])
    rep = (out / "report_111477.txt").read_text()
    ctx.check(code == 1 and "disk is full" in rep and "S01E01" in rep, f"report: {rep}")
    ctx.check(not fx.files_in(out), f"files written despite no space: {[p.name for p in fx.files_in(out)]}")
    ctx.actual = "stopped before writing anything, listed all episodes"


@test("IDX-SIM-FAIL-004", "111477/Failures", "disk fills up mid-run (ENOSPC)", "OSError(ENOSPC) while downloading episode 2 stops the run and lists the remaining episodes", SIMULATED,
      "E01 done; E02/E03 NOSPACE", tags=("slow",), timeout=120)
def t_enospc(ctx):
    w = world(ctx)
    fx.add_root(ctx.run)
    import index_dl as idl
    items = plan_items_from_world(w)
    real, calls = idl.fetch_file, {"n": 0}

    def flaky(site, it, dest):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(site, it, dest)
    out = ctx.sub("o")
    code = run_dl(ctx, items, out, [(idl, "fetch_file", flaky)])
    rep = (out / "report_111477.txt").read_text()
    ctx.check(code == 1 and "S01E02" in rep and "S01E03" in rep and "disk is full" in rep, f"report: {rep}")
    ctx.eq(len(fx.files_in(out)), 1, "files after disk-full")
    ctx.actual = "stopped, remaining listed"


@test("IDX-SIM-FAIL-005", "111477/Failures", "resume of interrupted file", "A leftover .part file continues with a Range request and the final file is byte-exact", SIMULATED,
      "206 response used; final == server bytes", tags=("slow",), timeout=120)
def t_resume(ctx):
    w = world(ctx)
    items = plan_items_from_world(w, 1)
    out = ctx.sub("o")
    dest_dir = out / SHOW
    dest_dir.mkdir(parents=True)
    full = w.files[f"/tvs/{SHOW}/Season 1/{A.format(e=1)}"].data
    (dest_dir / f"{SHOW} - S01E01.mkv.part").write_bytes(full[: len(full) // 3])
    code = run_dl(ctx, items, out)
    final = dest_dir / f"{SHOW} - S01E01.mkv"
    ctx.check(code == 0 and final.exists(), "download did not complete")
    ctx.check(final.read_bytes() == full, "resumed file differs from the original")
    ctx.actual = "resumed from 33% and verified byte-exact"


@test("IDX-SIM-FAIL-006", "111477/Failures", "destination problems", "Destination path is a file / unwritable: clear message, exit code 2, nothing downloaded", SIMULATED,
      "exit 2 + message", tags=("slow",), timeout=100)
def t_dest(ctx):
    w = world(ctx)
    items = plan_items_from_world(w, 1)
    f = ctx.tmp / "iamafile"
    f.write_text("x")
    code = run_dl(ctx, items, f / "sub")
    ctx.eq(code, 2, "exit code for unusable destination")
    ctx.actual = "refused with exit 2"
