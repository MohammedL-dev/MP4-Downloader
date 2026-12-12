#!/usr/bin/env python3
"""
index_core.py - pure logic for "Index of" file sites such as https://a.111477.xyz
(no browser, no network, no third-party packages - fully unit-testable).

  * URL tools          : classify a pasted URL, build/quote folder URLs, unwrap the p.<host>/bulk?u= gateway
  * Listing parser     : turn an "Index of" HTML page into (name, href, is_dir, size) rows
  * Name parser        : S01E01 / 1x01 / dates / absolute numbers + quality attributes of a file name
  * Version selection  : profiles (smallest / balanced / best), one consistent release per season
  * Naming             : Windows-safe target names (Plex / Jellyfin style)
"""
import difflib
import json
import re
import statistics
import unicodedata
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urljoin, urlparse, parse_qs

DEFAULT_ORIGIN = "https://a.111477.xyz"
GATEWAY_HOST = "p.111477.xyz"
CATEGORIES = ["tvs", "kdrama", "asiandrama", "movies", "misc"]
VIDEO_EXT = {"mkv", "mp4", "avi", "m4v", "ts", "mov", "wmv", "webm", "mpg", "mpeg"}
ARCHIVE_EXT = {"zip", "rar", "7z"}
SIDECAR_EXT = {"srt", "ass", "ssa", "sub", "nfo", "idx", "vtt"}


# =============================================================================
# URL tools
# =============================================================================
def canon(s):
    """Key used to compare names: unquoted, NFC, casefolded, whitespace collapsed."""
    s = unicodedata.normalize("NFC", unquote(s or ""))
    return re.sub(r"\s+", " ", s).strip().casefold()


def q_seg(name):
    """Quote ONE path segment the way the site does (%20 for spaces, never '+')."""
    return quote(unicodedata.normalize("NFC", name), safe="")


def unwrap_gateway(url):
    """https://p.111477.xyz/bulk?u=<encoded url>  ->  the original a.<host> url (decoded once)."""
    try:
        p = urlparse(url)
        if p.netloc.startswith("p.") and "u" in parse_qs(p.query):
            return parse_qs(p.query)["u"][0]
    except Exception:
        pass
    return url


def origin_of(url, default=DEFAULT_ORIGIN):
    p = urlparse(url or "")
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else default


def gateway_url(file_url):
    p = urlparse(file_url)
    host = "p." + p.netloc.split(".", 1)[1] if p.netloc.startswith("a.") else GATEWAY_HOST
    from urllib.parse import quote_plus
    return f"{p.scheme}://{host}/bulk?u=" + quote_plus(file_url)


@dataclass
class UrlInfo:
    kind: str                   # root | category | show | season | file | other
    url: str
    origin: str
    category: str = ""
    segments: list = field(default_factory=list)   # decoded path segments


def classify_url(url):
    url = unwrap_gateway((url or "").strip())
    p = urlparse(url)
    origin = f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else DEFAULT_ORIGIN
    segs = [unquote(s) for s in p.path.split("/") if s]
    ext = PurePosixPath(segs[-1]).suffix.lstrip(".").lower() if segs else ""
    if segs and ext in VIDEO_EXT | ARCHIVE_EXT:
        return UrlInfo("file", url, origin, segs[0], segs)
    if not segs:
        return UrlInfo("root", origin + "/", origin)
    base = origin + "/" + "/".join(q_seg(s) for s in segs) + "/"
    kind = {1: "category", 2: "show", 3: "season"}.get(len(segs), "season")
    return UrlInfo(kind, base, origin, segs[0], segs)


def dir_url(origin, *segments):
    return origin.rstrip("/") + "/" + "/".join(q_seg(s) for s in segments) + "/"


def title_case(s):
    small = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs"}
    words = s.split()
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        out.append(lw if (i and lw in small) else (w[:1].upper() + w[1:]))
    return " ".join(out)


def name_guesses(name, year=None, limit=8):
    """Plausible exact folder names for a typed title (most likely first, no duplicates)."""
    name = re.sub(r"\s+", " ", unicodedata.normalize("NFC", name or "")).strip()
    if not name:
        return []                                    # nothing typed -> nothing to guess (no more "The")
    cands = [name, title_case(name)]
    if name.lower().startswith("the "):
        cands.append(name[4:])
    else:
        cands.append("The " + name)
    cands.append(name.replace(":", " -").replace("  ", " "))
    cands.append(name.replace(":", ""))
    cands.append(name.replace("&", "and"))
    cands.append(name.replace(" and ", " & "))
    cands.append(name.replace("'", "’"))
    if year:
        cands += [f"{c} ({year})" for c in list(cands[:3])]
    seen, out = set(), []
    for c in cands:
        c = c.strip()
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out[:limit]


