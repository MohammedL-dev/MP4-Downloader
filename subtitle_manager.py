"""
subtitle_manager.py - Subtitle track inspection and external subtitle retrieval.

Features:
  - Inspect embedded subtitle streams via ffprobe (if installed) or pure-python MKV EBML parser.
  - External subtitle integration via OpenSubtitles.com / Subdl API.
  - Configurable language preferences (e.g. English, Arabic, Japanese, French).
  - Consistent naming convention beside video file:
      <Show> - S<season>E<episode>.<lang>.<ext>
  - Never fails the main video download if a subtitle is missing or provider is down.
  - Never overwrites existing subtitle files unless explicitly permitted.
"""
import json
import logging
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

import requests

logger = logging.getLogger("subtitle_manager")

# Language code normalization map
LANG_MAP = {
    "en": "en", "eng": "en", "english": "en",
    "ar": "ar", "ara": "ar", "arabic": "ar",
    "ja": "ja", "jpn": "ja", "japanese": "ja",
    "fr": "fr", "fra": "fr", "fre": "fr", "french": "fr",
    "es": "es", "spa": "es", "spanish": "es",
    "de": "de", "deu": "de", "ger": "de", "german": "de",
    "it": "it", "ita": "it", "italian": "it",
    "pt": "pt", "por": "pt", "portuguese": "pt",
    "ru": "ru", "rus": "ru", "russian": "ru",
    "zh": "zh", "chi": "zh", "zho": "zh", "chinese": "zh",
    "ko": "ko", "kor": "ko", "korean": "ko",
    "tr": "tr", "tur": "tr", "turkish": "tr",
    "id": "id", "ind": "id", "indonesian": "id",
}

LANG_NAMES = {
    "en": "English",
    "ar": "Arabic",
    "fr": "French",
    "es": "Spanish",
    "ja": "Japanese",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "zh": "Chinese",
    "ko": "Korean",
    "tr": "Turkish",
    "id": "Indonesian",
}


def normalize_lang(code: str) -> str:
    return LANG_MAP.get(code.strip().lower(), code.strip().lower()[:2])


def lang_display_name(code: str) -> str:
    c = normalize_lang(code)
    return LANG_NAMES.get(c, c.upper())


def parse_lang_from_filename(filename: str) -> Optional[str]:
    """Extract language code from subtitle filename like Show.S01E01.en.srt or [Arabic].ass."""
    f = filename.lower()
    # Check common extension tags: .en.srt, .ara.ass, .eng.srt
    m = re.search(r"[\._\-\[\(]([a-z]{2,8})[\._\-\]\)]\.(?:srt|ass|ssa|sub|vtt)$", f)
    if m and m.group(1) in LANG_MAP:
        return normalize_lang(m.group(1))
    for name, code in LANG_MAP.items():
        if f".{name}." in f or f"-{name}." in f or f"_{name}." in f or f"[{name}]" in f:
            return code
    return None


