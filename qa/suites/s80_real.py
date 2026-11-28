"""REAL-WORLD tests against the live websites, with automatic content discovery.
 - Never asks for URLs/show names: content is discovered through the application's own search/listing code and the sites' public pages.
 - Sequential, throttled, size-capped (--max-real-mb). Stops at the first sign of rate limiting.
 - If a site is unreachable the tests are reported BLOCKED (never PASS, never FAIL for the application).
 - Developer self-test: set QA_WIT_URL / QA_IDX_ORIGIN to point these same tests at a mock site; they then label themselves SIMULATED.
   Environment: QA_IDX_SEEDS="Show A|Show B" adds search seeds."""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin

from qa import fixtures as fx
from qa import media
from qa.core import REAL, SIMULATED, Fail, test, ROOT

WIT_BASE = os.environ.get("QA_WIT_URL", "https://witanime.site").rstrip("/")
IDX_ORIGIN = os.environ.get("QA_IDX_ORIGIN", "https://a.111477.xyz").rstrip("/")
SEEDS = [s for s in os.environ.get("QA_IDX_SEEDS", "").split("|") if s] + ["Ben 10"]     # 'Ben 10' is the show the project itself ships fixtures for
THROTTLE = 4


def mode(ctx):
    if "QA_WIT_URL" in os.environ or "QA_IDX_ORIGIN" in os.environ:
        ctx.kind = SIMULATED
        ctx.note_limitation("QA_WIT_URL/QA_IDX_ORIGIN override active: the 'real' tests were pointed at a local mock and are labelled SIMULATED")


def reach(run, key, url):
    cache = run.facts.setdefault("reach", {})
    if key not in cache:
        import requests
        try:
            r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0 QA"}, allow_redirects=True)
            cache[key] = (r.status_code, r.text[:300000], r.url)
        except Exception as e:
            cache[key] = (None, f"{type(e).__name__}: {str(e)[:150]}", url)
    return cache[key]


def need(ctx, which):
    mode(ctx)
    url = {"wit": WIT_BASE + "/", "idx": IDX_ORIGIN + "/"}[which]
    st, body, final = reach(ctx.run, which, url)
    if st is None:
        ctx.blocked(f"{url} is not reachable from this machine ({body}). External/network condition - not an application result.")
    if st in (403, 429, 503) and re.search(r"just a moment|rate limit|1015|challenge", body, re.I):
        ctx.blocked(f"{url} answered HTTP {st} with a robot-check / rate-limit page. The test program does not try to bypass it.")
    return st, body, final


def polite():
    time.sleep(THROTTLE)


def banned(text):
    return bool(re.search(r"BANNED|rate limited|error 1015|error 1027|too many requests", text, re.I))


def idx_run(ctx, args, timeout=300, **kw):
    polite()
    cwd = ctx.run.work / "real_cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    r = ctx.engine(fx.IDX, [*args], timeout=timeout, cwd=cwd, **kw)
    if banned(r.out):
        ctx.run.facts["idx_banned"] = True
        ctx.blocked("the site rate-limited this connection; remaining real 111477 tests are stopped to avoid a longer ban (external condition)")
    return r


# ------------------------------------------------------------------------------------------ connectivity
@test("REAL-NET-001", "Real/Connectivity", "website reachability", "Are the real websites reachable right now?", REAL, "both reachable", tags=("real",), timeout=60)
def t_net(ctx):
    mode(ctx)
    out = {}
    for k, u in (("witanime", WIT_BASE + "/"), ("111477", IDX_ORIGIN + "/")):
        st, body, _ = reach(ctx.run, "wit" if k == "witanime" else "idx", u)
        out[k] = st if st else f"unreachable ({body[:60]})"
    ctx.actual = str(out)
    if all(isinstance(v, str) for v in out.values()):
        ctx.blocked(f"neither website is reachable from this machine: {out}")
    ctx.check(all(isinstance(v, int) and v < 500 for v in out.values()), f"one site is down/unreachable: {out}", origin="external", severity="LOW")