def norm_title(s):
    s = unicodedata.normalize("NFKD", unquote(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    s = re.sub(r"\((?:19|20)\d{2}\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^the ", "", s)
    return s


def _strip_punct(s):
    """Remove common punctuation for matching: hyphens, colons, apostrophes, dots."""
    return re.sub(r"[-:'.!?,;\"()&]+", " ", s).strip()


def rank_candidates(query, names, top=8):
    """names: folder names. Returns [(score 0-100, name)] best first.

    Improvement 5: Multi-tier local matcher:
      Tier 1: Exact normalized match (100)
      Tier 2: Punctuation-normalized match (97)
      Tier 3: Prefix match / query is a word in the name (90)
      Tier 4: Substring match (82)
      Tier 5: Token overlap - all query words appear in name (78+)
      Tier 6: Fuzzy match via difflib (variable)
    """
    q = norm_title(query)
    res = []
    if not q:
        return res
    q_tokens = set(q.split())
    for n in names:
        nn = norm_title(n)
        if not nn:
            continue
        # Tier 1: exact normalized match
        if nn == q:
            sc = 100.0
        # Tier 2: punctuation-normalized (strip common punctuation differences)
        elif _strip_punct(nn) == _strip_punct(q):
            sc = 97.0
        else:
            # Tier 6 baseline: fuzzy match
            sc = difflib.SequenceMatcher(None, q, nn).ratio() * 100
            # Tier 3: prefix or exact word match
            if nn.startswith(q) or q in nn.split():
                sc = max(sc, 90.0)
            # Tier 4: substring
            elif q in nn:
                sc = max(sc, 82.0)
            # Tier 5: all query tokens present in name
            nt = set(nn.split())
            if q_tokens and q_tokens <= nt:
                sc = max(sc, 78.0 + 10 * len(q_tokens) / max(1, len(nt)))
        res.append((round(sc, 1), n))
    res.sort(key=lambda x: (-x[0], len(x[1]), x[1]))
    return [r for r in res if r[0] >= 55][:top]


# =============================================================================
# Listing parser
# =============================================================================
@dataclass
class Entry:
    name: str           # decoded name, no trailing slash
    href: str           # absolute URL (directories end with "/")
    is_dir: bool
    size: int = 0       # bytes, approximate (from the listing)


_SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(B|KB|KiB|MB|MiB|GB|GiB|TB|TiB)\b", re.I)
_MULT = {"b": 1, "kb": 1024, "kib": 1024, "mb": 1024 ** 2, "mib": 1024 ** 2,
         "gb": 1024 ** 3, "gib": 1024 ** 3, "tb": 1024 ** 4, "tib": 1024 ** 4}


def parse_size(text):
    m = _SIZE_RE.search(text or "")
    if not m:
        return 0
    return int(float(m.group(1).replace(",", ".")) * _MULT[m.group(2).lower()])


class _ListingHTML(HTMLParser):
    """Collects every <a> (href + inner text) and the plain text right after it (where the size sits)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []          # [href, inner_text, trailing_text]
        self._open = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            self.items.append([dict(attrs).get("href") or "", "", ""])
            self._open = True
        elif tag == "tr":
            self._open = None            # new row: later text must not be glued to the previous link

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "a":
            self._open = False

    def handle_data(self, data):
        if self._skip or not self.items or self._open is None:
            return
        self.items[-1][1 if self._open else 2] += data


def parse_listing(html, page_url):
    """
    Parse an "Index of" page. Only links that point to a direct child of page_url are returned
    (this drops '../', sort links, the search box and the 'copy' icons). The p.<host>/bulk gateway
    links are unwrapped. Duplicates (name + icon links) are merged.
    """
    page_url = unwrap_gateway(page_url)
    if not page_url.endswith("/"):
        page_url += "/"
    base_path = urlparse(page_url).path
    base_segs = [s for s in base_path.split("/") if s]
    pr = _ListingHTML()
    pr.feed(html or "")
    out, seen = [], {}
    for href, text, tail in pr.items:
        href = (href or "").strip()
        if not href or href.startswith(("#", "?", "javascript:", "mailto:")):
            continue
        full = unwrap_gateway(urljoin(page_url, href))
        p = urlparse(full)
        segs = [s for s in p.path.split("/") if s]
        if len(segs) != len(base_segs) + 1 or [canon(a) for a in segs[:-1]] != [canon(a) for a in base_segs]:
            continue
        name = unquote(segs[-1])
        is_dir = p.path.endswith("/")
        key = canon(name)
        size = parse_size(tail) or parse_size(text)
        if key in seen:
            e = seen[key]
            if not e.size and size:
                e.size = size
            continue
        e = Entry(name=name, href=full if is_dir else full.split("?")[0], is_dir=is_dir, size=size)
        seen[key] = e
        out.append(e)
    return out


def parse_text_listing(text, page_url):
    """Fallback for plain text copies of a listing: 'name<TAB or spaces>  848.12 MB' per line."""
    page_url = unwrap_gateway(page_url)
    if not page_url.endswith("/"):
        page_url += "/"
    out = []
    for line in (text or "").splitlines():
        line = line.replace("\U0001F4CB", " ").replace("⬇️", " ").replace("⬇", " ").strip()
        if not line or line.startswith("../"):
            continue
        m = re.match(r"^(.*?)\s*(?:\t|\s{2,}|\s)(-|\d[\d.,]*\s*(?:B|KB|MB|GB|TB))\s*$", line, re.I)
        if not m:
            continue
        name, size = m.group(1).strip(), m.group(2)
        is_dir = name.endswith("/")
        name = name.rstrip("/")
        out.append(Entry(name, page_url + q_seg(name) + ("/" if is_dir else ""), is_dir, parse_size(size)))
    return out


def looks_like_listing(html):
    return bool(html) and ("Index of" in html[:20000] or html.count("<a ") > 3) and "Just a moment" not in html[:5000]


def looks_like_challenge(status, headers, body):
    h = {k.lower(): v for k, v in (headers or {}).items()}
    if h.get("cf-mitigated", "").lower() == "challenge":
        return True
    head = (body or "")[:6000].lower()
    if any(k in head for k in ("just a moment", "__cf_chl", "challenge-platform", "cf-turnstile", "attention required")):
        return True
    return status in (403, 429, 503) and "index of" not in head


# =============================================================================
# File name parser
# =============================================================================
_RES = re.compile(r"(?<![0-9A-Za-z])(2160|1440|1080|720|576|480|360)\s?[pi](?![A-Za-z])|(?<![A-Za-z0-9])(4k|uhd)(?![A-Za-z0-9])", re.I)
_SRC = re.compile(r"(?<![A-Za-z0-9])(WEB[ ._-]?DL|WEB[ ._-]?Rip|WEB|Blu[ ._-]?Ray|BDRip|BRRip|BD|Remux|HDTV|DVDRip|DVD|HDRip)(?![A-Za-z0-9])", re.I)
_CODEC = re.compile(r"(?<![A-Za-z0-9])(x\.?265|h\.?265|HEVC|x\.?264|h\.?264|AVC|AV1|XviD)(?![A-Za-z0-9])", re.I)
_AUDIO = re.compile(r"(?<![A-Za-z0-9])(DDP|DD\+|E-?AC-?3|EAC3|AC-?3|AAC|DTS(?:-HD(?:[ .]MA)?)?|TrueHD|FLAC|Opus|MP3)(?:[ ._-]?([1257]\.[01]))?(?![A-Za-z0-9])", re.I)
_CHAN = re.compile(r"(?<![0-9.])([1257]\.[01])(?![0-9])")
_HDR = re.compile(r"(?<![A-Za-z0-9])(HDR10\+?|HDR|DV|Dolby[ .]Vision)(?![A-Za-z0-9])", re.I)
_YEAR = re.compile(r"\(?((?:19|20)\d{2})\)?")

_RES_BAD = {264, 265, 480, 576, 720, 1080, 2160, 4320}


@dataclass
class Attrs:
    resolution: int = 0         # 0 = unknown
    source: str = ""            # WEB-DL | WEBRip | BluRay | Remux | HDTV | DVD | ""
    codec: str = ""             # x265 | x264 | AV1 | XviD | ""
    audio: str = ""
    hdr: str = ""
    container: str = ""
    group: str = ""
    scheme: str = ""            # plain | bracket | scene
    year: int = 0


@dataclass
class Parsed:
    season: int = None
    episode: int = None
    episode_end: int = None
    kind: str = "episode"       # episode | date | absolute | movie | unknown
    title: str = ""
    attrs: Attrs = field(default_factory=Attrs)


def _norm_source(s):
    t = re.sub(r"[ ._-]", "", s).lower()
    if t == "web":
        return "WEB-DL"
    if t in ("webdl",):
        return "WEB-DL"
    if t == "webrip":
        return "WEBRip"
    if t in ("bluray", "bdrip", "brrip", "bd"):
        return "BluRay"
    if t == "remux":
        return "Remux"
    if t == "hdtv":
        return "HDTV"
    if t in ("dvdrip", "dvd", "hdrip"):
        return "DVD"
    return s


def _norm_codec(s):
    t = re.sub(r"[.]", "", s).lower()
    if t in ("x265", "h265", "hevc"):
        return "x265"
    if t in ("x264", "h264", "avc"):
        return "x264"
    return {"av1": "AV1", "xvid": "XviD"}.get(t, s)


def parse_attrs(name):
    a = Attrs()
    ext = PurePosixPath(name).suffix.lstrip(".").lower()
    a.container = ext
    stem = name[: -(len(ext) + 1)] if ext else name
    masked = stem

    def blank(rx):
        nonlocal masked
        masked = rx.sub(lambda m: " " * len(m.group(0)), masked)

    m = _RES.search(stem)
    if m:
        a.resolution = 2160 if (m.group(2) or "").lower() in ("4k", "uhd") else int(m.group(1))
    blank(_RES)
    m = _SRC.search(stem)
    if m:
        a.source = _norm_source(m.group(1))
    blank(_SRC)
    m = _CODEC.search(stem)
    if m:
        a.codec = _norm_codec(m.group(1))
    blank(_CODEC)
    m = _AUDIO.search(stem)
    if m:
        a.audio = (m.group(1).upper().replace("-", "") + (" " + m.group(2) if m.group(2) else "")).strip()
    blank(_AUDIO)
    if not a.audio:
        pass
    m = _CHAN.search(masked)
    if m and not a.audio:
        a.audio = m.group(1)
    m = _HDR.search(stem)
    if m:
        a.hdr = m.group(1).upper().replace("DOLBY VISION", "DV").replace("DOLBY.VISION", "DV")
    blank(_HDR)
    # release group: '-GROUP' straight after a quality token or a closing bracket
    gm = re.search(r"(?:\]|x\.?26[45]|h\.?26[45]|hevc|av1|xvid|\d{3,4}p|web-?dl|web-?rip|blu-?ray|hdtv|aac|ac3|dts|eac3)"
                   r"-([A-Za-z0-9]{2,20})\s*$", stem, re.I)
    if gm:
        g = gm.group(1)
        if not (_RES.fullmatch(g) or re.fullmatch(r"\d{3,4}[pi]", g, re.I) or _SRC.fullmatch(g) or _CODEC.fullmatch(g)):
            a.group = g
    if "[" in stem:
        a.scheme = "bracket"
    elif " " not in stem and stem.count(".") >= 3:
        a.scheme = "scene"
    else:
        a.scheme = "plain"
    ym = re.search(r"[ .(\[]((?:19|20)\d{2})[ .)\]]", stem)
    if ym:
        a.year = int(ym.group(1))
    return a, masked, stem


_EP_SXE = re.compile(r"(?<![A-Za-z0-9])S(\d{1,2})[ ._-]?E(\d{1,4})(?![0-9])", re.I)
_EP_CONT = re.compile(r"^(?:[ ._-]?E(\d{1,4})|-(\d{2,3}))(?![0-9pPiIxXkK])", re.I)
_EP_NXN = re.compile(r"(?<![0-9A-Za-z])(\d{1,2})x(\d{2,3})(?![0-9A-Za-z])", re.I)
_EP_VERBOSE = re.compile(r"Season[ ._-]?(\d{1,2})[ ._-]*(?:Episode|Ep)[ ._-]?(\d{1,4})", re.I)
_EP_E = re.compile(r"(?:^|[ ._\[(-])E(?:p(?:isode)?)?[ ._-]?(\d{1,4})(?![0-9A-Za-z])", re.I)
_EP_DATE = re.compile(r"((?:19|20)\d{2})[.\- ](\d{2})[.\- ](\d{2})")
_EP_ABS = re.compile(r"(?:^|[ _\]\)-])(?:-\s)?(\d{2,4})(?:v\d)?(?=$|[ _\[\(-])")


def parse_name(name, folder_season=None, movie_mode=False):
    attrs, masked, stem = parse_attrs(name)
    p = Parsed(attrs=attrs)
    if movie_mode:
        m = re.match(r"^(.*?)[ .(\[]+((?:19|20)\d{2})[ .)\]]", stem)
        p.kind = "movie"
        p.title = (m.group(1) if m else stem).replace(".", " ").strip(" -")
        return p
    m = _EP_SXE.search(masked)
    if m:
        p.season, p.episode = int(m.group(1)), int(m.group(2))
        rest = masked[m.end():]
        last = p.episode
        while True:
            c = _EP_CONT.match(rest)
            if not c:
                break
            n = int(c.group(1) or c.group(2))
            if not (last < n <= last + 9):
                break
            p.episode_end = last = n
            rest = rest[c.end():]
        p.title = _guess_title(masked, m.end())
        return p
    m = _EP_NXN.search(masked)
    if m:
        p.season, p.episode = int(m.group(1)), int(m.group(2))
        p.title = _guess_title(masked, m.end())
        return p
    m = _EP_VERBOSE.search(masked)
    if m:
        p.season, p.episode = int(m.group(1)), int(m.group(2))
        p.title = _guess_title(masked, m.end())
        return p
    if folder_season is not None:
        m = _EP_E.search(masked)
        if m:
            p.season, p.episode = folder_season, int(m.group(1))
            p.title = _guess_title(masked, m.end())
            return p
    m = _EP_DATE.search(masked)
    if m:
        p.kind = "date"
        p.season = folder_season
        p.episode = None
        p.title = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        return p
    m = _EP_ABS.search(masked)
    if m and int(m.group(1)) not in _RES_BAD and not re.fullmatch(r"(19|20)\d{2}", m.group(1)):
        p.kind = "absolute"
        p.season, p.episode = folder_season, int(m.group(1))
        p.title = _guess_title(masked, m.end())
        return p
    p.kind = "unknown"
    p.title = stem
    return p


def _guess_title(masked, pos):
    t = masked[pos:]
    t = re.sub(r"\[[^\]]*\]", " ", t)
    t = re.sub(r"\s+", " ", t.replace(".", " ").replace("_", " ")).strip(" -")
    return t


# =============================================================================
# Variants + selection
# =============================================================================
@dataclass
class Variant:
    name: str
    url: str
    size: int
    season: int
    episode: int
    episode_end: int = None
    attrs: Attrs = field(default_factory=Attrs)
    title: str = ""
    kind: str = "episode"
    flags: list = field(default_factory=list)

    @property
    def signature(self):
        a = self.attrs
        return (a.group or "~" + a.scheme, a.source, a.codec, a.resolution)

    def label(self):
        a = self.attrs
        bits = [f"{a.resolution}p" if a.resolution else "?p", a.source or "?", a.codec or "?"]
        if a.audio:
            bits.append(a.audio)
        bits.append(a.container or "?")
        bits.append(fmt_size(self.size))
        if a.group:
            bits.append(a.group)
        return " | ".join(bits)

    def to_dict(self):
        d = asdict(self)
        d["signature"] = list(self.signature)
        return d

    @staticmethod
    def from_dict(d):
        d = dict(d)
        d.pop("signature", None)
        d["attrs"] = Attrs(**d.get("attrs", {}))
        return Variant(**d)


def fmt_size(n):
    if not n:
        return "? MB"
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    return f"{n / 1024 ** 2:.0f} MB"


SEASON_DIR_RE = re.compile(r"^(?:season|series|saison|s)[ ._-]?0*(\d{1,2})(?!\d)", re.I)


def season_number(dirname):
    m = SEASON_DIR_RE.match(dirname.strip())
    if m:
        return int(m.group(1))
    if re.match(r"^specials?$", dirname.strip(), re.I):
        return 0
    return None


def entries_to_variants(entries, folder_season=None, movie_mode=False):
    """File entries -> Variants (videos and archives only). Multi-episode files are listed once under their first episode."""
    out = []
    for e in entries:
        if e.is_dir:
            continue
        ext = PurePosixPath(e.name).suffix.lstrip(".").lower()
        if ext not in VIDEO_EXT and ext not in ARCHIVE_EXT:
            continue
        if re.search(r"(^|[ ._-])sample([ ._-]|$)", e.name, re.I):
            continue
        p = parse_name(e.name, folder_season, movie_mode)
        if p.kind == "unknown" and not movie_mode:
            continue
        season = p.season if p.season is not None else folder_season
        ep = p.episode
        if movie_mode:
            season, ep = 0, 1
        if ep is None and p.kind == "date":
            continue
        v = Variant(name=e.name, url=e.href, size=e.size, season=season if season is not None else 1,
                    episode=ep, episode_end=p.episode_end, attrs=p.attrs, title=p.title, kind=p.kind)
        if folder_season is not None and p.season is not None and p.season != folder_season:
            v.flags.append(f"folder says season {folder_season}")
        if p.kind == "absolute":
            v.flags.append("absolute number")
        out.append(v)
    return out


def group_episodes(variants):
    """{(season, episode): [Variant]} sorted."""
    eps = {}
    for v in variants:
        eps.setdefault((v.season, v.episode), []).append(v)
    return dict(sorted(eps.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or 0)))


SOURCE_RANK = {"Remux": 0, "BluRay": 1, "WEB-DL": 2, "WEBRip": 3, "HDTV": 4, "DVD": 5, "": 6}
CODEC_RANK = {"x265": 0, "AV1": 0, "x264": 1, "": 2, "XviD": 3}

PROFILES = {
    "smallest": "Smallest file (still at least the minimum quality)",
    "balanced": "Balanced (1080p, small size, x265 preferred)",
    "best": "Best quality (highest resolution and source)",
}


@dataclass
class Profile:
    name: str = "balanced"
    min_res: int = 720
    target_res: int = 1080
    container: str = ""                 # "", "mkv", "mp4"
    groups: list = field(default_factory=list)   # preferred release groups, best first
    strict: bool = False                # no fallback: episode is "missing" if the anchor release lacks it
    consistent: bool = True


def _base_key(v, prof):
    a = v.attrs
    res = a.resolution or 0
    if prof.name == "smallest":
        too_low = 1 if (res and res < prof.min_res) else 0
        return (too_low, v.size or 10 ** 15, SOURCE_RANK.get(a.source, 6))
    if prof.name == "best":
        return (-res, SOURCE_RANK.get(a.source, 6), CODEC_RANK.get(a.codec, 2), -(v.size or 0))
    # balanced
    if res == 0:
        dist = (1, 0)
    elif res >= prof.target_res:
        dist = (0, res - prof.target_res)
    else:
        dist = (2, prof.target_res - res)
    return (dist, CODEC_RANK.get(a.codec, 2), v.size or 10 ** 15)


def variant_key(v, prof):
    gi = prof.groups.index(v.attrs.group) if v.attrs.group in prof.groups else len(prof.groups)
    cont = 0 if (not prof.container or v.attrs.container == prof.container) else 1
    return (gi if prof.groups else 0, cont, _base_key(v, prof), v.name)


@dataclass
class Choice:
    season: int
    episode: int
    chosen: Variant = None
    options: list = field(default_factory=list)     # all variants, best first
    flags: list = field(default_factory=list)
    covered_by: tuple = None                        # (season, episode) of a multi-episode file that already contains it


def mark_outliers(eps):
    """Flag size outliers inside one release signature (vs the median of that signature)."""
    by_sig = {}
    for vs in eps.values():
        for v in vs:
            if v.size:
                by_sig.setdefault(v.signature, []).append(v)
    for sig, vs in by_sig.items():
        if len(vs) < 3:
            continue
        med = statistics.median(v.size for v in vs)
        for v in vs:
            if v.size < 0.4 * med or v.size > 2.5 * med:
                v.flags.append("size differs a lot from the other episodes of this release")


ANCHOR_MIN_COVERAGE = 0.5      # share of the best release's episode count that an anchor candidate must reach


def select_season(eps, prof):
    """
    eps: {(season, episode): [Variant]}  ->  [Choice]
    Picks ONE consistent release for the whole season when possible ("anchor"), per-episode fallback otherwise.
    """
    mark_outliers(eps)
    keys = list(eps.keys())
    ranked = {k: sorted(eps[k], key=lambda v: variant_key(v, prof)) for k in keys}
    anchor = None
    if prof.consistent and len(keys) > 1:
        cover, score = {}, {}
        for k in keys:
            seen = set()
            for pos, v in enumerate(ranked[k]):
                s = v.signature
                if s in seen:
                    continue
                seen.add(s)
                cover[s] = cover.get(s, 0) + 1
                score[s] = score.get(s, 0) + pos
        if cover:
            best = max(cover.values())
            # "meaningful coverage": a release present in at least half of what the best-covered release has. A release below that
            # is too patchy to anchor a whole season, so it is only used per episode.
            cands = [s for s, c in cover.items() if c >= ANCHOR_MIN_COVERAGE * best]
            if prof.groups:     # the person asked for a release group: honour it if it covers most of the season
                pref = [s for s, c in cover.items() if s[0] in prof.groups and c >= 0.5 * best]
                if pref:
                    cands = pref
            # Profile preference decides first, at the level of the profile's QUALITY TIER (balanced: how close the resolution is to the
            # target; best: resolution; smallest: meets the minimum resolution). Releases in the same tier are interchangeable for this
            # purpose, so completeness and then the average rank decide between them. A missing episode costs less than one tier (per-episode
            # fallback covers it), so a one-episode gap can no longer hand the whole season to a release the profile ranks lower - while a
            # tiny size difference between equal-tier releases can no longer beat a complete release either.
            tier = {}
            for k in keys:
                for v in ranked[k]:
                    if v.signature in cands:
                        t = _base_key(v, prof)[0]
                        if v.signature not in tier or t < tier[v.signature]:
                            tier[v.signature] = t
            order = sorted(set(tier.values()))
            tier_rank = {sg: order.index(t) for sg, t in tier.items()}
            anchor = min(cands, key=lambda sg: (tier_rank[sg] + (len(keys) - cover[sg]) / len(keys), -cover[sg], score[sg] / cover[sg], str(sg)))
    out = []
    for k in keys:
        ch = Choice(season=k[0], episode=k[1], options=ranked[k])
        pick = None
        if anchor is not None:
            same = [v for v in ranked[k] if v.signature == anchor]
            if same:
                pick = same[0]
        if pick is None:
            if anchor is not None and prof.strict:
                ch.flags.append("missing in the chosen release (strict mode)")
            else:
                pick = ranked[k][0]
                if anchor is not None:
                    ch.flags.append("fallback: different release than the rest of the season")
        ch.chosen = pick
        if pick is not None:
            ch.flags += pick.flags
            if pick.attrs.resolution and pick.attrs.resolution < prof.min_res:
                ch.flags.append(f"below {prof.min_res}p")
        out.append(ch)
    # multi-episode files: the second episode is covered by the first
    for ch in out:
        v = ch.chosen
        if v and v.episode_end and v.episode_end > v.episode:
            for other in out:
                if other.season == ch.season and v.episode < other.episode <= v.episode_end and other.chosen is v:
                    other.covered_by = (ch.season, ch.episode)
    return out


# =============================================================================
# Naming
# =============================================================================
def safe_filename(name, fallback="file"):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    if not name:
        name = fallback
    if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", name, re.I):
        name = "_" + name
    if len(name) > 150:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:140] + "." + ext) if dot and 0 < len(ext) <= 8 else name[:150]
    return name


def target_name(v, show, template="{show} - S{season:02}E{episode:02}{ext}"):
    """template == '' / 'original' keeps the server's file name."""
    if not template or template == "original":
        return safe_filename(v.name)
    ext = "." + v.attrs.container if v.attrs.container else ""
    ep_end = f"-E{v.episode_end:02}" if v.episode_end and v.episode_end != v.episode else ""
    try:
        base = template.format(show=show, season=v.season or 0, episode=v.episode or 0, ext="",
                               title=v.title, res=v.attrs.resolution or "", group=v.attrs.group)
    except Exception:
        base = f"{show} - S{v.season or 0:02}E{v.episode or 0:02}"
    if ep_end:
        base += ep_end
    return safe_filename(base + ext)


def save_subdir(show, season, layout):
    """layout: 'flat' -> <show>/ ; 'plex' -> <show>/Season 01/"""
    parts = [safe_filename(show)]
    if layout == "plex" and season is not None:
        parts.append("Season Specials" if season == 0 else f"Season {season:02}")
    return parts


# =============================================================================
# JSON helpers shared by the GUI and the engine
# =============================================================================
def season_to_json(num, name, url, variants):
    return {"number": num, "name": name, "url": url, "variants": [v.to_dict() for v in variants]}


def dump_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def plan_items(choices):
    """[Choice] -> plain dicts for the download plan (skips missing episodes and 'covered by' duplicates)."""
    items, seen = [], set()
    for ch in choices:
        v = ch.chosen
        if v is None or ch.covered_by or v.url in seen:
            continue
        seen.add(v.url)
        items.append({"season": v.season, "episode": v.episode, "episode_end": v.episode_end,
                      "name": v.name, "url": v.url, "size": v.size, "title": v.title,
                      "attrs": asdict(v.attrs)})
    return items


# =============================================================================
# "Versions" - the simple picker: every release of the show is one version, the person picks
# one version and an episode range (no per-episode guessing)
# =============================================================================
def version_key(v):
    a = v.attrs
    return tuple(v.signature) + (a.container, a.audio)


@dataclass
class Version:
    key: tuple
    episodes: dict = field(default_factory=dict)     # (season, episode) -> Variant

    def sample(self):
        return next(iter(self.episodes.values()))

    def label(self):
        a = self.sample().attrs
        bits = [f"{a.resolution}p" if a.resolution else "?p", a.source or "?", a.codec or "?"]
        if a.audio:
            bits.append(a.audio)
        bits.append((a.container or "?").upper())
        if a.group:
            bits.append(a.group)
        return " | ".join(bits)

    def total_size(self, keys=None):
        return sum(v.size for k, v in self.episodes.items() if keys is None or k in keys)

    def avg_size(self):
        sizes = [v.size for v in self.episodes.values() if v.size]
        return sum(sizes) // len(sizes) if sizes else 0

    def ep_numbers(self, season=None):
        return sorted({k[1] for k in self.episodes if (season is None or k[0] == season) and k[1] is not None})


def build_versions(variants):
    """[Variant] -> [Version], most complete first, then highest resolution."""
    by = {}
    for v in sorted(variants, key=lambda x: x.name):
        if v.episode is None:
            continue
        ver = by.setdefault(version_key(v), Version(version_key(v)))
        ver.episodes.setdefault((v.season, v.episode), v)
    return sorted(by.values(), key=lambda x: (-len(x.episodes), -(x.sample().attrs.resolution or 0), x.label()))


def build_combined_version(variants, prof=None):
    """Build a synthetic all-found-episodes version from the best files across releases.

    Returns None if a single release already contains every indexed episode or if
    there is no complete union. Missing episode numbers absent from all variants
    are intentionally not generated.
    """
    variants = [v for v in (variants or []) if v.episode is not None]
    if not variants:
        return None
    releases = build_versions(variants)
    keys = {key for release in releases for key in release.episodes}
    if not keys or any(len(release.episodes) == len(keys) for release in releases):
        return None
    profile = prof or Profile()
    by_episode = group_episodes(variants)
    combined = {}
    seasons = sorted({key[0] for key in by_episode}, key=lambda value: value or 0)
    for season in seasons:
        season_map = {key: choices for key, choices in by_episode.items() if key[0] == season}
        for choice in select_season(season_map, profile):
            if choice.chosen is not None:
                combined[(choice.season, choice.episode)] = choice.chosen
    if set(combined) != keys:
        return None
    version = Version(key=("__combined__",), episodes=combined)
    version._is_combined = True
    return version


def parse_episode_spec(text):
    """'1-5' / '1,3,5-8' / '1 2 3' -> set of ints; '' -> None (= all). Raises ValueError with a friendly text."""
    if not text or not text.strip():
        return None
    out = set()
    text = re.sub(r"(\d)\s*(?:to|-|\.\.)\s*(\d)", r"\1-\2", text.strip(), flags=re.I)
    for part in re.split(r"[,;\s]+", text):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)|(\d+)", part)
        if not m:
            raise ValueError(f"I cannot understand '{part}'. Write numbers like  1-12   or   1,3,5-8")
        if m.group(3):
            out.add(int(m.group(3)))
        else:
            a, b = int(m.group(1)), int(m.group(2))
            out.update(range(min(a, b), max(a, b) + 1))
    return out


def pick_episodes(version, spec, season=None):
    """-> [Variant] of this version inside the episode set `spec` (None = all), optionally one season only."""
    out = []
    for (s, e), v in sorted(version.episodes.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or 0)):
        if season is not None and s != season:
            continue
        if spec is not None:
            last = v.episode_end or e
            if not any(n in spec for n in range(e, last + 1)):
                continue
        out.append(v)
    return out


