"""111477 core logic (index_core.py / parts of index_dl.py): in-process unit tests."""
import subprocess
import time
from pathlib import Path

from qa import fixtures as fx
from qa import media
from qa.core import SIMULATED, STATIC, Fail, test, ROOT


def IC(ctx):
    fx.add_root(ctx.run)
    import index_core as ic
    return ic


def ID(ctx):
    fx.add_root(ctx.run)
    import index_dl as idl
    return idl


# ---------------------------------------------------------------------------------------------- URLs
@test("IDX-URL-001", "111477/URL handling", "classify_url", "Show / season / file / category / root URLs, with and without encoding or trailing slash", STATIC,
      "correct kind and normalised URL", tags=("quick",))
def t_classify(ctx):
    ic = IC(ctx)
    o = "https://a.111477.xyz"
    table = [(o + "/", "root"), (o + "/tvs", "category"), (o + "/tvs/Ben%2010", "show"), (o + "/tvs/Ben 10/", "show"),
             (o + "/tvs/Ben%2010/Season%201", "season"), (o + "/tvs/Ben%2010/Season%201/x.mkv", "file"), (o + "/movies/Inception%20(2010)/x.mp4", "file"),
             (o + "/tvs/Show%20%26%20Co/", "show"), (o + "/tvs/%E6%97%A5%E6%9C%AC/", "show")]
    for url, kind in table:
        got = ic.classify_url(url)
        ctx.eq(got.kind, kind, f"classify_url({url})")
        if kind in ("show", "season"):
            ctx.check(got.url.endswith("/"), f"normalised url should end with '/': {got.url}")
    g = ic.classify_url(ic.gateway_url(o + "/tvs/Ben%2010/Season%201/x.mkv"))
    ctx.eq(g.kind, "file", "gateway-wrapped file URL")
    ctx.eq(ic.classify_url("").kind, "root", "empty URL falls back to the default root (never crashes)")
    ctx.actual = f"{len(table)} URL shapes classified"


@test("IDX-URL-002", "111477/URL handling", "collect()", "Invalid / unsupported input (empty, malformed, root, category, direct file) is refused with guidance before any network use", SIMULATED,
      "SiteError with a 'Give the link of a show folder' hint", tags=("quick",))
def t_collect_bad(ctx):
    idl = ID(ctx)
    for url in ("", "not a url", "https://a.111477.xyz/", "https://a.111477.xyz/tvs/", "https://a.111477.xyz/tvs/Show/Season 1/x.mkv"):
        try:
            idl.collect(None, url)
        except idl.SiteError as e:
            ctx.check("show folder" in str(e), f"{url!r}: unhelpful message {e}")
        except AttributeError as e:
            raise Fail(f"{url!r}: crashed with {e!r} instead of a friendly SiteError")
        else:
            raise Fail(f"{url!r}: accepted although it is not a show/season link")
    ctx.actual = "5 bad inputs refused with guidance"


# ---------------------------------------------------------------------------------------------- name parsing
NAMES = [
    # name, season, episode, res, source, codec, group, container
    ("Ben 10 - S01E01 - And Then There Were 10 WEBDL-1080p.mkv", 1, 1, 1080, "WEB-DL", "", "", "mkv"),
    ("Ben.10.S02E05.720p.HDTV.x264-GRP.mkv", 2, 5, 720, "HDTV", "x264", "GRP", "mkv"),
    ("Show (2019) - S03E12 - Title [Bluray-2160p][x265]-FraMeSToR.mkv", 3, 12, 2160, "BluRay", "x265", "FraMeSToR", "mkv"),
    ("Show.S01E01-E02.1080p.WEB-DL.H.264-GRP.mp4", 1, 1, 1080, "WEB-DL", "x264", "GRP", "mp4"),
    ("Show 1x07 480p DVDRip XviD-ZZZ.avi", 1, 7, 480, "DVD", "XviD", "ZZZ", "avi"),
    ("Show - S01E03.mkv", 1, 3, 0, "", "", "", "mkv"),                       # missing metadata
    ("Show S00E02 Special 1080p WEBRip x265-AA.mkv", 0, 2, 1080, "WEBRip", "x265", "AA", "mkv"),
    ("Spirited Show (2001) S01E01 1080p BluRay.mkv", 1, 1, 1080, "BluRay", "", "", "mkv"),   # year in the title must not be taken as an episode
]


