"""Stand-in for witanime_dl.py / index_dl.py used by the UI tests. It prints exactly the line formats the real engines
print (copied from their source), following a scenario chosen by the per-run scenario file (FAKE_SCENARIO_FILE) or the FAKE_SCENARIO environment variable."""
import json, os, sys, time
def _scenario():
    """Per-run scenario file (FAKE_SCENARIO_FILE) wins; otherwise the FAKE_SCENARIO value; never a fixed global path."""
    f = os.environ.get("FAKE_SCENARIO_FILE")
    if f and os.path.exists(f):
        return open(f).read().strip()
    return os.environ.get("FAKE_SCENARIO", "ok")
sc = _scenario()
out = sys.stdout
def p(s="", end="\n"): out.write(s + end); out.flush()
def prog(mb, pct=None):
    p(f"\r    {mb:8.1f} MB {'%5.1f%%' % pct if pct is not None else ''}", end="")
args = sys.argv[1:]
d = 0.25
if "--find" in args:
    q = args[args.index("--find") + 1]; jo = args[args.index("--json-out") + 1]
    hits = ([{"name": "Ben 10", "url": "https://a.111477.xyz/tvs/Ben%2010/", "category": "tvs", "score": 100.0, "how": "exact"}] if sc == "single" else
            [] if sc == "none" else
            [{"name": "Ben 10", "url": "https://a.111477.xyz/tvs/Ben%2010/", "category": "tvs", "score": 80.0, "how": "title"},
             {"name": "Ben 10 Alien Force", "url": "https://a.111477.xyz/tvs/Ben%2010%20Alien%20Force/", "category": "tvs", "score": 70.0, "how": "title"},
             {"name": "Ben 10 (2016)", "url": "https://a.111477.xyz/tvs/Ben%2010%20(2016)/", "category": "kdrama", "score": 60.0, "how": "title"}])
    time.sleep(d); p(f"{len(hits)} match(es)"); json.dump(hits, open(jo, "w")); sys.exit(0)
if "--tmdb-match" in args:                     # TMDB reference -> candidate folders (never auto-selected)
    ref = json.load(open(args[args.index("--tmdb-match") + 1])); jo = args[args.index("--json-out") + 1]
    deep = "--deep" in args
    hits = ([] if sc == "none" else
            [{"name": "Ben 10 - Alien Force", "url": "https://a.111477.xyz/tvs/Ben%2010%20-%20Alien%20Force/", "category": "tvs", "score": 100.0,
              "how": "full title", "year": 0, "kind": "Folder", "ext": ""},
             {"name": "Ben 10", "url": "https://a.111477.xyz/tvs/Ben%2010/", "category": "tvs", "score": 88.0, "how": "main title only",
              "year": 0, "kind": "Folder", "ext": ""}])
    time.sleep(d); p(f"{len(hits)} match(es) for {ref['title']}")
    json.dump({"hits": hits, "searched": ["tvs"] + (["movies"] if deep else []), "skipped": [] if deep else ["movies"]}, open(jo, "w")); sys.exit(0)
if "--list" in args:
    jo = args[args.index("--json-out") + 1]; show = "Ben 10"
    def v(season, ep, res, src, codec, group, size, ext="mkv"):
        return {"name": f"Ben 10 - S{season:02}E{ep:02} [{src}-{res}p][{codec}]-{group}.{ext}", "url": f"https://a.111477.xyz/tvs/Ben%2010/Season%20{season}/f{season}{ep}{res}{group}.{ext}",
                "size": size, "season": season, "episode": ep, "episode_end": None, "title": f"Episode {ep}", "kind": "episode", "flags": [],
                "attrs": {"resolution": res, "source": src, "codec": codec, "audio": "", "hdr": "", "container": ext, "group": group, "scheme": "bracket", "year": 0}}
    seasons = []
    for s in (1, 2):
        vs = [v(s, e, 1080, "WEBDL", "x265", "GRPA", 450 * 1024**2) for e in range(1, 11)] + \
             [v(s, e, 720, "WEBRip", "x264", "GRPB", 200 * 1024**2, "mp4") for e in range(1, 8) if e != 4]
        seasons.append({"number": s, "name": f"Season {s}", "url": "x", "variants": vs})
    time.sleep(d); p(f"{show}: 2 season(s)"); json.dump({"show": show, "url": "x", "origin": "x", "category": "tvs", "movie_mode": False, "seasons": seasons}, open(jo, "w")); sys.exit(0)