# =============================================================================
# Audio language: read it from the first bytes of a file (no download of the video)
#   .mkv : the Tracks element sits in the first few hundred KB
#   .mp4 : the 'moov' box (at the start, or right after 'mdat' - then it must be fetched separately)
# A language that is not written in the file is reported as unknown - we never guess.
# =============================================================================
LANG_NAMES = {
    "heb": "Hebrew", "he": "Hebrew", "eng": "English", "en": "English", "jpn": "Japanese", "ja": "Japanese",
    "ara": "Arabic", "ar": "Arabic", "fre": "French", "fra": "French", "fr": "French", "spa": "Spanish",
    "es": "Spanish", "ger": "German", "deu": "German", "de": "German", "rus": "Russian", "ru": "Russian",
    "ita": "Italian", "it": "Italian", "por": "Portuguese", "pt": "Portuguese", "tur": "Turkish", "tr": "Turkish",
    "kor": "Korean", "ko": "Korean", "chi": "Chinese", "zho": "Chinese", "zh": "Chinese", "hin": "Hindi",
    "hi": "Hindi", "pol": "Polish", "pl": "Polish", "dut": "Dutch", "nld": "Dutch", "nl": "Dutch",
    "swe": "Swedish", "sv": "Swedish", "per": "Persian", "fas": "Persian", "fa": "Persian", "ukr": "Ukrainian",
    "uk": "Ukrainian", "gre": "Greek", "ell": "Greek", "el": "Greek", "tha": "Thai", "th": "Thai",
}
_NAME_WORDS = (("hebrew", "Hebrew"), ("עברית", "Hebrew"), ("english", "English"), ("arabic", "Arabic"),
               ("french", "French"), ("spanish", "Spanish"), ("german", "German"), ("russian", "Russian"),
               ("japanese", "Japanese"))