# ------------------------------------------------------------------------------------------ 111477
def discover_idx(ctx):
    """Find a real show through the application's own search; cache the listing for the other tests."""
    f = ctx.run.facts
    if "idx_show" in f:
        return f["idx_show"]
    need(ctx, "idx")
    for seed in SEEDS:
        out = ctx.run.work / f"real_find_{abs(hash(seed))}.json"
        r = idx_run(ctx, ["--find", seed, "--origin", IDX_ORIGIN, "--json-out", str(out)], timeout=300)
        hits = json.loads(out.read_text()) if out.exists() else []
        if not hits:
            continue
        for h in hits[:3]:
            lo = ctx.run.work / f"real_list_{abs(hash(h['url']))}.json"
            r = idx_run(ctx, ["--list", h["url"], "--json-out", str(lo)], timeout=400)
            if lo.exists():
                d = json.loads(lo.read_text())
                if d["seasons"] and any(s["variants"] for s in d["seasons"]):
                    f["idx_show"] = dict(seed=seed, hit=h, data=d, hits=hits)
                    return f["idx_show"]
    f["idx_show"] = None
    return None


def show(ctx):
    if ctx.run.facts.get("idx_banned"):
        ctx.blocked("an earlier real 111477 test hit a rate limit; skipping to avoid a longer ban")
    need(ctx, "idx")
    s = discover_idx(ctx)
    if not s:
        ctx.blocked(f"automatic discovery found no usable show (seeds tried: {SEEDS}); the site layout or content may have changed - not an application verdict")
    return s


@test("REAL-IDX-001", "Real/111477", "search + discovery", "Discover a real show with the application's own search (normal search)", REAL,
      "at least one match; show folder lists seasons/variants", tags=("real",), timeout=900)
def t_idx_discover(ctx):
    s = show(ctx)
    d = s["data"]
    ctx.actual = f"seed {s['seed']!r} -> {s['hit']['name']} ({s['hit']['category']}), {len(d['seasons'])} season(s), {sum(len(x['variants']) for x in d['seasons'])} file(s)"
    ctx.check(s["hits"][0]["score"] > 0, "search returned a hit without a score")


@test("REAL-IDX-002", "Real/111477", "search variants", "Search variants on the real site: partial, other capitalisation, special characters, no results, direct URL, invalid URL", REAL,
      "each variant behaves sensibly", tags=("real", "slow"), timeout=1500)
def t_idx_variants(ctx):
    s = show(ctx)
    name = s["hit"]["name"]
    base = re.sub(r"\s*\(\d{4}\)", "", name)
    word = base.split()[0]
    cases = {"partial": word, "uppercase": base.upper(), "lowercase": base.lower(), "special characters": base + "!?"}
    results = {}
    for label, q in cases.items():
        out = ctx.tmp / f"v_{label.replace(' ', '_')}.json"
        r = idx_run(ctx, ["--find", q, "--origin", IDX_ORIGIN, "--json-out", str(out)])
        hits = json.loads(out.read_text()) if out.exists() else None
        results[label] = [h["name"] for h in (hits or [])][:4]
        ctx.check("Traceback" not in r.out, f"{label}: crash")
    ctx.check(results["uppercase"] and results["lowercase"], f"capitalisation must not matter: {results}")
    ctx.check(results["partial"], f"partial search found nothing for {word!r}: {results}")
    out = ctx.tmp / "none.json"
    r = idx_run(ctx, ["--find", "zzqxv no such show 4817", "--origin", IDX_ORIGIN, "--json-out", str(out)])
    ctx.eq(json.loads(out.read_text()) if out.exists() else None, [], "no-result search")
    r = idx_run(ctx, ["--list", s["hit"]["url"]])
    ctx.check(r.code == 0 and "season" in r.out, f"direct URL: {r.out[-200:]!r}")
    r = idx_run(ctx, ["--list", IDX_ORIGIN + "/tvs/Definitely%20Not%20A%20Real%20Folder%2099999/"])
    ctx.check(r.code == 1 and "ERROR" in r.out and "Traceback" not in r.out, f"invalid URL: exit {r.code} {r.out[-200:]!r}")
    ctx.actual = str(results)


@test("REAL-IDX-003", "Real/111477", "seasons", "Seasons on the real show: discovery, selecting a season, missing season", REAL,
      "seasons listed; filter works; missing season => empty, no crash", tags=("real", "slow"), timeout=900)
