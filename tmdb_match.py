#!/usr/bin/env python3
"""
tmdb_match.py - match a TMDB title to 111477 folder names.  Pure logic: no network, no browser, no GUI.

A "reference" (see tmdb_client.reference) is a dict:
    {"title", "original_title", "year", "media_type": "movie"|"tv", "titles": [alternative titles],
     "origin_country": [...], "original_language": "ko"}

Strategy (each stage only runs when the earlier ones found nothing good enough):
    1. full title                      "Parasite"  (a title's part before ":" counts only as a weaker match)
    2. original / alternative titles   "기생충", "Gisaengchung" ...
    3. normalized title                punctuation, accents, "The", "&"/"and", dots/underscores removed
    4. distinctive keywords            rare words only (never one generic word on its own)

Folder names on the site come in several styles and are all understood:
    "Ben 10 - Secret of the Omnitrix (2007)"        "Ben.10.Secret.of.the.Omnitrix.2007.720p.WEB-DL-SA89"
    "1.Night.2.Days.2020.BATCH.S04E01-S04E55.1080p"  "Show Name S01 1080p NF WEB-DL"
Ranking = title similarity, release year, and a small bonus for the directory TMDB's media type points to.
"""
import difflib
import re
import unicodedata
from urllib.parse import unquote

import index_core as ic

SHOW_MIN = 60.0                 # below this a folder is not shown at all
STRONG = 88.0                   # "this is very likely it" (used to stop searching more directories)
GENERIC = {                     # words too common to identify anything on their own
    "the", "a", "an", "of", "and", "in", "on", "to", "for", "with", "at", "by", "from", "or", "is", "it",
    "movie", "film", "show", "series", "season", "story", "life", "love", "man", "woman", "boy", "girl",
    "night", "day", "days", "time", "world", "war", "king", "queen", "house", "home", "last", "first",
    "new", "old", "big", "little", "great", "good", "bad", "dark", "red", "black", "white", "blue",
    "part", "episode", "chapter", "return", "returns", "rise", "legend", "secret", "secrets", "dead",
    "city", "girls", "boys", "family", "club", "game", "games", "high", "school", "stranger", "one", "two",
}
_STOP_TOKEN = re.compile(
    r"^(?:s\d{1,2}(?:e\d{1,3})?(?:-?e?\d{1,3})?|e\d{2,3}|\d{3,4}[pi]|[248]k|uhd|batch|complete|complete(?:d)?|"
    r"web-?dl|web-?rip|webrip|webdl|bluray|blu-?ray|brrip|bdrip|hdrip|hdtv|dvdrip|remux|amzn|nf|dsnp|hmax|atvp|"
    r"x26[45]|h26[45]|hevc|avc|aac\d*|ac3|eac3|ddp\d*|dts|truehd|10bit|hdr\d*|dv|repack|proper|extended|"
    r"unrated|internal|multi|dual|season|seasons|series|vostfr|hindi|eng|subbed|dubbed)$", re.I)
_YEAR = re.compile(r"^(19\d{2}|20\d{2})$")
_PAREN_YEAR = re.compile(r"[\(\[]\s*((?:19|20)\d{2})\s*[\)\]]")
_RELEASE_TAIL = re.compile(r"\[[^\]]*\]|\{[^}]*\}")


# ============================================================================= name parsing
def clean_release_name(name):
    """Folder name -> (title, year or 0, full) where `full` keeps a trailing year-looking token in the title
    (so "Wonder Woman 1984" is still found when its folder has no separate release year)."""
    s = unicodedata.normalize("NFC", unquote(name or "")).strip()
    s = _RELEASE_TAIL.sub(" ", s) if "(" not in s or not _PAREN_YEAR.search(s) else s
    year = 0
    m = _PAREN_YEAR.search(s)
    if m:
        year = int(m.group(1))
        head = s[:m.start()]
        tail = s[m.end():]
        return _tidy(head), year, _tidy(head + " " + (tail if not _has_release_marks(tail) else ""))
    if " " not in s and s.count(".") >= 2 or s.count("_") >= 2 and " " not in s:
        s = re.sub(r"[._]+", " ", s)
    toks = s.split()
    stop = next((i for i, t in enumerate(toks) if i > 0 and _STOP_TOKEN.match(t.strip("-"))), len(toks))
    years = [i for i, t in enumerate(toks[:stop]) if i > 0 and _YEAR.match(t)]
    if years:
        yi = years[-1]
        year = int(toks[yi])
        title = " ".join(toks[:yi])
        full = " ".join(toks[:yi + 1]) if yi == stop - 1 or len(years) == 1 else title
        return _tidy(title), year, _tidy(full)
    title = " ".join(toks[:stop])
    return _tidy(title), 0, _tidy(title)


def _has_release_marks(text):
    return any(_STOP_TOKEN.match(t.strip("-[]()")) for t in re.split(r"[\s.]+", text) if t)