def lang_name(code, track_name=""):
    """ISO code (or BCP-47) -> English name; '' when unknown / undetermined."""
    c = (code or "").strip().lower().split("-")[0].split("_")[0]
    if c in LANG_NAMES:
        return LANG_NAMES[c]
    if c and c not in ("und", "mis", "mul", "zxx"):
        return c.upper()
    low = (track_name or "").lower()
    for word, nm in _NAME_WORDS:
        if word in low:
            return nm
    return ""


def _vint(buf, pos, keep_marker):
    if pos >= len(buf):
        return None
    b = buf[pos]
    ln, mask = 1, 0x80
    while ln <= 8 and not (b & mask):
        ln += 1
        mask >>= 1
    if ln > 8 or pos + ln > len(buf):
        return None
    val = b if keep_marker else (b & (mask - 1))
    for i in range(1, ln):
        val = (val << 8) | buf[pos + i]
    return val, ln, (not keep_marker and val == (1 << (7 * ln)) - 1)


def _ebml(buf, start, end):
    """yield (id, data_start, data_end_clamped, truncated) for the elements between start and end."""
    pos = start
    while pos < end:
        r = _vint(buf, pos, True)
        if not r:
            return
        eid, il, _ = r
        s = _vint(buf, pos + il, False)
        if not s:
            return
        size, sl, unknown = s
        ds = pos + il + sl
        de = end if unknown else ds + size
        yield eid, ds, min(de, end), de > end
        pos = de


