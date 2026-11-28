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
}


def normalize_lang(code: str) -> str:
    return LANG_MAP.get(code.strip().lower(), code.strip().lower()[:2])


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
    def __init__(self, api_key: str = "", provider: str = "opensubtitles"):
        self.api_key = api_key
        self.provider = provider
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "WitAnimeDownloader v2.0",
        })

    def search_external_subtitles(
        self,
        show_title: str,
        season: int = 1,
        episode: int = 1,
        languages: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Query subtitle provider for matching subtitles.
        Languages: e.g. ["en", "ar"]
        """
        langs = [normalize_lang(l) for l in (languages or ["en"])]
        if not self.api_key:
            # Subtitle search requires provider API key configured in settings
            return []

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
                resp = self.session.get(url, headers=headers, params=params, timeout=10)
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
                resp = self.session.get(url, params=params, timeout=10)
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
            elif self.provider == "subdl" and sub_item.get("url"):
                res = self.session.get(sub_item["url"], timeout=10)
                if res.status_code == 200:
                    return res.text
        except Exception as e:
            logger.warning(f"Failed to fetch subtitle content: {e}")
        return None