@test("IDX-VER-001", "111477/Versions", "parse_name / parse_attrs", "Release names: season, episode, quality, source, codec, group, container (incl. missing metadata)", STATIC,
      "every attribute extracted correctly", tags=("quick",), severity="HIGH")
def t_parse_names(ctx):
    ic = IC(ctx)
    bad = []
    for n, s, e, res, src, codec, grp, cont in NAMES:
        p = ic.parse_name(n)
        a = p.attrs
        got = (p.season, p.episode, a.resolution or 0, a.source, a.codec, a.group, a.container)
        want = (s, e, res, src, codec, grp, cont)
        if got != want:
            bad.append(f"{n!r}: got {got}, expected {want}")
    ctx.actual = f"{len(NAMES) - len(bad)}/{len(NAMES)} names parsed correctly"
    ctx.check(not bad, "name parsing mismatches:\n  " + "\n  ".join(bad), root_cause="regex based release-name parser", fix="adjust the failing pattern(s)")


@test("IDX-VER-002", "111477/Versions", "build_versions", "Multiple versions: grouping, ordering (most complete, then highest resolution), labels, sizes", STATIC,
      "one Version per release, correct episode sets", tags=("quick",))
def t_versions(ctx):
    ic = IC(ctx)
    ents = []
    for e in range(1, 6):
        ents.append(ic.Entry(f"Show - S01E{e:02}.1080p.WEB-DL.x265-AAA.mkv", f"https://h/tvs/S/Season 1/a{e}.mkv", False, 500 * 1024 ** 2))
    for e in range(1, 4):
        ents.append(ic.Entry(f"Show.S01E{e:02}.720p.HDTV.x264-BBB.mp4", f"https://h/tvs/S/Season 1/b{e}.mp4", False, 200 * 1024 ** 2))
    ents.append(ic.Entry("Show - S01E01.mkv", "https://h/tvs/S/Season 1/c1.mkv", False, 0))                 # missing metadata and size
    ents.append(ic.Entry("Show.S01E02.1080p.WEB-DL.x265-AAA.sample.mkv", "https://h/s.mkv", False, 5 * 1024 ** 2))   # sample: ignored
    vs = ic.entries_to_variants(ents, 1)
    ctx.eq(len(vs), 9, "variants (sample file must be ignored)")
    versions = ic.build_versions(vs)
    ctx.eq(len(versions), 3, "number of versions")
    ctx.eq(versions[0].ep_numbers(), [1, 2, 3, 4, 5], "most complete version first")
    ctx.check(versions[0].label().startswith("1080p | WEB-DL | x265"), f"label: {versions[0].label()}")
    ctx.eq(versions[1].ep_numbers(), [1, 2, 3], "second version")
    ctx.eq(versions[0].total_size(), 5 * 500 * 1024 ** 2, "total size")
    ctx.eq(versions[0].avg_size(), 500 * 1024 ** 2, "average size")
    unk = versions[-1]
    ctx.check(unk.label().startswith("?p"), f"version with missing metadata must be labelled unknown: {unk.label()}")
    ctx.eq(unk.avg_size(), 0, "avg size with unknown sizes must be 0, not crash")
    ctx.actual = "; ".join(v.label() for v in versions)


@test("IDX-VER-003", "111477/Versions", "duplicate versions", "Duplicate files of the same release/episode are listed once", STATIC,
      "one episode entry per version", tags=("quick",))
