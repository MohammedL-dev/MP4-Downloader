"""Performance and stress tests. High-volume workloads ONLY run against local mock servers - real websites are never stressed."""
import statistics
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path

from qa import fixtures as fx
from qa import media, mocks
from qa.core import SIMULATED, STATIC, Fail, run_cmd, test, ROOT


@test("PERF-001", "Performance/Startup", "application startup", "Cold start time of the backend and both engines (python -c import / --help), 3 runs each", SIMULATED,
      "each under 10 s", tags=("perf", "quick"))
def t_startup(ctx):
    for name, args in (("import app_backend", ["-c", f"import sys;sys.path.insert(0,{str(ROOT)!r});import app_backend"]),
                       ("witanime_dl --help", [str(ROOT / "witanime_dl.py"), "--help"]), ("index_dl --help", [str(ROOT / "index_dl.py"), "--help"])):
        ts = []
        for _ in range(3):
            r = run_cmd([sys.executable, *args], ctx.sub("c"), 60, ctx.run.env)
            ctx.check(r.code == 0, f"{name} failed: {r.out[-200:]}")
            ts.append(r.seconds)
        ctx.perf(f"startup: {name}", statistics.median(ts), "3 runs (median)", note=f"min {min(ts):.2f}s max {max(ts):.2f}s")
        ctx.check(statistics.median(ts) < 10, f"{name} is slow to start: {statistics.median(ts):.1f}s")
    ctx.actual = "startup measured"


@test("PERF-002", "Performance/Memory", "memory growth", "Repeated listing parsing / grouping / selection does not leak memory", STATIC,
      "net growth < 15 MB over 150 iterations", tags=("perf",))
def t_leak(ctx):
    fx.add_root(ctx.run)
    import index_core as ic
    rows = "".join(f'<tr><td><a href="Show.S01E{i:02}.1080p.WEB-DL.x265-G{i % 3}.mkv">x</a></td><td>{300 + i} MB</td></tr>' for i in range(1, 60))
    html = "<h1>Index of /</h1><table>" + rows + "</table>"

    def once():
        ents = ic.parse_listing(html, "https://h/tvs/S/Season 1/")
        vs = ic.entries_to_variants(ents, 1)
        ic.build_versions(vs)
        ic.select_season(ic.group_episodes(vs), ic.Profile())
    for _ in range(20):
        once()
    tracemalloc.start()
    a = tracemalloc.take_snapshot()
    t = time.time()
    for _ in range(150):
        once()
    b = tracemalloc.take_snapshot()
    growth = sum(s.size_diff for s in b.compare_to(a, "filename")) / 1048576
    tracemalloc.stop()
    ctx.perf("memory growth, 150 listing iterations", time.time() - t, "150 x 59 files", rss_mb=None, note=f"net growth {growth:.2f} MB")
    ctx.check(growth < 15, f"memory grew by {growth:.1f} MB over 150 iterations (possible leak)", severity="MEDIUM")
    ctx.actual = f"net growth {growth:.2f} MB"


def idx_world(ctx, n, mb=1):
    w = fx.new_world(ctx.run)
    items = []
    for e in range(1, n + 1):
        name = f"Perf Show - S01E{e:02} [WEBDL-1080p][EAC3 2.0][x265]-GRP.mkv"
        w.add_file(f"/tvs/Perf Show/Season 1/{name}", seed=f"perf{e}", size=mb * 1024 ** 2)
        items.append(dict(season=1, episode=e, episode_end=None, name=name, url=f"{w.base}/tvs/Perf%20Show/Season%201/{name.replace(' ', '%20').replace('[', '%5B').replace(']', '%5D')}",
                          size=mb * 1024 ** 2, title="", attrs={"resolution": 1080, "source": "WEB-DL", "codec": "x265", "container": "mkv", "group": "GRP", "audio": "", "hdr": "", "scheme": "bracket", "year": 0}))
    return w, items


def make_idx_load(n):
    @test(f"PERF-IDX-{n:02d}", "Performance/Downloads", f"111477 download x{n}", f"111477 engine downloads {n} x 1 MB episode(s) from a local server: time, CPU, memory, throughput", SIMULATED,
          "all files complete and byte-exact; sensible resource use", tags=("perf", "slow"), timeout=300)
    def _t(ctx):
        import json
        w, items = idx_world(ctx, n)
        out = ctx.sub("o")
        pf = ctx.tmp / "plan.json"
        pf.write_text(json.dumps({"show": "Perf Show", "out": str(out), "items": items, "template": "{show} - S{season:02}E{episode:02}{ext}", "layout": "flat"}))
        r = ctx.engine(fx.IDX, ["--download", str(pf)], timeout=280)
        files = fx.files_in(out)
        ctx.check(r.code == 0 and len(files) == n, f"exit {r.code}, {len(files)}/{n} files\n{r.out[-300:]}")
        ctx.check(all(p.stat().st_size == 1024 ** 2 for p in files), "file sizes wrong")
        ctx.perf(f"111477 download x{n}", r.seconds, f"{n} episodes (1 MB each)", rss_mb=r.peak_rss_mb, cpu=r.avg_cpu, note=f"{n / r.seconds:.1f} files/s, {n / r.seconds:.1f} MB/s, procs {r.peak_procs}")
        ctx.run.facts.setdefault("idx_rss", {})[n] = r.peak_rss_mb
        ctx.check(r.peak_rss_mb < 300 or r.peak_rss_mb == 0, f"engine used {r.peak_rss_mb:.0f} MB for {n} small files")
        ctx.actual = f"{n} files in {r.seconds:.1f}s, peak {r.peak_rss_mb:.0f} MB, cpu {r.avg_cpu:.0f}%"
    return _t