def _tidy(s):
    s = re.sub(r"\s+", " ", s or "").strip(" -_.")
    return s


def norm(s):
    """Normalized comparison key (accents, case, punctuation, '&'/'and', leading 'the' all removed)."""
    s = unicodedata.normalize("NFKD", unquote(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    s = s.replace("&", " and ")
    s = re.sub(r"[’'`´]", "", s)                      # "don't" -> "dont", not "don t"
    s = re.sub(r"[^\w]+|_", " ", s, flags=re.UNICODE).strip()
    s = re.sub(r"^the ", "", s)
    s = re.sub(r"\band\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def compact(s):
    return norm(s).replace(" ", "")


def _is_latin(s):
    return any(ch.isascii() and ch.isalpha() for ch in s)


# ============================================================================= reference -> title variants
def title_variants(ref, limit=14):
    """-> [(title, stage)] with stage 1 = full title, 2 = original / alternative.  No duplicates."""
    out, seen = [], set()

    def add(t, stage):
        t = (t or "").strip()
        k = norm(t)
        if t and k and k not in seen:
            seen.add(k)
            out.append((t, stage))

    add(ref.get("title"), 1)
    add(ref.get("original_title"), 2)
    for t in ref.get("titles") or []:
        add(t, 2)
    # "Ben 10: Alien Force" -> also the part before ':' (stage 3 = weaker: it may be the parent show, not this one).
    # The part AFTER the colon is never used on its own - it is too generic ("Alien Force").
    for t, st in list(out):
        head = t.split(":")[0]
        if ":" in t and len(norm(head)) >= 5 and len(norm(head).split()) >= 2:
            add(head, 3)
    latin = [v for v in out if _is_latin(v[0])]
    rest = [v for v in out if not _is_latin(v[0])]
    return (latin + rest)[:limit]


def keywords(ref, limit=3):
    """Distinctive words of the titles (rare, long) - used only when the other stages found nothing."""
    words = {}
    for t, _ in title_variants(ref):
        if not _is_latin(t):
            continue
        for w in norm(t).split():
            if len(w) >= 4 and w not in GENERIC and not w.isdigit():
                words[w] = words.get(w, 0) + 1
    ranked = sorted(words, key=lambda w: (-words[w], -len(w), w))
    return ranked[:limit]


# ============================================================================= directories
def directory_priority(ref, categories=None):
    """Which directories to look in first. The media type and origin only decide the ORDER - every directory
    can still be searched, because none of them holds only one kind of content."""
    cats = list(categories or ic.CATEGORIES)
    country = {c.upper() for c in ref.get("origin_country") or []}
    lang = (ref.get("original_language") or "").lower()
    if ref.get("media_type") == "movie":
        order = ["movies", "misc", "tvs", "kdrama", "asiandrama"]
        if country & {"KR"} or lang == "ko":
            order = ["movies", "kdrama", "asiandrama", "misc", "tvs"]
        elif country & {"CN", "JP", "TW", "TH", "HK", "VN", "PH", "ID", "MY", "SG"} or lang in ("zh", "ja", "th", "cn"):
            order = ["movies", "asiandrama", "misc", "tvs", "kdrama"]
    else:
        order = ["tvs", "misc", "movies", "kdrama", "asiandrama"]
        if country & {"KR"} or lang == "ko":
            order = ["kdrama", "tvs", "asiandrama", "misc", "movies"]
        elif country & {"CN", "JP", "TW", "TH", "HK", "VN", "PH", "ID", "MY", "SG"} or lang in ("zh", "ja", "th", "cn"):
            order = ["asiandrama", "tvs", "kdrama", "misc", "movies"]
    ranked = [c for c in order if c in cats] + [c for c in cats if c not in order]
    return ranked


def probe_names(ref, limit=3):
    """A few exact folder names worth asking the site for directly (one cheap request each), best first."""
    year = ref.get("year") or None
    movie = ref.get("media_type") == "movie"
    out, seen = [], set()
    for title, _ in title_variants(ref)[:3]:
        if not _is_latin(title):
            continue
        for g in ic.name_guesses(title, year if movie else None, limit=6):
            if movie and year and not re.search(r"\(\d{4}\)$", g):
                continue            # movies/ folders are "Title (Year)"
            if g not in seen:
                seen.add(g)
                out.append(g)
    if movie and year:
        pass
    else:
        for title, _ in title_variants(ref)[:1]:
            if year:
                g = f"{title} ({year})"
                if g not in seen:
                    out.append(g)
    return out[:limit]


# ============================================================================= scoring
def _sim(a, b):
    """Similarity of two normalized strings, 0-100."""
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    if a.replace(" ", "") == b.replace(" ", ""):
        return 97.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio() * 100
    at, bt = a.split(), b.split()
    sa, sb = set(at), set(bt)
    if len(at) >= 2 and sa <= sb:                         # every word of the wanted title is in the folder name
        extra = len(sb) - len(sa)
        ratio = max(ratio, 90.0 - min(extra, 6) * 2.5)
    elif len(bt) >= 2 and sb <= sa:                       # folder name is a shorter form of the wanted title
        ratio = max(ratio, 80.0 - min(len(sa) - len(sb), 6) * 2.5)
    elif len(at) == 1 or len(bt) == 1:                    # a single word alone proves little
        ratio = min(ratio, 58.0)       # below SHOW_MIN: never shown on similarity alone
    return ratio


def year_adjust(ref_year, folder_year, movie):
    if not ref_year or not folder_year:
        return 0.0
    d = abs(ref_year - folder_year)
    if d == 0:
        return 8.0
    if d == 1:
        return 3.0
    return -12.0 if movie else (-3.0 if folder_year > ref_year else -8.0)


def score_name(ref, name, variants=None, rank_bonus=0.0):
    """-> (score 0-100, how, folder_year) for one folder name against the reference."""
    variants = variants or title_variants(ref)
    title, fyear, full = clean_release_name(name)
    forms = {norm(title), norm(full)} - {""}
    if not forms:
        return 0.0, "", fyear
    best, how = 0.0, ""
    for t, stage in variants:
        v = norm(t)
        if not v:
            continue
        s = max(_sim(v, f) for f in forms)
        if s >= 99.5 and stage == 1:
            lab = "full title"
        elif s >= 99.5:
            lab = "original / alternative title"
        elif s >= 96:
            lab = "normalized title"
        else:
            lab = "similar title"
        if stage == 3:
            s -= 14.0                       # "Ben 10" is not "Ben 10: Alien Force"
            lab = "main title only" if s > 0 else lab
        elif stage == 2 and s < 99.5:
            s -= 1.5
        if s > best:
            best, how = s, lab
    if best <= 0:
        return 0.0, "", fyear
    movie = ref.get("media_type") == "movie"
    best = best + year_adjust(ref.get("year"), fyear, movie) + rank_bonus
    return max(0.0, min(100.0, round(best, 1))), how, fyear


def keyword_score(ref, name, kws):
    """Stage 4: folder must contain ALL distinctive keywords (or all but one when there are 3)."""
    if not kws:
        return 0.0
    title, fyear, full = clean_release_name(name)
    toks = set(norm(full).split())
    got = sum(1 for k in kws if k in toks)
    need = len(kws) if len(kws) < 3 else len(kws) - 1
    if len(kws) == 1 or got < need:
        return 0.0
    base = 64.0 + 4.0 * got
    return max(0.0, min(84.0, base + year_adjust(ref.get("year"), fyear, ref.get("media_type") == "movie")))


def rank_names(ref, names, category="", cat_rank=0, min_score=SHOW_MIN, top=12):
    """Rank folder names of ONE directory. -> [{name, category, score, how, year}] best first."""
    variants = title_variants(ref)
    bonus = {0: 2.0, 1: 1.0}.get(cat_rank, 0.0)
    # cheap pre-filter: skip names sharing no 3-letter chunk with any variant (keeps 10k-name lists fast)
    chunks = set()
    for t, _ in variants:
        n = norm(t).replace(" ", "")
        chunks |= {n[i:i + 3] for i in range(0, max(1, len(n) - 2))}
    out = []
    for name in names:
        cn = compact(clean_release_name(name)[2] or name)
        if chunks and not any(c in cn for c in chunks):
            continue
        sc, how, fy = score_name(ref, name, variants, bonus)
        if sc >= min_score:
            out.append({"name": name, "category": category, "score": sc, "how": how, "year": fy})
    # stage 4 only when nothing good was found by title similarity
    if not any(h["score"] >= 75 for h in out):
        kws = keywords(ref)
        have = {h["name"] for h in out}
        for name in names:
            if name in have:
                continue
            ks = keyword_score(ref, name, kws)
            if ks >= min_score:
                out.append({"name": name, "category": category, "score": round(ks + bonus, 1),
                            "how": "distinctive keywords: " + ", ".join(kws), "year": clean_release_name(name)[1]})
    out.sort(key=lambda h: (-h["score"], len(h["name"]), h["name"]))
    return out[:top]


def merge_hits(hits, top=15):
    """Several directories' hits -> one list: no duplicate URLs, best first, same-score ties keep priority order."""
    seen, out = set(), []
    for h in sorted(hits, key=lambda h: -h["score"]):
        key = h.get("url") or (h["category"], ic.canon(h["name"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out[:top]


def describe(name):
    """Small facts about a result row for the UI: extension (files) / 'Folder', year."""
    ext = ""
    low = (name or "").rsplit(".", 1)
    if len(low) == 2 and low[1].lower() in (ic.VIDEO_EXT | ic.ARCHIVE_EXT):
        ext = low[1].lower()
    return {"ext": ext, "kind": "File" if ext else "Folder"}