def _mkv_audio(buf):
    """-> list of (code, track_name) of the audio tracks, or None if the Tracks element is not in buf."""
    for eid, ds, de, _ in _ebml(buf, 0, len(buf)):
        if eid != 0x18538067:                      # Segment
            continue
        for e2, s2, d2, _ in _ebml(buf, ds, de):
            if e2 == 0x1F43B675:                   # Cluster: no Tracks before the video data
                return None
            if e2 != 0x1654AE6B:                   # Tracks
                continue
            out = []
            for e3, s3, d3, _ in _ebml(buf, s2, d2):
                if e3 != 0xAE:                     # TrackEntry
                    continue
                ttype, lang, bcp, name = None, None, None, ""
                for e4, s4, d4, _ in _ebml(buf, s3, d3):
                    raw = bytes(buf[s4:d4])
                    if e4 == 0x83:
                        ttype = int.from_bytes(raw, "big") if raw else None
                    elif e4 == 0x22B59C:
                        lang = raw.split(b"\0")[0].decode("ascii", "ignore")
                    elif e4 == 0x22B59D:
                        bcp = raw.split(b"\0")[0].decode("ascii", "ignore")
                    elif e4 == 0x536E:
                        name = raw.decode("utf-8", "ignore")
                if ttype == 2:
                    out.append((bcp or lang or "", name))
            return out
    return None