def t_idx_seasons(ctx):
    s = show(ctx)
    nums = [x["number"] for x in s["data"]["seasons"]]
    ctx.check(nums, "no seasons discovered")
    lo = ctx.tmp / "one.json"
    idx_run(ctx, ["--list", s["hit"]["url"], "--seasons", str(nums[-1]), "--json-out", str(lo)])
    d = json.loads(lo.read_text()) if lo.exists() else {"seasons": []}
    ctx.check([x["number"] for x in d["seasons"]] in ([nums[-1]], [nums[-1], None]) or len(nums) == 1, f"--seasons {nums[-1]} returned {[x['number'] for x in d['seasons']]}")
    lo = ctx.tmp / "none.json"
    r = idx_run(ctx, ["--list", s["hit"]["url"], "--seasons", "97", "--json-out", str(lo)])
    d = json.loads(lo.read_text()) if lo.exists() else {"seasons": None}
    ctx.check(d["seasons"] in ([], None) and "Traceback" not in r.out, f"missing season: {d['seasons']}")
    ctx.actual = f"seasons {nums}"


@test("REAL-IDX-004", "Real/111477", "version detection", "Version metadata on the real listing: quality, source, codec, format, release group, size, episode coverage, duplicates", REAL,
      "most files carry full metadata; versions group sensibly", tags=("real",), timeout=900)
def t_idx_versions(ctx):
    s = show(ctx)
    fx.add_root(ctx.run)
    import index_core as ic
    rows, tot = [], 0
    for sea in s["data"]["seasons"]:
        vs = [ic.Variant.from_dict(v) for v in sea["variants"]]
        tot += len(vs)
        for ver in ic.build_versions(vs):
            a = ver.sample().attrs
            rows.append(dict(season=sea["number"], label=ver.label(), episodes=len(ver.episodes), avg_mb=ver.avg_size() // 1048576, res=a.resolution, source=a.source, codec=a.codec,
                             container=a.container, group=a.group))
        names = [v.name for v in vs]
        ctx.check(len(names) == len(set(names)), f"season {sea['number']}: duplicate file names in the listing")
    ctx.check(rows, "no versions detected")
    complete = [r for r in rows if r["res"] and r["source"] and r["container"]]
    ctx.run.facts["idx_version_rows"] = rows
    ctx.actual = f"{len(rows)} versions from {tot} files; {len(complete)} with resolution+source+container; unknown-codec {sum(1 for r in rows if not r['codec'])}; sizes {sorted({r['avg_mb'] for r in rows})[:6]} MB"
    ctx.check(len(complete) >= 0.7 * len(rows), f"only {len(complete)}/{len(rows)} versions have full metadata - release-name parser may not understand this site's names", severity="MEDIUM",
              root_cause="release-name patterns on the live site differ from those the parser knows", fix="add the unrecognised naming scheme to index_core.parse_name")


@test("REAL-IDX-005", "Real/111477", "audio language detection", "Audio language read from the first bytes of one real file per version", REAL,
      "language reported or honestly 'unknown'", tags=("real",), timeout=900)
def t_idx_langs(ctx):
    s = show(ctx)
    fx.add_root(ctx.run)
    import index_core as ic
    sea = s["data"]["seasons"][0]
    vers = ic.build_versions([ic.Variant.from_dict(v) for v in sea["variants"]])[:2]
    items = [dict(key=str(i), url=v.sample().url, size=v.sample().size) for i, v in enumerate(vers)]
    f = ctx.tmp / "langs_in.json"
    f.write_text(json.dumps(items))
    o = ctx.tmp / "langs_out.json"
    r = idx_run(ctx, ["--langs", str(f), "--json-out", str(o)], timeout=400)
    res = json.loads(o.read_text()) if o.exists() else {}
    ctx.check(res and all(v.get("status") in ("ok", "failed") for v in res.values()), f"unexpected result {res}")
    ctx.actual = str({vers[int(k)].label(): v for k, v in res.items()})


@test("REAL-IDX-006", "Real/111477", "episode selection on real data", "Single / multiple / full season / custom range / invalid / unavailable selections on the real show", REAL,
      "selection arithmetic correct on real episode lists", tags=("real",), timeout=300)
def t_idx_eps(ctx):
    s = show(ctx)
    fx.add_root(ctx.run)
    import index_core as ic
    sea = max(s["data"]["seasons"], key=lambda x: len(x["variants"]))
    ver = ic.build_versions([ic.Variant.from_dict(v) for v in sea["variants"]])[0]
    eps = ver.ep_numbers()
    ctx.check(eps, "version has no numbered episodes")
    ctx.eq([v.episode for v in ic.pick_episodes(ver, {eps[0]})], [eps[0]], "single episode")
    ctx.eq(len(ic.pick_episodes(ver, set(eps[:3]))), min(3, len(eps)), "first three")
    ctx.eq(len(ic.pick_episodes(ver, None)), len(ver.episodes), "full season")
    ctx.eq(ic.pick_episodes(ver, {max(eps) + 500}), [], "unavailable episode")
    ctx.eq(ic.pick_episodes(ver, set()), [], "empty selection")
    keys, missing = ic.parse_selection(f"{eps[0]}, {max(eps) + 500}", [(sea["number"] or 1, e) for e in eps], False, sea["number"] or 1)
    ctx.check(missing == [str(max(eps) + 500)], f"missing episodes not reported: {missing}")
    ctx.actual = f"episodes {eps[0]}..{max(eps)} ({len(eps)})"