for _n in (1, 3, 10, 25, 50):
    make_idx_load(_n)


@test("PERF-IDX-MEM", "Performance/Memory", "scaling of memory with workload", "Peak memory of the 111477 engine does not grow with the number of episodes (1 vs 50)", SIMULATED,
      "peak(50) < 2.5 x peak(1)", tags=("perf", "slow"))
def t_mem_scale(ctx):
    d = ctx.run.facts.get("idx_rss", {})
    if 1 not in d or 50 not in d or not d[1]:
        ctx.blocked("needs PERF-IDX-01 and PERF-IDX-50 (and psutil) in the same run")
    ratio = d[50] / d[1]
    ctx.perf("memory ratio 50 vs 1 episodes", None, "50/1", rss_mb=d[50], note=f"ratio {ratio:.2f}")
    ctx.check(ratio < 2.5, f"memory grew {ratio:.1f}x from 1 to 50 episodes (possible leak)", severity="MEDIUM")
    ctx.actual = f"ratio {ratio:.2f}"


def make_wit_load(n, links_only):
    @test(f"PERF-WIT-{n:02d}{'L' if links_only else ''}", "Performance/Downloads", f"WitAnime x{n}{' links-only' if links_only else ''}",
          f"WitAnime engine, {n} episode(s) {'(link collection)' if links_only else '(full download+unzip)'} against the local mock: time, CPU, memory, browser processes", SIMULATED,
          "all episodes OK; bounded browser processes", tags=("perf", "slow", "browser"), timeout=900)
    def _t(ctx):
        w = fx.new_world(ctx.run)
        fx.register_show(ctx.run, w, "pf", n, layout={"FHD": ["mediafire"]})
        out = ctx.sub("o")
        extra = ["--start", "1", "--end", str(n), "--wait", "25"] + (["--links-only"] if links_only else [])
        r = ctx.engine(fx.WIT, fx.wit_args(w, "pf", 1, "mediafire", out, extra), timeout=850, env=fx.engine_env())
        res = fx.parse_results(r.out)
        ok = sum(1 for v in res.values() if v[0] == "OK")
        ctx.check(ok == n, f"{ok}/{n} episodes OK: {sorted(set(v[0] for v in res.values()))}\n{r.out[-300:]}")
        if not links_only:
            ctx.check(len([p for p in fx.files_in(out) if p.suffix == ".mp4"]) == n, "media file count")
        ctx.perf(f"WitAnime x{n}{' links-only' if links_only else ''}", r.seconds, f"{n} episodes", rss_mb=r.peak_rss_mb, cpu=r.avg_cpu,
                 note=f"{r.seconds / n:.1f} s/episode, peak processes {r.peak_procs}")
        ctx.check(r.peak_procs <= 25, f"{r.peak_procs} processes alive at once (excessive browser processes?)", severity="MEDIUM",
                  root_cause="tabs/processes not closed between episodes", fix="close extra tabs after each episode")
        ctx.check(r.peak_rss_mb < 2500 or r.peak_rss_mb == 0, f"peak memory {r.peak_rss_mb:.0f} MB", severity="MEDIUM")
        ctx.actual = f"{n} episodes in {r.seconds:.0f}s ({r.seconds / n:.1f}s each), peak {r.peak_rss_mb:.0f} MB, {r.peak_procs} procs"
    return _t


for _n, _lo in ((1, False), (3, False), (10, False), (25, True), (50, True)):
    make_wit_load(_n, _lo)


@test("PERF-SEARCH-001", "Performance/Search", "search / listing / version detection timings", "Time of --find, --list and version building on the mock index", SIMULATED,
      "recorded", tags=("perf", "slow"), timeout=240)
def t_search_time(ctx):
    from qa.suites.s40_idx_sim import world, find, listing, show_url
    w = world(ctx)
    cwd = ctx.sub("cwd")
    t = time.time()
    find(ctx, w, "Demo Show", cwd)
    ctx.perf("website search (exact name)", time.time() - t, "1 query")
    t = time.time()
    r, d = listing(ctx, w, show_url(w), cwd=cwd)
    ctx.perf("episode/season detection (2 seasons)", time.time() - t, "2 seasons, 8 files")
    fx.add_root(ctx.run)
    import index_core as ic
    t = time.time()
    ic.build_versions([ic.Variant.from_dict(v) for s in d["seasons"] for v in s["variants"]])
    ctx.perf("version detection", time.time() - t, "8 files")
    ctx.actual = "timings recorded (mock server: includes the engine's deliberate 1.2 s politeness delay per request)"