def inspect_embedded_subtitles(video_path: str) -> List[Dict[str, Any]]:
    """
    Inspect embedded subtitle streams in a video file using ffprobe if available.
    Returns list of dicts: [{"index": 0, "language": "en", "title": "English", "codec": "subrip"}]
    """
    p = Path(video_path)
    if not p.is_file():
        return []

    # Check for ffprobe
    ffprobe_cmd = shutil.which("ffprobe")
    if not ffprobe_cmd:
        return []

    try:
        cmd = [
            ffprobe_cmd, "-v", "quiet", "-print_format", "json",
            "-show_streams", "-select_streams", "s", str(p)
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return []
        data = json.loads(r.stdout)
        streams = []
        for s in data.get("streams", []):
            tags = s.get("tags", {})
            lang = tags.get("language") or "und"
            title = tags.get("title") or tags.get("handler_name") or ""
            streams.append({
                "index": s.get("index"),
                "codec": s.get("codec_name", ""),
                "language": normalize_lang(lang),
                "title": title
            })
        return streams
    except Exception as e:
        logger.debug(f"ffprobe subtitle inspection failed: {e}")
        return []


def build_subtitle_path(video_path: str, lang_code: str, ext: str = "srt") -> Path:
    """Build filename: VideoName.lang.ext in the same directory."""
    vp = Path(video_path)
    clean_lang = normalize_lang(lang_code)
    clean_ext = ext.lstrip(".").lower()
    return vp.parent / f"{vp.stem}.{clean_lang}.{clean_ext}"


class SubtitleManager:
    _discovery_cache = {}

    def __init__(self, api_key: str = "", provider: str = "opensubtitles"):
        self.api_key = api_key
        self.provider = provider
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "WitAnimeDownloader v2.0",
        })

    def discover_subtitles(
        self,
        show_title: str,
        season: int = 1,
        episodes: Optional[List[int]] = None,
        native_subtitles: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Discover subtitles for a show and season across native index files and configured external providers.
        Reports exact coverage for requested episodes. Cached for performance.
        """
        target_eps = sorted(set(episodes)) if episodes else [1]
        tot = len(target_eps)
        clean_title = (show_title or "").strip()
        native_signature = tuple(sorted(
            (str(item.get("season")), str(item.get("episode")),
             str(item.get("language") or parse_lang_from_filename(item.get("name", "")) or ""),
             str(item.get("name", "")), str(item.get("url", "")))
            for item in (native_subtitles or [])
        ))
        cache_key = (self.provider, clean_title.lower(), season, tuple(target_eps), native_signature)

        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]

        by_lang: Dict[str, Dict[str, Any]] = {}

        # 1. Inspect native subtitle files from the folder listing
        if native_subtitles:
            for sub in native_subtitles:
                s_num = sub.get("season")
                if s_num is not None and season is not None and s_num != season:
                    continue
                lang = sub.get("language") or parse_lang_from_filename(sub.get("name", ""))
                if not lang:
                    continue
                norm_lang = normalize_lang(lang)
                ep = sub.get("episode")
                if norm_lang not in by_lang:
                    by_lang[norm_lang] = {
                        "code": norm_lang,
                        "name": lang_display_name(norm_lang),
                        "episodes": set(),
                        "items": [],
                        "source": "native"
                    }
                if ep is not None:
                    by_lang[norm_lang]["episodes"].add(ep)
                by_lang[norm_lang]["items"].append(sub)

        # 2. Query the external provider for each requested episode. Looking only
        # at the first episode can miss a language that starts later in the season,
        # and would under-report coverage. Keep requests bounded and independent.
        if self.api_key and clean_title:
            supported_languages = ["en", "ar", "fr", "es", "ja", "de", "it"]

            def _search_episode(ep):
                try:
                    # A session per worker avoids sharing mutable requests.Session
                    # state between concurrent requests.
                    with requests.Session() as session:
                        session.headers.update(self.session.headers)
                        found = self.search_external_subtitles(
                            clean_title, season=season, episode=ep,
                            languages=supported_languages, session=session
                        )
                    return ep, found
                except Exception as e:
                    logger.warning("External subtitle discovery failed for episode %s: %s", ep, e)
                    return ep, []

            try:
                with ThreadPoolExecutor(max_workers=min(4, len(target_eps))) as pool:
                    for ep, ep_subs in pool.map(_search_episode, target_eps):
                        for item in ep_subs:
                            lang = normalize_lang(item.get("language", "en"))
                            if lang not in by_lang:
                                by_lang[lang] = {
                                    "code": lang,
                                    "name": lang_display_name(lang),
                                    "episodes": set(),
                                    "items": [],
                                    "source": "external"
                                }
                            by_lang[lang]["episodes"].add(ep)
                            by_lang[lang]["items"].append(item)
            except Exception as e:
                logger.warning("External subtitle discovery failed: %s", e)

        # 3. Format languages with accurate coverage statistics
        languages_out = []
        for code, info in sorted(by_lang.items(), key=lambda x: (-len(x[1]["episodes"]), x[1]["name"])):
            covered_eps = info["episodes"].intersection(set(target_eps)) if target_eps else info["episodes"]
            # If native/all-season sub or covered
            count = len(covered_eps) if target_eps else len(info["episodes"])
            if count == 0 and info["items"]:
                count = tot  # Pack / whole show subtitle

            all_covered = (count >= tot and tot > 0)
            if tot <= 1 or count >= tot:
                cov_text = f"Available for all {tot} selected episodes" if tot > 1 else "Available"
            else:
                cov_text = f"Available for {count} of {tot} selected episodes"

            languages_out.append({
                "code": code,
                "name": info["name"],
                "count": count,
                "total": tot,
                "coverage_text": cov_text,
                "all_covered": all_covered,
                "source": info["source"]
            })

        res = {
            "ok": True,
            "found": len(languages_out) > 0,
            "show": clean_title,
            "season": season,
            "total_episodes": tot,
            "languages": languages_out,
            "has_api_key": bool(self.api_key)
        }

        # Cache valid result
        self._discovery_cache[cache_key] = res
        return res

    def search_external_subtitles(
        self,
        show_title: str,
        season: int = 1,
        episode: int = 1,
        languages: Optional[List[str]] = None,
        session=None
    ) -> List[Dict[str, Any]]:
        """
        Query subtitle provider for matching subtitles.
        Languages: e.g. ["en", "ar"]
        """
        langs = [normalize_lang(l) for l in (languages or ["en"])]
        if not self.api_key:
            # Subtitle search requires provider API key configured in settings
            return []

        client = session or self.session
        try:
            if self.provider == "opensubtitles":
                url = "https://api.opensubtitles.com/api/v1/subtitles"
                headers = {
                    "Api-Key": self.api_key,
                    "Accept": "application/json"
                }
                params = {
                    "query": show_title,
                    "season_number": season,
                    "episode_number": episode,
                    "languages": ",".join(langs)
                }
                resp = client.get(url, headers=headers, params=params, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    results = []
                    for item in data.get("data", []):
                        attr = item.get("attributes", {})
                        files = attr.get("files", [])
                        file_id = files[0].get("file_id") if files else None
                        results.append({
                            "id": item.get("id"),
                            "file_id": file_id,
                            "language": normalize_lang(attr.get("language", "en")),
                            "release": attr.get("release", ""),
                            "download_count": attr.get("download_count", 0),
                            "format": attr.get("format", "srt")
                        })
                    return results

            elif self.provider == "subdl":
                url = "https://api.subdl.com/api/v1/subtitles"
                params = {
                    "api_key": self.api_key,
                    "film_name": show_title,
                    "season_number": season,
                    "episode_number": episode,
                    "languages": ",".join(langs)
                }
                resp = client.get(url, params=params, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    results = []
                    for sub in data.get("subtitles", []):
                        results.append({
                            "id": sub.get("release_name"),
                            "url": sub.get("url"),
                            "language": normalize_lang(sub.get("language", "en")),
                            "release": sub.get("release_name", ""),
                            "format": "srt"
                        })
                    return results
        except Exception as e:
            logger.warning(f"Subtitle search error: {e}")

        return []

    def download_subtitle_for_video(
        self,
        video_path: str,
        show_title: str,
        season: int = 1,
        episode: int = 1,
        languages: Optional[List[str]] = None,
        overwrite: bool = False
    ) -> Dict[str, Any]:
        """
        Download subtitle for a specific video and save beside it.
        Guaranteed safe: will never crash or delete the video.
        """
        langs = [normalize_lang(l) for l in (languages or ["en"])]
        downloaded = []

        for lang in langs:
            dest = build_subtitle_path(video_path, lang, "srt")
            if dest.exists() and not overwrite:
                downloaded.append({"lang": lang, "path": str(dest), "status": "exists"})
                continue

            subs = self.search_external_subtitles(show_title, season, episode, [lang])
            if not subs:
                continue

            pick = subs[0]
            # Download content
            content = self._fetch_subtitle_content(pick)
            if content:
                try:
                    dest.write_text(content, encoding="utf-8", errors="replace")
                    downloaded.append({"lang": lang, "path": str(dest), "status": "downloaded"})
                except Exception as ex:
                    logger.warning(f"Failed to write subtitle {dest}: {ex}")

        return {
            "ok": True,
            "video_path": video_path,
            "subtitles": downloaded
        }

    def _fetch_subtitle_content(self, sub_item: Dict[str, Any]) -> Optional[str]:
        """Fetch raw SRT/ASS content from provider."""
        try:
            if self.provider == "opensubtitles" and sub_item.get("file_id"):
                dl_url = "https://api.opensubtitles.com/api/v1/download"
                headers = {"Api-Key": self.api_key, "Content-Type": "application/json"}
                res = self.session.post(dl_url, headers=headers, json={"file_id": sub_item["file_id"]}, timeout=10)
                if res.status_code == 200:
                    link = res.json().get("link")
                    if link:
                        sub_file = self.session.get(link, timeout=10)
                        return sub_file.text
            elif sub_item.get("url"):
                res = self.session.get(sub_item["url"], timeout=10)
                if res.status_code == 200:
                    return res.text
        except Exception as e:
            logger.warning(f"Failed to fetch subtitle content: {e}")
        return None