@test("REAL-IDX-007", "Real/111477", "real download of different versions", "Download the same smallest episode from up to 2 different real versions and verify the files", REAL,
      "files exist, are valid media, match the selected version's container/resolution", tags=("real", "slow"), timeout=1800, severity="HIGH")
def t_idx_download(ctx):
    s = show(ctx)
    cap = ctx.run.opts["max_real_mb"] * 1048576
    fx.add_root(ctx.run)
    import index_core as ic
    cands = []
    for sea in s["data"]["seasons"]:
        for ver in ic.build_versions([ic.Variant.from_dict(v) for v in sea["variants"]]):
            for key, v in ver.episodes.items():
                if v.size and v.size <= cap // 2:
                    cands.append((v.size, sea, ver, v))
    if not cands:
        ctx.blocked(f"no episode file <= {cap // 2 // 1048576} MB found (cap --max-real-mb {ctx.run.opts['max_real_mb']}); raise the cap to test real downloads")
    cands.sort(key=lambda c: c[0])
    chosen, seen = [], set()
    for size, sea, ver, v in cands:
        if ver.key not in seen and (not chosen or (v.season, v.episode) == (chosen[0][3].season, chosen[0][3].episode) or len(chosen) < 2):
            chosen.append((size, sea, ver, v))
            seen.add(ver.key)
        if len(chosen) == 2:
            break
    for n, (size, sea, ver, v) in enumerate(chosen):
        out = ctx.sub(f"dl{n}")
        item = dict(season=v.season, episode=v.episode, episode_end=v.episode_end, name=v.name, url=v.url, size=v.size, title=v.title,
                    attrs={k: getattr(v.attrs, k) for k in v.attrs.__dataclass_fields__})
        pf = ctx.tmp / f"plan{n}.json"
        pf.write_text(json.dumps({"show": s["hit"]["name"], "out": str(out), "items": [item], "template": "{show} - S{season:02}E{episode:02}{ext}", "layout": "flat"}))
        r = idx_run(ctx, ["--download", str(pf), "--wait", "120"], timeout=1500, watch_dir=out, cap_bytes=cap)
        if r.capped:
            ctx.blocked(f"download stopped by the safety cap ({ctx.run.opts['max_real_mb']} MB)")
        files = fx.files_in(out)
        ok = r.code == 0 and len(files) == 1
        val = media.validate(files[0], expect_size=v.size * 0.9 if v.size else None, expect_video=True, expect_audio=True) if files else {"verdict": "invalid", "problems": ["no file"], "meta": {}, "sha256": ""}
        h = (val["meta"] or {}).get("height")
        res_ok = (not h or not v.attrs.resolution) or (0.5 * v.attrs.resolution <= h <= 1.1 * v.attrs.resolution)
        ctx.download(website=IDX_ORIGIN, content=s["hit"]["name"], season=v.season, episodes=f"E{v.episode}", quality=f"{v.attrs.resolution}p", release_version=ver.label(),
                     server="direct HTTP / browser fallback", url=v.url, download_seconds=round(r.seconds, 1), size_bytes=files[0].stat().st_size if files else 0,
                     speed_mb_s=round((files[0].stat().st_size / 1048576) / max(r.seconds, .1), 2) if files else 0, sha256=val["sha256"], validation=val["verdict"],
                     validation_problems="; ".join(val["problems"]), media_metadata=val["meta"], destination=str(files[0]) if files else "", retry_count=len(re.findall(r"retrying", r.out)),
                     result="ok" if ok and val["verdict"] != "invalid" and res_ok else "failed")
        ctx.server_event("111477", "ok" if ok else "error", ver.label(), r.seconds)
        ctx.check(ok, f"version {ver.label()}: exit {r.code}; {r.out.strip()[-250:]!r}", origin="application")
        ctx.check(val["verdict"] in ("valid", "unverified"), f"{files[0].name}: {val['problems']}", severity="HIGH")
        ctx.check(res_ok, f"video height {h} does not match the selected {v.attrs.resolution}p version", severity="HIGH")
        ctx.check(files[0].suffix.lstrip(".") == (v.attrs.container or files[0].suffix.lstrip(".")), f"container {files[0].suffix} != selected {v.attrs.container}")
        ctx.check(not list(out.rglob("*.part")), "leftover .part file")
    ctx.actual = f"{len(chosen)} real version(s) downloaded and verified"


