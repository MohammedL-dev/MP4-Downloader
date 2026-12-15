"""Benchmark the title -> WitAnime page resolver, strategy by strategy, against the LIVE site.

    python -m qa.bench_wit_resolver                    # every case, every strategy, polite 1.5 s pause between runs
    python -m qa.bench_wit_resolver --only search slug # just those strategies (plus the full chain unless --no-chain)
    python -m qa.bench_wit_resolver --limit 8 --json out.json

It needs the internet and WitAnime to be reachable, makes real requests (about 30-60 per case when a strategy finds
nothing), and writes only to a throw-away database, never to the app's own data. The metadata of each case is typed in
below, so the numbers measure the WitAnime side only (search variants, slug probes, /browse filters) and not Tenrai.

A case counts as `matched` when the page found has a slug that satisfies EVERY group in `expect` (a group is satisfied
by any one of its fragments). These expectations are heuristics written without access to the live site: a `resolved`
result that is not `matched` deserves a manual look, it may simply be a spelling the heuristic did not foresee.
`/browse` uses parameter names that are an assumption (see wit_search.BROWSE_PARAM_MAP); a 0% browse column most likely
means those names need correcting, not that the idea is wrong.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db  # noqa: E402
import wit_resolver  # noqa: E402

S2 = ["season-2", "2nd-season", "second-season"]


def case(name, english, romaji, year, kind="TV", expect=(), exact=None, synonyms=(), episodes=0, season=""):
    return {"name": name, "expect": [list(g) for g in expect], "exact": exact,
            "meta": {"provider": "bench", "provider_id": name, "title": english or romaji, "english": english, "romaji": romaji,
                     "synonyms": list(synonyms), "year": year, "type": kind, "episodes": episodes, "season": season}}


CASES = [
    case("solo-leveling", "Solo Leveling", "Ore dake Level Up na Ken", 2024, expect=[["level-up", "solo-leveling"]], episodes=12),
    case("solo-leveling-s2", "Solo Leveling Season 2 -Arise from the Shadow-", "Ore dake Level Up na Ken Season 2: Arise from the Shadow", 2025,
         expect=[["level-up", "solo-leveling"], S2], exact="ore-dake-level-up-na-ken-season-2-arise-from-the-shadow", episodes=13),
    case("frieren", "Frieren: Beyond Journey's End", "Sousou no Frieren", 2023, expect=[["frieren"]], episodes=28),
    case("aot-final-p2", "Attack on Titan: The Final Season Part 2", "Shingeki no Kyojin: The Final Season - Kanketsu-hen", 2022,
         expect=[["kyojin", "attack-on-titan"], ["final"]]),
    case("kny-entertainment", "Demon Slayer: Entertainment District Arc", "Kimetsu no Yaiba: Yuukaku-hen", 2021,
         expect=[["kimetsu", "demon-slayer"], ["yuukaku", "entertainment"]]),
    case("jjk-s2", "Jujutsu Kaisen Season 2", "Jujutsu Kaisen 2nd Season", 2023, expect=[["jujutsu"], S2]),
    case("fate-ubw", "Fate/stay night: Unlimited Blade Works", "Fate/stay night: Unlimited Blade Works", 2014, expect=[["fate"], ["unlimited"]]),
    case("fgo-solomon", "Fate/Grand Order: Final Singularity - Grand Temple of Time: Solomon", "Fate/Grand Order: Shuukyoku Tokuiten - Kani Jikan Shinden Solomon", 2021,
         kind="Movie", exact="fategrand-order-shuukyoku-tokuiten-kani-jikan-shinden-solomon", expect=[["solomon"]]),
    case("dr-stone-new-world", "Dr. Stone: New World", "Dr. Stone: New World", 2023, expect=[["stone"], ["new-world"]]),
    case("steins-gate-0", "Steins;Gate 0", "Steins;Gate 0", 2018, expect=[["steins"], ["gate"], ["0"]]),
    case("rezero-s2-p2", "Re:ZERO -Starting Life in Another World- Season 2 Part 2", "Re:Zero kara Hajimeru Isekai Seikatsu 2nd Season Part 2", 2021,
         expect=[["zero"], ["part-2", "2nd-part"]]),
    case("mha-s6", "My Hero Academia Season 6", "Boku no Hero Academia 6th Season", 2022, expect=[["hero"], ["season-6", "6th-season", "sixth-season"]]),
    case("slime-s3", "That Time I Got Reincarnated as a Slime Season 3", "Tensei shitara Slime Datta Ken 3rd Season", 2024,
         expect=[["slime"], ["season-3", "3rd-season", "third-season"]]),
    case("konosuba-3", "KONOSUBA -God's Blessing on this Wonderful World! 3", "Kono Subarashii Sekai ni Shukufuku wo! 3", 2024, expect=[["konosuba", "kono-subarashii"]]),
    case("spy-family-s2", "SPY x FAMILY Season 2", "Spy x Family Season 2", 2023, expect=[["spy"], ["family"], S2], synonyms=["SPY×FAMILY"]),
    case("mushoku-p2", "Mushoku Tensei: Jobless Reincarnation Season 2 Part 2", "Mushoku Tensei II: Isekai Ittara Honki Dasu Part 2", 2023, expect=[["mushoku"], ["part-2", "2nd-part"]]),
    case("oshi-no-ko-s2", "Oshi no Ko Season 2", "[Oshi no Ko] 2nd Season", 2024, expect=[["oshi"], S2]),
    case("hxh-2011", "Hunter x Hunter (2011)", "Hunter x Hunter (2011)", 2011, expect=[["hunter"]], episodes=148),
    case("fmab", "Fullmetal Alchemist: Brotherhood", "Hagane no Renkinjutsushi: Fullmetal Alchemist", 2009, expect=[["fullmetal"], ["brotherhood"]]),
    case("mob-psycho-3", "Mob Psycho 100 III", "Mob Psycho 100 III", 2022, expect=[["mob"], ["100"]]),
    case("one-piece-red", "One Piece Film: Red", "One Piece Film: Red", 2022, kind="Movie", expect=[["one-piece"], ["red"]]),
    case("kimi-no-na-wa", "Your Name.", "Kimi no Na wa.", 2016, kind="Movie", expect=[["kimi", "your-name"]]),
    case("bocchi", "Bocchi the Rock!", "Bocchi the Rock!", 2022, expect=[["bocchi"]]),
    case("houseki-no-kuni", "Land of the Lustrous", "Houseki no Kuni", 2017, expect=[["houseki", "lustrous"]]),
    case("sao-alicization-wou-p2", "Sword Art Online: Alicization - War of Underworld 2nd Season", "Sword Art Online: Alicization - War of Underworld 2nd Season", 2020,
         expect=[["sword-art-online"], ["war-of-underworld"]]),
]


def matched(case_, slug):
    if case_["exact"]:
        return slug == case_["exact"]
    return all(any(fragment in slug for fragment in group) for group in case_["expect"])


def run_one(case_, strategies, db_path, budget):
    started = time.time()
    try:
        result = wit_resolver.resolve(dict(case_["meta"]), strategies=strategies, use_cache=False, db_path=db_path, budget=budget)
    except Exception as exc:                                   # a benchmark must keep going
        return {"status": "crash", "error": repr(exc), "ms": int((time.time() - started) * 1000), "requests": 0}
    slug = result.get("slug") or ""
    return {"status": result.get("status"), "slug": slug, "strategy": result.get("strategy"), "matched": bool(slug) and matched(case_, slug),
            "ms": int((time.time() - started) * 1000), "requests": len(result.get("attempts") or []),
            "candidates": [c.get("slug") for c in (result.get("candidates") or [])[:3]], "error": result.get("error", "")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", choices=wit_resolver.STRATEGIES, help="strategies to measure on their own")
    ap.add_argument("--no-chain", action="store_true", help="skip the full search -> slug -> browse chain")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases")
    ap.add_argument("--delay", type=float, default=1.5, help="seconds to wait between runs (be polite to the site)")
    ap.add_argument("--budget", type=float, default=wit_resolver.DEFAULT_BUDGET)
    ap.add_argument("--json", help="also write the raw results to this file")
    args = ap.parse_args(argv)

    cases = CASES[:args.limit] if args.limit else CASES
    columns = [(s,) for s in (args.only or wit_resolver.STRATEGIES)]
    if not args.no_chain:
        columns.append(tuple(wit_resolver.STRATEGIES))
    db_path = Path(tempfile.mkdtemp(prefix="witdl_bench_")) / "bench.db"
    db.init_db(db_path)

    raw = {}
    for strategies in columns:
        label = "+".join(strategies)
        print(f"\n=== {label} ({len(cases)} titles) ===", flush=True)
        rows = []
        for c in cases:
            r = run_one(c, strategies, db_path, args.budget)
            rows.append((c, r))
            flag = "MATCH " if r.get("matched") else ("found " if r.get("slug") else ("ERROR " if r["status"] in ("error", "crash") else "miss  "))
            print(f"  {flag} {c['name']:<26} {r.get('slug') or r.get('error') or '-':<60} {r['requests']:>3} req {r['ms']:>6} ms", flush=True)
            time.sleep(max(0.0, args.delay))
        raw[label] = [{"case": c["name"], **r} for c, r in rows]

    print("\nSummary (success = a page was resolved; matched = it also satisfies the heuristic expectation)")
    print(f"{'strategy':<22}{'resolved':>10}{'matched':>10}{'ambiguous':>11}{'errors':>8}{'median ms':>11}{'median req':>12}")
    for label, rows in raw.items():
        n = len(rows) or 1
        resolved = sum(1 for r in rows if r["status"] == "resolved")
        match = sum(1 for r in rows if r.get("matched"))
        ambiguous = sum(1 for r in rows if r["status"] == "ambiguous")
        errors = sum(1 for r in rows if r["status"] in ("error", "crash"))
        print(f"{label:<22}{resolved:>6}/{n:<3}{match:>6}/{n:<3}{ambiguous:>11}{errors:>8}"
              f"{int(statistics.median(r['ms'] for r in rows)) if rows else 0:>11}{int(statistics.median(r['requests'] for r in rows)) if rows else 0:>12}")
    if args.json:
        Path(args.json).write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nRaw results written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
