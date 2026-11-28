"""
profiles.py - Smart download profiles and release selection engine.

Provides:
  - Balanced (1080p target, x265 efficiency, balanced size, consistent releases)
  - Best Quality (Highest resolution, Remux/BluRay source, quality codecs)
  - Smallest Size (Smallest file meeting minimum resolution)
  - Custom preference overrides (resolution, min res, codec, container, audio language, release groups, consistency)
  - Decision explanation ("Selected: ... Reason: ...")
  - Closest alternative recommendations when preferences cannot be fully satisfied.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any
import index_core as ic

# Codec quality and efficiency ranks
SOURCE_SCORE = {
    "Remux": 100,
    "BluRay": 90,
    "WEB-DL": 80,
    "WEBRip": 70,
    "HDTV": 50,
    "DVD": 40,
    "": 30,
}

CODEC_SCORE = {
    "AV1": 95,
    "x265": 90,
    "HEVC": 90,
    "x264": 75,
    "AVC": 75,
    "": 50,
    "XviD": 30,
}


@dataclass
class UserPreferences:
    profile: str = "balanced"            # "balanced", "best", "smallest"
    target_res: int = 1080               # preferred resolution
    min_res: int = 720                   # minimum acceptable resolution
    preferred_codec: str = ""            # "x265", "x264", "AV1", or ""
    preferred_container: str = ""        # "mkv", "mp4", or ""
    preferred_audio: str = ""            # e.g. "Japanese", "English", "Arabic"
    preferred_groups: List[str] = field(default_factory=list)
    consistent: bool = True              # prefer consistent release across season


@dataclass
class EvaluationResult:
    chosen_id: str
    chosen_label: str
    reason: str
    matches_all: bool
    score: float
    alternatives: List[Dict[str, Any]]
    details: Dict[str, Any]


def evaluate_version(ver_dict: Dict[str, Any], prefs: UserPreferences, audio_info: Optional[Dict[str, Any]] = None) -> Tuple[float, List[str], List[str]]:
    """
    Score a single version based on the profile and preferences.
    Returns: (score, list_of_matching_points, list_of_missed_points)
    """
    res = ver_dict.get("resolution") or 0
    src = ver_dict.get("source") or ""
    codec = (ver_dict.get("codec") or "").upper()
    container = (ver_dict.get("container") or "").lower()
    group = (ver_dict.get("group") or "").lower()
    avg_size = ver_dict.get("avg_size") or 0
    complete = ver_dict.get("complete", True)
    
    matches = []
    misses = []
    score = 100.0

    # 1. Resolution evaluation
    if prefs.min_res and res and res < prefs.min_res:
        penalty = (prefs.min_res - res) * 0.25
        score -= (50 + penalty)
        misses.append(f"Below minimum {prefs.min_res}p (is {res}p)")
    elif res:
        matches.append(f"{res}p resolution")

    if prefs.profile == "best":
        # Highest resolution is prioritized
        score += (res / 2160.0) * 80.0
        # Source quality is heavily weighted
        src_score = SOURCE_SCORE.get(src, 30)
        score += src_score * 0.6
        matches.append(f"Source: {src or 'Standard'}")
    elif prefs.profile == "smallest":
        # Smaller size is prioritized, provided it meets min_res
        if avg_size > 0:
            # 200MB avg gets higher score than 2GB avg
            mb = avg_size / (1024 * 1024)
            size_score = max(0.0, 100.0 - (mb / 25.0))
            score += size_score
            matches.append(f"Efficient size ({ic.fmt_size(avg_size)}/ep)")
    else:
        # Balanced: 1080p target, x265 preferred
        if res == prefs.target_res:
            score += 40.0
            matches.append(f"Matches target {prefs.target_res}p")
        elif res > prefs.target_res:
            score += 25.0  # Still good, but slight penalty compared to exact target
        elif res > 0:
            score += (res / prefs.target_res) * 20.0
        
        # Balanced file size (e.g. 300MB - 1GB per episode is sweet spot for 1080p)
        if avg_size > 0:
            mb = avg_size / (1024 * 1024)
            if mb <= 1200:
                score += 25.0
                matches.append("Balanced file size")

    # 2. Codec evaluation
    if prefs.preferred_codec:
        pref_c = prefs.preferred_codec.upper()
        if pref_c in codec or (pref_c == "X265" and "HEVC" in codec) or (pref_c == "X264" and "AVC" in codec):
            score += 35.0
            matches.append(f"Preferred codec {prefs.preferred_codec}")
        else:
            score -= 15.0
            misses.append(f"Codec is {codec or 'Standard'}, preferred {prefs.preferred_codec}")
    elif prefs.profile == "balanced":
        # x265 / AV1 efficiency preference
        if "X265" in codec or "HEVC" in codec or "AV1" in codec:
            score += 25.0
            matches.append(f"Efficient codec {codec}")

    # 3. Container evaluation
    if prefs.preferred_container:
        if container == prefs.preferred_container.lower():
            score += 20.0
            matches.append(f"Container: {container.upper()}")
        else:
            score -= 10.0
            misses.append(f"Container is {container.upper() or 'other'}, wanted {prefs.preferred_container.upper()}")

    # 4. Release Group evaluation
    if prefs.preferred_groups:
        matched_group = False
        for g in prefs.preferred_groups:
            if g.lower() == group:
                score += 40.0
                matches.append(f"Preferred group '{g}'")
                matched_group = True
                break
        if not matched_group:
            score -= 10.0

    # 5. Audio Language evaluation
    if prefs.preferred_audio and audio_info:
        langs = [l.lower() for l in audio_info.get("langs", [])]
        text = (audio_info.get("text") or "").lower()
        pref_aud = prefs.preferred_audio.lower()
        if any(pref_aud in l for l in langs) or pref_aud in text:
            score += 50.0
            matches.append(f"Audio language: {prefs.preferred_audio}")
        elif audio_info.get("state") == "known":
            score -= 30.0
            misses.append(f"Audio is {audio_info.get('text')}, wanted {prefs.preferred_audio}")

    # 6. Season completeness bonus
    if complete:
        score += 30.0
        matches.append("Complete season coverage")
    else:
        score -= 25.0
        misses.append("Missing some episodes")

    return score, matches, misses


def select_best_version(versions: List[Dict[str, Any]], prefs: UserPreferences, audio_map: Optional[Dict[str, Any]] = None) -> Optional[EvaluationResult]:
    """
    Select the release version that best fits the profile and user preferences,
    generating full explanation and ranking alternative options.
    """
    if not versions:
        return None

    scored = []
    for v in versions:
        vid = v.get("id")
        aud = (audio_map or {}).get(vid)
        score, matches, misses = evaluate_version(v, prefs, aud)
        scored.append((score, v, matches, misses))

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_v, best_matches, best_misses = scored[0]

    # Format chosen label
    parts = []
    if best_v.get("resolution"):
        parts.append(f"{best_v['resolution']}p")
    if best_v.get("source"):
        parts.append(best_v["source"])
    if best_v.get("codec"):
        parts.append(best_v["codec"])
    if best_v.get("container"):
        parts.append(best_v["container"].upper())
    if best_v.get("group"):
        parts.append(f"[{best_v['group']}]")
    label = " ".join(parts) or "Default Version"

    # Build human-readable explanation
    profile_title = {
        "balanced": "Balanced",
        "best": "Best Quality",
        "smallest": "Smallest Size"
    }.get(prefs.profile, "Custom")

    matches_all = len(best_misses) == 0
    if matches_all:
        reason = f"Matches your {profile_title} profile: " + ", ".join(best_matches[:4]) + "."
    else:
        reason = f"Best match for {profile_title} profile (" + ", ".join(best_matches[:3]) + "). Note: " + ", ".join(best_misses) + "."

    # Format alternatives (top 3 next versions)
    alts = []
    for score, alt_v, alt_matches, alt_misses in scored[1:4]:
        alt_parts = []
        if alt_v.get("resolution"):
            alt_parts.append(f"{alt_v['resolution']}p")
        if alt_v.get("source"):
            alt_parts.append(alt_v["source"])
        if alt_v.get("codec"):
            alt_parts.append(alt_v["codec"])
        if alt_v.get("group"):
            alt_parts.append(f"[{alt_v['group']}]")
        alt_label = " ".join(alt_parts)

        # Distinguish why someone might pick this alternative
        comp = []
        if alt_v.get("avg_size") and best_v.get("avg_size"):
            diff_pct = int(((alt_v["avg_size"] - best_v["avg_size"]) / best_v["avg_size"]) * 100)
            if diff_pct < -5:
                comp.append(f"{abs(diff_pct)}% smaller")
            elif diff_pct > 5:
                comp.append(f"{diff_pct}% larger")
        if alt_v.get("resolution") != best_v.get("resolution") and alt_v.get("resolution"):
            comp.append(f"{alt_v['resolution']}p")
        if alt_v.get("source") != best_v.get("source") and alt_v.get("source"):
            comp.append(alt_v["source"])

        alt_reason = "Alternative: " + (", ".join(comp) if comp else "Different release")
        alts.append({
            "id": alt_v.get("id"),
            "label": alt_label,
            "reason": alt_reason,
            "avg_size": alt_v.get("avg_size"),
            "avg_text": alt_v.get("avg_text", ""),
            "complete": alt_v.get("complete", True),
        })

    return EvaluationResult(
        chosen_id=best_v.get("id"),
        chosen_label=label,
        reason=reason,
        matches_all=matches_all,
        score=best_score,
        alternatives=alts,
        details={
            "matches": best_matches,
            "misses": best_misses,
            "avg_size": best_v.get("avg_size"),
            "avg_text": best_v.get("avg_text", ""),
        }
    )