# ------------------------------------------------------------------------------------------ WitAnime
def discover_wit(ctx):
    f = ctx.run.facts
    if "wit_ep" in f:
        return f["wit_ep"]
    st, body, final = need(ctx, "wit")
    pat = re.compile(r'https?://[^"\'\s<>]+/watch/([^/"\'\s<>?#]+)/(\d+)')
    m = pat.search(body)
    if not m:
        anime_links = re.findall(r'href=["\'](https?://[^"\']+/(?:anime|series|show)s?/[^"\']+)["\']', body)[:5]
        for link in anime_links:
            polite()
            st2, b2, _ = reach(ctx.run, "wit_sub_" + link, link)
            if st2 and (m := pat.search(b2)):
                break
    if not m:
        f["wit_ep"] = None
        return None
    base = re.match(r"(https?://[^/]+)", m.group(0)).group(1)
    f["wit_ep"] = dict(url=f"{base}/watch/{m.group(1)}/{m.group(2)}", slug=m.group(1), ep=int(m.group(2)))
    return f["wit_ep"]


def wit_ep(ctx):
    need(ctx, "wit")
    d = discover_wit(ctx)
    if not d:
        ctx.blocked("automatic discovery found no /watch/<slug>/<n> link on the site's public pages (layout may have changed) - not an application verdict")
    return d


@test("REAL-WIT-001", "Real/WitAnime", "content discovery", "Discover a public episode page on the real WitAnime site", REAL, "an episode URL is found", tags=("real",), timeout=200)
def t_wit_disc(ctx):
    d = wit_ep(ctx)
    ctx.actual = f"{d['url']}"
    ctx.check(re.match(r"https?://[^/]+/watch/[^/]+/\d+$", d["url"]), "discovered URL has the wrong shape")


def make_real_server(server):
    @test(f"REAL-WIT-SRV-{server}", "Real/WitAnime", f"server {server} (real)", f"{server}: collect the link for a real episode (links-only: no media downloaded)", REAL,
          "link extracted, or the outcome is classified (dead / not offered / timeout)", tags=("real", "slow", "browser"), timeout=400)
    def _t(ctx):
        d = wit_ep(ctx)
        polite()
        cwd = ctx.run.work / "real_cwd"
        cwd.mkdir(parents=True, exist_ok=True)
        out = ctx.sub("out")
        extra = ["--start", str(d["ep"]), "--end", str(d["ep"]), "--quality", "SD", "--allow-lower", "--links-only", "--wait", "90"]
        r = ctx.engine(fx.WIT, [d["url"], "--servers", server, "--out", str(out), *extra], cwd=cwd, timeout=380, env=fx.engine_env())
        res = fx.parse_results(r.out).get(d["ep"], ("?", ""))
        st, detail = res
        outcome = {"OK": "ok", "DEAD": "dead", "NOT AVAILABLE": "not_offered", "NOT FOUND": "not_found"}.get(st, "timeout" if "TIMEOUT" in detail else "error")
        ctx.server_event(server, outcome, detail[:200], r.seconds)
        ctx.actual = f"{st}: {detail[:160]}"
        if re.search(r"robot check", r.out, re.I) and st != "OK":
            ctx.blocked("the site/host asked for a robot check that needs a human - not bypassed")
        if st in ("NOT AVAILABLE",):
            ctx.blocked(f"{server} is not offered for this episode (site content, not an application defect)")
        if st == "DEAD":
            ctx.blocked(f"{server} reports the file as removed (external condition)")
        if st == "NOT FOUND":
            ctx.blocked("episode page not found / no download section (site content or layout changed)")
        ctx.check(st == "OK", f"{server}: {st} - {detail[:200]}", origin="external", severity="MEDIUM",
                  root_cause="host unreliable/changed (or selector drift in the engine - compare with SIMULATED results)", fix="inspect with --detailed-log")
        ctx.check("Traceback" not in r.out, "engine crashed")
    return _t


for _s in ("mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"):
    make_real_server(_s)