def _boxes(buf, start, end):
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(buf[pos:pos + 4], "big")
        typ = bytes(buf[pos + 4:pos + 8])
        hdr = 8
        if size == 1 and pos + 16 <= end:
            size, hdr = int.from_bytes(buf[pos + 8:pos + 16], "big"), 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos, pos + hdr, pos + size
        pos += size


def _mp4_audio(buf, total_size=0):
    """-> (tracks or None, need) ; need = (offset, length) when the 'moov' box is somewhere we did not read."""
    for typ, bs, ds, be in _boxes(buf, 0, len(buf)):
        if typ == b"moov":
            if be > len(buf):
                return None, (bs, min(be - bs, 16 * 1024 ** 2))
            out = []
            for t2, b2, d2, e2 in _boxes(buf, ds, be):
                if t2 != b"trak":
                    continue
                for t3, b3, d3, e3 in _boxes(buf, d2, e2):
                    if t3 != b"mdia":
                        continue
                    handler, code = b"", ""
                    for t4, b4, d4, e4 in _boxes(buf, d3, e3):
                        if t4 == b"hdlr":
                            handler = bytes(buf[d4 + 8:d4 + 12])
                        elif t4 == b"mdhd":
                            off = d4 + (32 if buf[d4] == 1 else 20)
                            v = int.from_bytes(buf[off:off + 2], "big")
                            code = "".join(chr(((v >> sh) & 31) + 0x60) for sh in (10, 5, 0))
                            if not re.fullmatch(r"[a-z]{3}", code):
                                code = ""
                    if handler == b"soun":
                        out.append((code, ""))
            return out, None
        if typ == b"mdat" and be < (total_size or 0) and be >= len(buf):
            return None, (be, 4 * 1024 ** 2)
    return None, None