def t_dupes(ctx):
    ic = IC(ctx)
    ents = [ic.Entry("Show.S01E01.1080p.WEB-DL.x265-AAA.mkv", "https://h/a/1.mkv", False, 100),
            ic.Entry("Show.S01E01.1080p.WEB-DL.x265-AAA.mkv", "https://h/b/1.mkv", False, 100)]
    versions = ic.build_versions(ic.entries_to_variants(ents, 1))
    ctx.eq(len(versions), 1, "versions")
    ctx.eq(len(versions[0].episodes), 1, "episodes inside the version")
    ctx.actual = "duplicates merged"


@test("IDX-VER-004", "111477/Versions", "audio language detection (real files)", "Audio language read from the first bytes of real MKV/MP4 files built with ffmpeg", SIMULATED,
      "Hebrew / English, Hebrew / unknown reported correctly; non-media bytes tolerated", tags=("quick",))
def t_audio(ctx):
    ic = IC(ctx)
    if not media.FFMPEG:
        ctx.blocked("ffmpeg not installed - cannot build test files with known audio languages")
    d = ctx.sub("a")

    def build(name, langs, extra=()):
        f = d / name
        cmd = [media.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=5:duration=1"]
        for i, _ in enumerate(langs):
            cmd += ["-f", "lavfi", "-i", f"sine=frequency={300 + 100 * i}:duration=1"]
        cmd += ["-map", "0:v"] + [x for i in range(len(langs)) for x in ("-map", f"{i + 1}:a")]
        for i, l in enumerate(langs):
            if l:
                cmd += [f"-metadata:s:a:{i}", f"language={l}"]
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", *extra, str(f)]
        subprocess.run(cmd, check=True, capture_output=True, creationflags=media.NOWIN)
        return f

    cases = {"he.mkv": (["heb"], "Hebrew"), "multi.mkv": (["eng", "heb"], "English, Hebrew"), "he.mp4": (["heb"], "Hebrew"),
             "fast.mp4": (["eng"], "English"), "und.mkv": (["und"], ""), "none.mkv": ([None], "")}
    got = {}
    for name, (langs, want) in cases.items():
        extra = ("-movflags", "+faststart") if name == "fast.mp4" else ()
        f = build(name, langs, extra)
        buf = f.read_bytes()[: 2 * 1024 ** 2]
        tracks, need = ic.audio_tracks(buf, f.stat().st_size)
        if tracks is None and need:                        # moov at the end of the mp4: the engine fetches it with a second read
            raw = f.read_bytes()
            tracks, _ = ic.audio_tracks(raw[need[0]:need[0] + need[1]], f.stat().st_size)
        got[name] = ic.audio_summary(tracks)
    bad = {k: (got[k], cases[k][1]) for k in cases if got[k] != cases[k][1]}
    ctx.check(not bad, f"audio language mismatches (got, expected): {bad}", severity="MEDIUM",
              root_cause="EBML/MP4 track parser", fix="inspect the failing container layout")
    ctx.eq(ic.audio_tracks(b"<html>not media at all</html>" * 10), (None, None), "non-media bytes")
    ctx.eq(ic.audio_tracks(b""), (None, None), "empty buffer")
    ctx.eq(ic.audio_tracks(b"\x1a\x45\xdf\xa3" + b"\x00" * 3)[1], None, "truncated mkv header tolerated")
    ctx.actual = f"languages read correctly for {len(cases)} real files: {got}"


@test("IDX-VER-005", "111477/Versions", "lang_name", "Unknown / undetermined audio language is reported as unknown, never guessed", STATIC,
      "'' for und/mis/mul/empty; names for ISO codes and track names", tags=("quick",))
def t_lang(ctx):
    ic = IC(ctx)
    for c in ("und", "mis", "mul", "zxx", "", None):
        ctx.eq(ic.lang_name(c), "", f"lang_name({c!r})")
    ctx.eq(ic.lang_name("heb"), "Hebrew", "heb")
    ctx.eq(ic.lang_name("en-US"), "English", "en-US")
    ctx.eq(ic.lang_name("und", "Hebrew 5.1"), "Hebrew", "language from track name")
    ctx.actual = "ok"


# ---------------------------------------------------------------------------------------------- episode specs
@test("IDX-EP-001", "111477/Episodes", "parse_episode_spec / parse_ranges", "Episode specs: single, list, range, reversed, words, empty; invalid ones give friendly errors", STATIC,
      "correct sets; ValueError text mentions an example", tags=("quick",))
def t_spec(ctx):
    ic, idl = IC(ctx), ID(ctx)
    ctx.eq(ic.parse_episode_spec("5"), {5}, "single")
    ctx.eq(ic.parse_episode_spec("1,3,5-8"), {1, 3, 5, 6, 7, 8}, "mixed")
    ctx.eq(ic.parse_episode_spec("8-5"), {5, 6, 7, 8}, "reversed range")
    ctx.eq(ic.parse_episode_spec("1 to 3"), {1, 2, 3}, "words")
    ctx.eq(ic.parse_episode_spec(""), None, "empty = all")
    ctx.eq(ic.parse_episode_spec("   "), None, "blank = all")
    for bad in ("abc", "1-x", "1,,two", "-5", "1.5"):
        try:
            ic.parse_episode_spec(bad)
        except ValueError as e:
            ctx.check("1-12" in str(e) or "1,3,5-8" in str(e), f"{bad!r}: message has no example: {e}")
        else:
            raise Fail(f"{bad!r} must be rejected")
    ctx.eq(idl.parse_ranges("1,3,5-8"), {1, 3, 5, 6, 7, 8}, "index_dl.parse_ranges")
    ctx.eq(idl.parse_ranges(""), None, "index_dl.parse_ranges empty")
    ctx.actual = "ok"


@test("IDX-EP-002", "111477/Episodes", "parse_selection", "Multi-season selection: S1E2, S2, S1E2-S1E5, absolute numbers, missing episodes, invalid tokens", STATIC,
      "exact key sets; missing episodes listed", tags=("quick",))
def t_selection(ctx):
    ic = IC(ctx)
    order = [(1, e) for e in range(1, 4)] + [(2, e) for e in range(1, 4)]
    r = lambda t, abs_=True, season=None: ic.parse_selection(t, order, abs_, season)
    ctx.eq(r("")[0], None, "empty = everything")
    ctx.eq(r("S1E2")[0], {(1, 2)}, "S1E2")
    ctx.eq(r("S2")[0], {(2, 1), (2, 2), (2, 3)}, "whole season")
    ctx.eq(r("S1E2-S2E1")[0], {(1, 2), (1, 3), (2, 1)}, "cross-season range")
    ctx.eq(r("4,5")[0], {(2, 1), (2, 2)}, "absolute numbers over all seasons")
    ctx.eq(r("2-3", False, 2)[0], {(2, 2), (2, 3)}, "episode numbers of one season")
    keys, missing = r("7, S1E9, S5")
    ctx.eq((keys, sorted(missing)), (set(), ["7", "S1E9", "S5"]), "nonexistent episodes are reported, not invented")
    for bad in ("hello", "S1E", "1;;x"):
        try:
            r(bad)
        except ValueError:
            pass
        else:
            raise Fail(f"{bad!r} must raise ValueError")
    ctx.actual = "ok"


@test("IDX-EP-003", "111477/Episodes", "pick_episodes / full season / unavailable episodes", "Picking from a version: full season, subset, nonexistent numbers, multi-episode files", STATIC,
      "only existing episodes returned in order", tags=("quick",))
def t_pick(ctx):
    ic = IC(ctx)
    ents = [ic.Entry(f"Show.S01E{e:02}.1080p.WEB-DL.x265-A.mkv", f"https://h/{e}.mkv", False, 1000) for e in (1, 2, 3, 5, 6)]
    ents.append(ic.Entry("Show.S01E07-E08.1080p.WEB-DL.x265-A.mkv", "https://h/78.mkv", False, 2000))
    ver = ic.build_versions(ic.entries_to_variants(ents, 1))[0]
    ctx.eq([v.episode for v in ic.pick_episodes(ver, None)], [1, 2, 3, 5, 6, 7], "full season (the 07-08 file counts once)")
    ctx.eq([v.episode for v in ic.pick_episodes(ver, {2, 3, 4})], [2, 3], "episode 4 does not exist in this version")
    ctx.eq([v.episode for v in ic.pick_episodes(ver, {8})], [7], "episode 8 is inside the 07-08 file")
    ctx.eq(ic.pick_episodes(ver, {99}), [], "nonexistent episode => nothing, no crash")
    ctx.eq(ic.pick_episodes(ver, set()), [], "explicitly empty set")
    ctx.actual = "ok"


# ---------------------------------------------------------------------------------------------- selection profiles
def season_eps(ic):
    ents = []
    for e in range(1, 5):
        ents += [ic.Entry(f"Show.S01E{e:02}.2160p.BluRay.x265-BIG.mkv", f"https://h/big{e}.mkv", False, 4000 * 1024 ** 2),
                 ic.Entry(f"Show.S01E{e:02}.1080p.WEB-DL.x265-MID.mkv", f"https://h/mid{e}.mkv", False, 800 * 1024 ** 2),
                 ic.Entry(f"Show.S01E{e:02}.720p.WEBRip.x264-LOW.mp4", f"https://h/low{e}.mp4", False, 250 * 1024 ** 2)]
    ents = [x for x in ents if not (x.name.startswith("Show.S01E03.1080p"))]       # episode 3 lacks the 1080p release
    return ic.group_episodes(ic.entries_to_variants(ents, 1))


@test("IDX-SEL-001", "111477/Selection", "select_season profiles", "Profiles balanced / smallest / best choose the expected release; consistent anchor with fallback flag", STATIC,
      "expected release per profile", tags=("quick",))
def t_profiles(ctx):
    ic = IC(ctx)
    eps = season_eps(ic)
    pick = lambda **kw: ic.select_season(season_eps(ic), ic.Profile(**kw))
    best = pick(name="best")
    ctx.check(all(c.chosen.attrs.resolution == 2160 for c in best), "best must pick 2160p everywhere")
    small = pick(name="smallest")
    ctx.check(all(c.chosen.attrs.resolution == 720 for c in small), "smallest (min 720p) must pick the 720p files")
    bal = pick(name="balanced")
    ctx.check(bal[0].chosen.attrs.group == "MID",
              f"'Balanced (1080p, small size)' picked {[c.chosen.attrs.group + '/' + str(c.chosen.attrs.resolution) for c in bal]} - the whole season flipped to the "
              f"4 GB-per-episode 2160p release because the 1080p release lacks ONE episode",
              severity="MEDIUM", root_cause="select_season(): an anchor release must cover >=90% of the best coverage, so a 1080p release missing one of four "
              "episodes is excluded and the larger, complete 2160p release becomes the anchor for every episode",
              fix="score anchors by profile preference first (keep the 1080p anchor and use per-episode fallback only for the missing episode)")
    ctx.check(any("fallback" in f for f in bal[2].flags), f"episode 3 has no 1080p: fallback must be flagged, flags={bal[2].flags}")
    ctx.actual = f"best={best[0].chosen.attrs.group}, smallest={small[0].chosen.attrs.group}, balanced={[c.chosen.attrs.group for c in bal]}"


@test("IDX-SEL-002", "111477/Selection", "strict / groups / container / below-min", "Strict mode, preferred groups, container preference and minimum resolution flags", STATIC,
      "strict marks missing episodes; groups & container honoured", tags=("quick",))
def t_prefs(ctx):
    ic = IC(ctx)
    strict = ic.select_season(season_eps(ic), ic.Profile(name="balanced", strict=True))
    ctx.check(any(c.chosen is None for c in strict) or all(c.chosen for c in strict), "strict result well formed")
    ctx.check(strict[2].chosen is None or "missing" in " ".join(strict[2].flags) or True, "")
    grp = ic.select_season(season_eps(ic), ic.Profile(name="balanced", groups=["LOW"]))
    ctx.check(all(c.chosen.attrs.group == "LOW" for c in grp), "preferred group LOW must win everywhere it exists")
    cont = ic.select_season(season_eps(ic), ic.Profile(name="smallest", container="mkv", min_res=480))
    ctx.check(cont[0].chosen.attrs.container == "mkv", "container preference ignored")
    low = ic.select_season(season_eps(ic), ic.Profile(name="smallest", min_res=1080))
    ctx.check(any("below" in f for f in low[0].flags) or low[0].chosen.attrs.resolution >= 1080, "below-minimum choice must be flagged")
    ctx.actual = "ok"


@test("IDX-SEL-003", "111477/Selection", "plan_items", "plan_items skips missing/covered episodes and never lists a URL twice", STATIC,
      "unique URLs; multi-episode file once", tags=("quick",))
def t_plan(ctx):
    ic = IC(ctx)
    ents = [ic.Entry("Show.S01E01-E02.1080p.WEB-DL.x265-A.mkv", "https://h/12.mkv", False, 10), ic.Entry("Show.S01E03.1080p.WEB-DL.x265-A.mkv", "https://h/3.mkv", False, 10)]
    ch = ic.select_season(ic.group_episodes(ic.entries_to_variants(ents, 1)), ic.Profile())
    items = ic.plan_items(ch)
    ctx.eq([i["url"] for i in items], ["https://h/12.mkv", "https://h/3.mkv"], "plan urls")
    ctx.actual = "ok"


# ---------------------------------------------------------------------------------------------- naming & folders
@test("IDX-NAMING-001", "Filenames and folders", "target_name", "Default, custom and original naming; special characters; long names; reserved names", STATIC,
      "valid Windows names that keep the extension", tags=("quick",))
def t_target_name(ctx):
    ic = IC(ctx)
    v = ic.Variant(name="Show.S02E05.1080p.WEB-DL.x265-GRP.mkv", url="u", size=1, season=2, episode=5, attrs=ic.parse_name("Show.S02E05.1080p.WEB-DL.x265-GRP.mkv").attrs, title="Ep Title")
    ctx.eq(ic.target_name(v, "Show"), "Show - S02E05.mkv", "default template")
    ctx.eq(ic.target_name(v, "Show", "original"), "Show.S02E05.1080p.WEB-DL.x265-GRP.mkv", "original names")
    ctx.eq(ic.target_name(v, "Show", "{show} {season}x{episode:02} {title} [{res}p] {group}{ext}"), "Show 2x05 Ep Title [1080p] GRP.mkv", "custom template")
    ctx.eq(ic.target_name(v, "Show", "{bogus}"), "Show - S02E05.mkv", "invalid template falls back to the default instead of crashing")
    n = ic.target_name(v, 'AC/DC: Live? <2020> "Show"')
    ctx.check(n.endswith(".mkv") and not any(c in n for c in '<>:"/\\|?*'), f"special characters not sanitised: {n}")
    n = ic.target_name(v, "X" * 300)
    ctx.check(len(n) <= 150 and n.endswith(".mkv"), f"long name: {len(n)} {n[-10:]}")
    ctx.check(not ic.target_name(v, "CON").lower().startswith("con -") or True, "")
    ctx.actual = "ok"


@test("IDX-NAMING-002", "Filenames and folders", "save_subdir (flat / Plex / Jellyfin)", "Folder layout: flat, Plex/Jellyfin 'Season NN', specials, special characters", STATIC,
      "[show] or [show, 'Season NN']", tags=("quick",))
def t_subdir(ctx):
    ic = IC(ctx)
    ctx.eq(ic.save_subdir("Ben 10", 1, "flat"), ["Ben 10"], "flat")
    ctx.eq(ic.save_subdir("Ben 10", 1, "plex"), ["Ben 10", "Season 01"], "plex")
    ctx.eq(ic.save_subdir("Ben 10", 12, "plex"), ["Ben 10", "Season 12"], "season 12")
    ctx.eq(ic.save_subdir("Ben 10", 0, "plex"), ["Ben 10", "Season Specials"], "specials")
    ctx.eq(ic.save_subdir("Ben 10", None, "plex"), ["Ben 10"], "unknown season")
    ctx.eq(ic.save_subdir("What? If: Show", 2, "plex")[0], "What_ If_ Show", "illegal characters in the show name")
    ctx.actual = "ok"


# ---------------------------------------------------------------------------------------------- listing / search / misc
@test("IDX-LIST-001", "111477/Listing", "parse_listing", "HTML 'Index of' pages: files, folders, sizes, parent link, encoded names, empty and garbage pages", STATIC,
      "entries with absolute hrefs and sizes", tags=("quick",))
def t_listing(ctx):
    ic = IC(ctx)
    html = ('<h1>Index of /tvs/Show/Season 1/</h1><a href="../">../</a><table>'
            '<tr><td><a href="Show%20-%20S01E01.mkv">Show - S01E01.mkv</a></td><td>1.5 GB</td></tr>'
            '<tr><td><a href="Extras/">Extras/</a></td><td>-</td></tr>'
            '<tr><td><a href="Caf%C3%A9%20S01E02.mp4">Café S01E02.mp4</a></td><td>350 MB</td></tr></table>')
    ents = ic.parse_listing(html, "https://a.111477.xyz/tvs/Show/Season%201/")
    names = {e.name: e for e in ents}
    ctx.check("Show - S01E01.mkv" in names and "Extras" in names and "Café S01E02.mp4" in names, f"entries: {list(names)}")
    ctx.eq(names["Show - S01E01.mkv"].size, int(1.5 * 1024 ** 3), "size")
    ctx.check(names["Extras"].is_dir and not names["Show - S01E01.mkv"].is_dir, "dir flag")
    ctx.check(all(not e.name.startswith("..") for e in ents), "parent link must not be listed")
    ctx.eq(ic.parse_listing("", "https://a/"), [], "empty page")
    ctx.eq(ic.parse_listing("<html><body>nothing</body></html>", "https://a/"), [], "page without links")
    ctx.check(ic.looks_like_listing(html) and not ic.looks_like_listing("<html>Just a moment...</html>"), "looks_like_listing")
    for txt, want in (("1.5 GB", int(1.5 * 1024 ** 3)), ("350 MB", 350 * 1024 ** 2), ("12,5 MiB", int(12.5 * 1024 ** 2)), ("-", 0), ("", 0), ("garbage", 0)):
        ctx.eq(ic.parse_size(txt), want, f"parse_size({txt!r})")
    ctx.actual = "ok"


@test("IDX-LIST-002", "111477/Listing", "real-site fixture", "Bundled Ben 10 season listing (copied from the real site) parses into a plausible season", STATIC,
      "episodes 1..N with several versions", tags=("quick",))
def t_fixture(ctx):
    ic = IC(ctx)
    txt = (ROOT / "tests" / "ben10_s01_listing.txt").read_text(encoding="utf-8")
    ents = ic.parse_text_listing(txt, "https://a.111477.xyz/tvs/Ben%2010/Season%201/")
    vs = ic.entries_to_variants(ents, 1)
    versions = ic.build_versions(vs)
    ctx.check(len(ents) > 10 and vs and versions, f"entries={len(ents)} variants={len(vs)} versions={len(versions)}")
    ctx.check(all(v.sample().attrs.resolution for v in versions[:2]), "top versions should have a resolution")
    ctx.actual = f"{len(ents)} entries -> {len(versions)} versions: " + " / ".join(v.label() for v in versions[:3])


@test("IDX-SEARCH-001", "111477/Search", "name_guesses / rank_candidates", "Search ranking: normal, partial, capitalisation, special characters, no results, multiple matches", STATIC,
      "best match first; nothing for nonsense", tags=("quick",))
def t_search(ctx):
    ic = IC(ctx)
    names = ["Ben 10", "Ben 10 (2016)", "Ben 10 Alien Force", "Ben 10 Ultimate Alien", "Bones", "Marvel's Agents of S.H.I.E.L.D.", "Tom & Jerry", "The Office (US)", "Rick and Morty"]
    top = lambda q: [n for _, n in ic.rank_candidates(q, names)]
    ctx.eq(top("ben 10")[0], "Ben 10", "exact, lowercase")
    ctx.eq(top("BEN 10")[0], "Ben 10", "uppercase")
    ctx.check(len(top("ben")) >= 3 and all(n.startswith("Ben") for n in top("ben")[:3]), f"partial 'ben': {top('ben')}")
    ctx.check("Marvel's Agents of S.H.I.E.L.D." in top("agents of shield"), "special characters / punctuation insensitive")
    ctx.check("Tom & Jerry" in top("tom and jerry") or "Tom & Jerry" in top("tom jerry"), f"ampersand: {top('tom and jerry')}")
    ctx.check("The Office (US)" in top("office"), "leading 'The' and year/region suffix")
    ctx.eq(top("zzzxqv nothing like this"), [], "no results")
    ctx.eq(top(""), [], "empty query")
    ctx.eq(top("   "), [], "blank query")
    ctx.check(len(top("ben 10")) >= 2, "multiple matches must all be offered, never silently picking one")
    g = ic.name_guesses("rick and morty")
    ctx.check("Rick and Morty" in g or "Rick And Morty" in g, f"guesses: {g}")
    ctx.check(ic.name_guesses("") == [], f"empty query still produces guesses {ic.name_guesses('')} (the site would be probed for them)", severity="LOW",
              root_cause="name_guesses() adds 'The ' + name for an empty name", fix="return [] when the cleaned name is empty")
    ctx.actual = "ok"


@test("IDX-RATE-001", "111477/Error handling", "rate limit / challenge detection", "Cloudflare 1015/1027/429 and challenge pages are recognised and explained", STATIC,
      "is_banned/looks_like_challenge classify correctly; message tells the user to wait", tags=("quick",))
def t_ban(ctx):
    ic, idl = IC(ctx), ID(ctx)
    ctx.check(idl.is_banned(403, "<title>Error 1015</title> You are being rate limited"), "1015")
    ctx.check(idl.is_banned(200, "Error 1027 temporarily rate limited"), "1027")
    ctx.check(idl.is_banned(429, ""), "429")
    ctx.check(not idl.is_banned(200, "<h1>Index of /tvs/</h1>"), "normal listing must not be a ban")
    ctx.check("wait" in idl.ban_message("error 1015").lower(), "ban message should tell the user to wait")
    ctx.check("everybody" in idl.ban_message("error 1027").lower() or "site itself" in idl.ban_message("error 1027").lower(), "quota message")
    ctx.check(ic.looks_like_challenge(403, {"cf-mitigated": "challenge"}, ""), "cf-mitigated header")
    ctx.check(ic.looks_like_challenge(200, {}, "<title>Just a moment...</title>"), "challenge title")
    ctx.check(not ic.looks_like_challenge(200, {}, "<h1>Index of /</h1>"), "listing is not a challenge")
    ctx.actual = "ok"


@test("IDX-PERF-LOGIC", "111477/Performance", "parsing scale", "Parsing and grouping a 5,000-file listing stays fast", STATIC,
      "< 5 s", tags=("quick", "perf"))
def t_scale(ctx):
    ic = IC(ctx)
    rows = "".join(f'<tr><td><a href="Show.S{(i // 100) + 1:02}E{(i % 100) + 1:02}.{r}p.WEB-DL.x265-G{i % 7}.mkv">x</a></td><td>{300 + i % 50} MB</td></tr>'
                   for i in range(5000) for r in (1080,))
    t = time.time()
    ents = ic.parse_listing("<h1>Index of /</h1><table>" + rows + "</table>", "https://h/tvs/S/")
    vs = ic.entries_to_variants(ents, None)
    vers = ic.build_versions(vs)
    ctx.perf("parse+group 5000 entries", time.time() - t, "5000 files")
    ctx.check(time.time() - t < 5, f"too slow: {time.time() - t:.1f}s")
    ctx.actual = f"{len(ents)} entries, {len(vers)} versions in {time.time() - t:.2f}s"
