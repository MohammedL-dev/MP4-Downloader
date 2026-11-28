"""Shared fixtures: mock worlds with real playable media, helpers to run the engines and parse their output."""
import io
import re
import sys
import zipfile
from pathlib import Path

from . import media, mocks
from .core import ROOT

HEIGHTS = {"FHD": (1920, 1080), "HD": (1280, 720), "SD": (640, 360)}
WIT = "witanime_dl.py"
IDX = "index_dl.py"


def add_root(run):
    """Make the application importable in-process (engines write relative paths, so callers use in_dir())."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


class in_dir:
    """chdir into a sandbox while importing / calling engine code that writes relative paths."""
    def __init__(self, path):
        self.path = str(path)

    def __enter__(self):
        import os
        self.old = os.getcwd()
        os.chdir(self.path)

    def __exit__(self, *a):
        import os
        os.chdir(self.old)


def engine_env(extra=None):
    """Environment for browser based engines: headless (the engine's own testing hook), no sandbox when root."""
    import os
    e = {"WITANIME_HEADLESS": "1"}
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        e["WITANIME_BROWSER_ARGS"] = "--no-sandbox"
    e.update(extra or {})
    return e


def clip(run, quality="HD", ext="mp4", label="clip", audio=True):
    """A real playable clip with the resolution of the quality label (cached for the whole run)."""
    key = f"clip:{quality}:{ext}:{label}:{audio}"
    if key in run.facts:
        return run.facts[key]
    w, h = HEIGHTS[quality] if isinstance(quality, str) else quality
    d = run.work / "_media"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{label}_{w}x{h}{'' if audio else '_noaudio'}.{ext}"
    real = media.make_video(f, seconds=2, width=w, height=h, audio=audio, label=label)
    run.facts[key] = (f, real)
    return f, real


def zip_of(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        for name, data in files:
            z.writestr(name, data)
    return b.getvalue()


def new_world(run):
    w = mocks.World().start()
    run.facts.setdefault("_worlds", []).append(w)
    return w


def register_show(run, w, slug, episodes=3, layout=None, host_modes=None, servers_with_files=("mediafire", "workupload", "gofile", "mp4upload", "hexload"),
                  title="Demo"):
    """Register a fake WitAnime show whose files are zips containing a real clip of the right resolution."""
    layout = layout or {"FHD": ["mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"],
                        "HD": ["mediafire", "workupload"], "SD": ["mediafire"]}
    w.add_wit_show(slug, episodes, layout, host_modes)
    for q, servers in layout.items():
        f, _ = clip(run, q, label=f"{slug}")
        data = f.read_bytes()
        for ep in range(1, episodes + 1):
            for s in servers:
                if s in servers_with_files:
                    w.add_file(f"/files/{s}/{slug}-{ep}-{q}.zip", data=zip_of([(f"{title} - E{ep:02d} [{q}].mp4", data)]))
    return w


def wit_args(w, slug, ep, servers, out, extra=()):
    return [f"{w.base}/watch/{slug}/{ep}", "--servers", servers, "--out", str(out), *extra]


def parse_results(text):
    """Summary lines of the WitAnime engine: 'EP   1  OK   detail'."""
    res = {}
    for m in re.finditer(r"^EP\s+(\d+)\s+(\S+(?: \S+)?)\s{2,}(.*)$", text, re.M):
        res[int(m.group(1))] = (m.group(2).strip(), m.group(3).strip())
    return res


def attempts(text):
    return re.findall(r"trying (\w+) / (\w+)", text)


def files_in(d):
    d = Path(d)
    return sorted(p for p in d.rglob("*") if p.is_file() and p.name not in ("report.txt", "report_111477.txt", "links.txt", "links_names.tsv", "links_manual.txt"))


def server_outcome(text, server):
    """Classify what happened for one server from engine output -> ok|dead|timeout|error|not_offered"""
    m = re.search(rf"{server}: (OK|DEAD|TIMEOUT|ERROR)|FHD/{server}: |{server}: (\w+) -", text)
    for kw in ("DEAD", "TIMEOUT", "ERROR"):
        if re.search(rf"/{server}: {kw}", text):
            return kw.lower()
    if re.search(rf"->\s*OK:.*/{server}:", text):
        return "ok"
    return "unknown"