def audio_tracks(buf, total_size=0):
    """-> (tracks, need): tracks = [(code, name)] or None (not readable); need = (offset, length) of another read."""
    if buf[:4] == b"\x1a\x45\xdf\xa3":
        return _mkv_audio(buf), None
    if buf[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"):
        return _mp4_audio(buf, total_size)
    return None, None


def audio_summary(tracks):
    """[(code, name)] -> 'Hebrew' / 'English, Hebrew' / '' (languages not written in the file)."""
    names = []
    for code, nm in tracks or []:
        n = lang_name(code, nm)
        if n and n not in names:
            names.append(n)
    return ", ".join(names)


# =============================================================================
# Episode selection that understands several seasons
#   one season shown :  1-5   3,7   (episode numbers of that season)
#   "All seasons"    :  30, 31   40-45   (counted in a row over all seasons)
#   always           :  S1E2   S3E10   S1E2-S1E5   S1E2-5   S2 (a whole season)   S1-S2
# =============================================================================
def parse_selection(text, order, absolute, season=None):
    """-> (set of (season, episode) keys or None for 'everything', [things that do not exist]).
    order    : sorted list of (season, episode) that exist (in any version)
    absolute : plain numbers count over `order` (all-seasons mode); otherwise they are episode numbers of `season`
    Raises ValueError with a friendly text."""
    if not text or not text.strip():
        return None, []
    t = re.sub(r"\s*(?:\bto\b|\.\.|-)\s*", "-", text.strip(), flags=re.I)
    have = set(order)
    out, missing = set(), []

    def key_of_number(n):
        if absolute:
            return order[n - 1] if 1 <= n <= len(order) else None
        return (season, n) if (season, n) in have else None

    for tok in re.split(r"[,;\s]+", t):
        if not tok:
            continue
        up = tok.upper()
        m = re.fullmatch(r"S(\d+)E(\d+)(?:-(?:S(\d+)E(\d+)|E?(\d+)))?", up)
        if m:
            a = (int(m[1]), int(m[2]))
            if m[3]:
                b = (int(m[3]), int(m[4]))
            elif m[5]:
                b = (a[0], int(m[5]))
            else:
                b = None
            if b is None:
                (out.add(a) if a in have else missing.append(f"S{a[0]}E{a[1]}"))
            else:
                lo, hi = min(a, b), max(a, b)
                got = {k for k in order if lo <= k <= hi}
                out |= got
                if not got:
                    missing.append(tok)
            continue
        m = re.fullmatch(r"S(\d+)(?:-S?(\d+))?", up)
        if m:
            lo, hi = int(m[1]), int(m[2] or m[1])
            lo, hi = min(lo, hi), max(lo, hi)
            got = {k for k in order if lo <= (k[0] or 0) <= hi}
            out |= got
            if not got:
                missing.append(tok)
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", up)
        if m:
            a = int(m[1])
            b = int(m[2]) if m[2] else a
            for n in range(min(a, b), max(a, b) + 1):
                k = key_of_number(n)
                (out.add(k) if k else missing.append(str(n)))
            continue
        raise ValueError(f"I cannot understand '{tok}'. Examples:  1-12   or   30, 31   or   S1E2, S3E10   or   S2")
    return out, missing


def pick_selection(version, keys):
    """-> [Variant] of this version whose episode(s) are in `keys` (None = all), in order."""
    out = []
    for (s, e), v in sorted(version.episodes.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or 0)):
        if keys is None or any((s, n) in keys for n in range(e, (v.episode_end or e) + 1)):
            out.append(v)
    return out
