"""Media helpers: create small valid test videos, hash files, validate downloads with FFprobe / FFmpeg."""
import hashlib
import json
import re
import shutil
import subprocess
import os
from pathlib import Path

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
NOWIN = 0x08000000 if os.name == "nt" else 0


def sha256(path, limit=None):
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
            if limit and n >= limit:
                break
    return h.hexdigest()


def make_video(path, seconds=2, width=320, height=180, audio=True, label="test"):
    """Create a genuinely playable clip. Returns True if real media was produced (needs ffmpeg),
    False if only a structural placeholder could be written (reported as 'unverifiable' by validate())."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if FFMPEG:
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=10:duration={seconds}"]
        if audio:
            cmd += ["-f", "lavfi", "-i", f"sine=frequency={440 + len(label) * 7}:duration={seconds}"]
        cmd += ["-c:v", "libx264" if path.suffix.lower() in (".mp4", ".mkv") else "mpeg4", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
        if audio:
            cmd += ["-c:a", "aac", "-shortest"]
        cmd += ["-metadata", f"title={label}", str(path)]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=NOWIN)
            if r.returncode == 0 and path.exists() and path.stat().st_size > 0:
                return True
        except Exception:
            pass
    # placeholder (no ffmpeg): a plausible MP4 header + filler. validate() will say it cannot be verified.
    path.write_bytes((24).to_bytes(4, "big") + b"ftypisom" + b"\0" * 12 + hashlib.sha256(label.encode()).digest() * 4000)
    return False


def probe(path):
    """FFprobe summary dict, or None when ffprobe is missing / the file cannot be parsed."""
    if not FFPROBE:
        return None
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                           capture_output=True, timeout=60, creationflags=NOWIN)
        if r.returncode != 0:
            return {"error": r.stderr.decode("utf-8", "replace")[:300]}
        j = json.loads(r.stdout or b"{}")
    except Exception as e:
        return {"error": str(e)}
    v = [s for s in j.get("streams", []) if s.get("codec_type") == "video"]
    a = [s for s in j.get("streams", []) if s.get("codec_type") == "audio"]
    fmt = j.get("format", {})
    return {
        "format": fmt.get("format_name"), "duration": float(fmt.get("duration") or 0), "size": int(fmt.get("size") or 0),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "video_streams": len(v), "audio_streams": len(a),
        "video_codec": v[0].get("codec_name") if v else None,
        "width": v[0].get("width") if v else None, "height": v[0].get("height") if v else None,
        "audio_codec": a[0].get("codec_name") if a else None,
        "audio_langs": [s.get("tags", {}).get("language", "und") for s in a],
    }


def decode_check(path, seconds=30):
    """Decode (up to `seconds` of) the file; any decoder error means it is damaged or truncated."""
    if not FFMPEG:
        return None
    try:
        r = subprocess.run([FFMPEG, "-v", "error", "-xerror", "-t", str(seconds), "-i", str(path), "-f", "null", "-"],
                           capture_output=True, timeout=180, creationflags=NOWIN)
        return r.returncode == 0 and not r.stderr.strip(), r.stderr.decode("utf-8", "replace")[:300]
    except Exception as e:
        return False, str(e)


def quality_height_ok(height, quality):
    """Is the detected height plausible for the requested label? (FHD~1080, HD~720, SD<=576 / 480)."""
    if not height:
        return None
    return {"FHD": height >= 900, "HD": 600 <= height < 1000, "SD": height <= 600}.get(quality)


def validate(path, expect_name=None, expect_size=None, expect_video=True, expect_audio=True, min_duration=0.5,
             max_duration=None, quality=None, expect_height=None):
    """Full download verification. Returns a dict:
       {'verdict': 'valid'|'invalid'|'unverified', 'checks': {name: True/False/None}, 'problems': [...], 'meta': {...}, 'sha256': ..}
    None = could not be determined (e.g. no ffprobe). 'valid' requires every determinable check to pass AND media inspection."""
    path = Path(path)
    checks, problems, meta = {}, [], {}
    checks["exists"] = path.is_file()
    if not checks["exists"]:
        return {"verdict": "invalid", "checks": checks, "problems": ["file does not exist"], "meta": {}, "sha256": ""}
    size = path.stat().st_size
    meta["size_bytes"] = size
    checks["size_gt_zero"] = size > 0
    if expect_size:
        checks["not_truncated_vs_expected_size"] = size >= expect_size * 0.999
        if not checks["not_truncated_vs_expected_size"]:
            problems.append(f"truncated: {size} < expected {expect_size}")
    if expect_name is not None:
        checks["filename_ok"] = path.name == expect_name
        if not checks["filename_ok"]:
            problems.append(f"filename {path.name!r} != expected {expect_name!r}")
    if path.name.endswith(".part"):
        checks["not_partial"] = False
        problems.append("a .part file was left behind")
    info = probe(path)
    if info is None:
        checks["format_valid"] = checks["streams_ok"] = checks["decodes"] = checks["duration_plausible"] = None
    elif "error" in info:
        checks["format_valid"] = False
        problems.append("ffprobe cannot parse the file: " + info["error"])
    else:
        meta.update(info)
        checks["format_valid"] = True
        ok = True
        if expect_video and not info["video_streams"]:
            ok = False
            problems.append("no video stream")
        if expect_audio and not info["audio_streams"]:
            ok = False
            problems.append("no audio stream")
        checks["streams_ok"] = ok
        d = info["duration"]
        checks["duration_plausible"] = d >= min_duration and (max_duration is None or d <= max_duration)
        if not checks["duration_plausible"]:
            problems.append(f"implausible duration {d:.1f}s")
        if quality:
            checks["resolution_matches_quality"] = quality_height_ok(info["height"], quality)
            if checks["resolution_matches_quality"] is False:
                problems.append(f"height {info['height']} does not match quality {quality}")
        if expect_height:
            checks["resolution_matches_selection"] = info["height"] == expect_height
            if not checks["resolution_matches_selection"]:
                problems.append(f"height {info['height']} != selected {expect_height}")
        dc = decode_check(path)
        if dc is not None:
            checks["decodes"], msg = dc
            if not checks["decodes"]:
                problems.append("decode errors: " + msg)
        else:
            checks["decodes"] = None
    determinable = [v for v in checks.values() if v is not None]
    if any(v is False for v in determinable):
        verdict = "invalid"
    elif info is None:
        verdict = "unverified"                           # no ffprobe: structure only
    else:
        verdict = "valid"
    return {"verdict": verdict, "checks": checks, "problems": problems, "meta": meta, "sha256": sha256(path)}


def episode_from_filename(name):
    m = re.search(r"S(\d{1,2})E(\d{1,4})", name, re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"E(\d{1,3}) - ", name)
    return (None, int(m.group(1))) if m else (None, None)