if "--langs" in args:
    items = json.load(open(args[args.index("--langs") + 1])); jo = args[args.index("--json-out") + 1]; res = {}
    for i, it in enumerate(items):
        time.sleep(d); res[it["key"]] = {"status": "ok", "langs": ["English, Hebrew", ""][i % 2]} if i < 2 else {"status": "failed", "langs": ""}
        json.dump(res, open(jo, "w"))
    sys.exit(0)
if "--download" in args:                       # 111477
    plan = json.load(open(args[args.index("--download") + 1])); n = 0; bad = 0
    p(f"Show: {plan['show']} | {len(plan['items'])} file(s) | saving to: {plan['out']}\n")
    for it in plan["items"]:
        tag = f"S{it['season']:02}E{it['episode']:02}"; p(f"[EP {tag}] {tag}.mkv"); p(f"  source: {it['name']} (450 MB)")
        n += 1
        if sc == "fail" and n == 2:
            p("  -> FAILED: the site refused the download (HTTP 403)"); bad += 1; continue
        for mb in (50, 150, 300, 450): prog(mb, mb / 4.5); time.sleep(0.3)
        p(); p("  -> OK (450 MB)")
    p("\n" + "=" * 50); p(f"Done: {len(plan['items']) - bad} downloaded, 0 already there, {bad} failed.")
    if bad: p("Episodes that need attention:"); p("  S01E02: the site refused the download (HTTP 403)")
    else: p("All episodes done.")
    sys.exit(1 if bad else 0)
# ---- WitAnime ----
url = args[0]; start = int(args[args.index("--start") + 1]) if "--start" in args else 1
end = int(args[args.index("--end") + 1]) if "--end" in args else start + 3
if "--episodes" in args:
    eps_list = [int(x) for x in args[args.index("--episodes") + 1].split(",") if x.isdigit()]
    if eps_list:
        start, end = eps_list[0], eps_list[-1]
p(f"Anime: demo-anime | episodes {start}-{end} | quality FHD | servers mediafire, wahmi"); p("Saving to: /x\n")
if sc == "stdin":                               # wait for a "toggle" command like the real engine
    pass
for ep in range(start, end + 1):
    p(f"[EP {ep}]"); time.sleep(d)
    if sc == "robot" and ep == start:
        p("    A robot check needs you."); p("    The browser window has been opened for you - please solve it there."); time.sleep(2.5)
    if sc == "fail" and ep == start + 1:
        p("  trying FHD / mediafire ..."); time.sleep(d); p("  trying FHD / wahmi ..."); time.sleep(d)
        p("  -> DEAD: FHD/mediafire: DEAD - file removed; FHD/wahmi: DEAD - not found\n"); continue
    p("  trying FHD / mediafire ..."); time.sleep(d)
    if ep == end and sc == "attention":
        p("    unzipping ..."); time.sleep(d); p("  -> OK: FHD/mediafire: saved; could not unzip (bad zip)\n"); continue
    for mb in (30, 90, 180): prog(mb, mb / 1.8); time.sleep(0.3)
    p(); p("    unzipping ..."); time.sleep(d); p("  -> OK: FHD/mediafire: saved\n")
p("\n" + "=" * 60); p("SUMMARY"); p("=" * 60)
bad = sc in ("fail", "attention")
p("Episodes that need attention: x" if bad else "All episodes done.")
sys.exit(0)