@test("REAL-WIT-010", "Real/WitAnime", "real episode download", "Download one real episode (lowest quality, size-capped) and verify the file thoroughly", REAL,
      "valid video+audio file named E<nn> - ..., in the temp folder only", tags=("real", "slow", "browser"), timeout=1800, severity="HIGH")
def t_wit_dl(ctx):
    d = wit_ep(ctx)
    cap = ctx.run.opts["max_real_mb"] * 1048576
    cwd = ctx.run.work / "real_cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    out = ctx.sub("out")
    polite()
    r = ctx.engine(fx.WIT, [d["url"], "--start", str(d["ep"]), "--end", str(d["ep"]), "--quality", "SD", "--allow-lower", "--servers", "mediafire,workupload,gofile,wahmi",
                            "--out", str(out), "--wait", "120"], cwd=cwd, timeout=1700, env=fx.engine_env(), watch_dir=out, cap_bytes=cap)
    if r.capped:
        ctx.blocked(f"download stopped by the safety cap ({ctx.run.opts['max_real_mb']} MB); raise --max-real-mb")
    if re.search(r"robot check", r.out, re.I) and not fx.files_in(out):
        ctx.blocked("a robot check needs a human; the test program never bypasses it")
    res = fx.parse_results(r.out).get(d["ep"], ("?", ""))
    files = [p for p in fx.files_in(out) if p.suffix.lower() in (".mp4", ".mkv", ".avi", ".webm", ".zip")]
    for p in files:
        v = media.validate(p, expect_video=True, expect_audio=True)
        m = re.search(r"(FHD|HD|SD)/(\w+)", res[1])
        ctx.download(website=WIT_BASE, content=d["slug"], season="", episodes=str(d["ep"]), quality=m.group(1) if m else "SD", release_version="n/a", server=m.group(2) if m else "",
                     url=d["url"], download_seconds=round(r.seconds, 1), size_bytes=p.stat().st_size, speed_mb_s=round(p.stat().st_size / 1048576 / max(r.seconds, .1), 2), sha256=v["sha256"],
                     validation=v["verdict"], validation_problems="; ".join(v["problems"]), media_metadata=v["meta"], destination=str(p), retry_count=len(re.findall(r"retrying", r.out)),
                     result="downloaded")
        ctx.check(v["verdict"] in ("valid", "unverified"), f"{p.name}: {v['problems']}", severity="HIGH")
        ctx.check(p.name.startswith(f"E{d['ep']:02d} - "), f"unexpected file name {p.name}")
    if not files:
        ctx.check(False, f"no file downloaded: {res}", origin="external", severity="MEDIUM")
    ctx.actual = f"{res[0]}: {res[1][:140]}; {len(files)} file(s)"


@test("REAL-WIT-011", "Real/WitAnime", "URL variants / redirect / nonexistent episode", "Real site: trailing slash, http:// scheme (redirect), query string and a nonexistent episode number", REAL,
      "accepted URL variants work; nonexistent episode => NOT FOUND", tags=("real", "slow", "browser"), timeout=900)
def t_wit_urls(ctx):
    d = wit_ep(ctx)
    cwd = ctx.run.work / "real_cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    results = {}
    variants = {"trailing slash": d["url"] + "/", "query string": d["url"] + "?utm=qa", "http scheme": d["url"].replace("https://", "http://")}
    for label, url in variants.items():
        polite()
        r = ctx.engine(fx.WIT, [url, "--start", str(d["ep"]), "--end", str(d["ep"]), "--links-only", "--servers", "mediafire,workupload,gofile", "--quality", "SD", "--allow-lower",
                                "--out", str(ctx.sub("v_" + label.replace(" ", "_"))), "--wait", "60"], cwd=cwd, timeout=300, env=fx.engine_env())
        results[label] = fx.parse_results(r.out).get(d["ep"], (f"exit {r.code}", r.out.strip()[-80:]))[0]
        ctx.check("Traceback" not in r.out, f"{label}: crash")
    polite()
    r = ctx.engine(fx.WIT, [d["url"], "--start", "99999", "--end", "99999", "--links-only", "--out", str(ctx.sub("nx")), "--wait", "30"], cwd=cwd, timeout=300, env=fx.engine_env())
    nx = fx.parse_results(r.out).get(99999, ("?",))[0]
    ctx.actual = f"{results}; episode 99999 -> {nx}"
    ctx.check(nx in ("NOT FOUND", "NOT AVAILABLE"), f"nonexistent episode reported as {nx!r}")
