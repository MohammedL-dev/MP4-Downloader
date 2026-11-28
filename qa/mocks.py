"""Local mock servers (SIMULATED tests only): a fake WitAnime episode site, fake file hosts for every
supported server, and a fake 'Index of' 111477 site, all with fault injection. They run on 127.0.0.1."""
import hashlib
import http.server
import socketserver
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse

SERVERS = ["mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"]


def pattern(seed, size):
    block = hashlib.sha256(seed.encode()).digest() * 512            # 16 KiB
    reps = size // len(block) + 1
    return (block * reps)[:size]


class Blob:
    def __init__(self, data=None, seed=None, size=0):
        self.data, self.seed, self.size = data, seed, (len(data) if data is not None else size)

    def read(self, a, b):
        if self.data is not None:
            return self.data[a:b]
        return pattern(self.seed, self.size)[a:b]


class World(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.files = {}              # url path -> Blob
        self.faults = {}             # url path -> dict(mode=..., times=n)
        self.hits = {}               # url path -> count of requests of ANY method (HEAD probes included)
        self.methods = {}            # url path -> {"GET": n, "HEAD": n}
        self.body_bytes = {}         # url path -> media body bytes actually written to a client (HEAD never adds to this)
        self.wit = {}                # slug -> dict(episodes=int, layout={quality: [server,...]}, hosts={server: mode})
        self.index_tree = {}         # directory path ("/tvs/Show/Season 1/") -> list of (name, is_dir, size)
        self.page_delay = {}         # url prefix -> seconds
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.shutdown()
        self.server_close()

    # ---- configuration helpers
    def add_file(self, path, data=None, seed=None, size=0):
        self.files[path] = Blob(data, seed, size)

    def fault(self, path, mode, times=1, **kw):
        """modes: drop (cut the connection halfway), status403/404/500, html (web page instead of file), empty, slow, timeout"""
        self.faults[path] = dict(mode=mode, times=times, **kw)

    def add_wit_show(self, slug, episodes, layout, host_modes=None, file_for=None):
        """layout: {'FHD': ['mediafire', 'workupload'], 'HD': [...]}. host_modes: {server: 'ok'|'dead'|'deadtext'|'slow'|'missing'}"""
        self.wit[slug] = dict(episodes=episodes, layout=layout, hosts=host_modes or {}, file_for=file_for)

    def add_index_dir(self, path, entries):
        self.index_tree[path if path.endswith("/") else path + "/"] = entries


def _page(title, body, head=""):
    return f"<!doctype html><html><head><meta charset=utf-8><title>{title}</title>{head}</head><body>{body}</body></html>".encode()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---- plumbing
    def send_bytes(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = lambda self: self.do_GET()                                       # noqa

    def do_GET(self):
        w = self.server
        u = urlparse(self.path)
        path = unquote(u.path)
        with w.lock:
            w.hits[path] = w.hits.get(path, 0) + 1
            m = w.methods.setdefault(path, {})
            m[self.command] = m.get(self.command, 0) + 1
        for prefix, d in list(w.page_delay.items()):
            if path.startswith(prefix):
                time.sleep(d)
        f = w.faults.get(path)
        if f and f["mode"] in ("status403", "status404", "status500", "html", "empty", "timeout", "ban") and f["times"] != 0:
            if f["times"] > 0:
                f["times"] -= 1
            m = f["mode"]
            if m == "ban":
                return self.send_bytes(403, _page("Error 1015", "<h1>Error 1015</h1>You are being rate limited"))
            if m == "timeout":
                time.sleep(f.get("seconds", 30))
                return
            if m.startswith("status"):
                return self.send_bytes(int(m[6:]), _page("error", f"<h1>{m[6:]}</h1>"))
            if m == "html":
                return self.send_bytes(200, _page("Oops", "<h1>This is a web page, not the file</h1>"))
            if m == "empty":
                return self.send_bytes(200, b"", "video/mp4")
        if path.startswith("/watch/"):
            return self.wit_page(path)
        for srv in SERVERS:
            if path.startswith(f"/{srv}/"):
                return self.host_page(srv, path, u)
        if path.startswith("/files/") or path in w.files:
            return self.serve_file(path, f)
        if path.startswith("/bulk"):
            target = unquote(urlparse(parse_qs(u.query)["u"][0]).path)
            return self.serve_file(target, w.faults.get(target))
        if path in w.index_tree:
            return self.index_page(path)
        if path == "/":
            links = "".join(f'<a href="{self.server.base}/watch/{k}/1">{k}</a> ' for k in self.server.wit)
            return self.send_bytes(200, _page("mock", f"<h1>mock root</h1>{links}"))
        return self.send_bytes(404, _page("404", "<h1>404 not found</h1>"))

    # ---- WitAnime episode page (selectors copied from witanime_dl.py)
    def wit_page(self, path):
        w = self.server
        parts = path.strip("/").split("/")
        if len(parts) != 3 or parts[1] not in w.wit or not parts[2].isdigit():
            return self.send_bytes(404, _page("404", "404"))
        slug, ep = parts[1], int(parts[2])
        cfg = w.wit[slug]
        if ep < 1 or ep > cfg["episodes"]:
            return self.send_bytes(404, _page("404", "<h1>404 Not found</h1>"))
        cards = ""
        for q, servers in cfg["layout"].items():
            btns = "".join(
                f'<button onclick="window.open(\'/{s}/{slug}-{ep}-{q}\', \'_blank\')"><span>{s.capitalize()}</span></button>'
                for s in servers)
            cards += (f'<div class="overflow-hidden rounded-xl"><button aria-expanded="false" '
                      f'onclick="var d=this.nextElementSibling;var o=d.style.display!==\'none\';d.style.display=o?\'none\':\'flex\';'
                      f'this.setAttribute(\'aria-expanded\',!o)"><p class="font-medium">{q}</p></button>'
                      f'<div class="flex-wrap" style="display:none">{btns}</div></div>')
        nav = "".join(f'<a href="{w.base}/watch/{slug}/{n}">Episode {n}</a> ' for n in range(1, cfg["episodes"] + 1))
        return self.send_bytes(200, _page(f"{slug} episode {ep}", f"<h1>{slug} - {ep}</h1><nav>{nav}</nav>{cards}"))

    # ---- file hosts
    def host_page(self, srv, path, u):
        w = self.server
        rest = path[len(srv) + 2:]
        slug_ep_q = rest.split("/")[-1]
        m = slug_ep_q.rsplit("-", 2)
        slug = m[0] if len(m) == 3 else ""
        cfg = w.wit.get(slug, {})
        mode = (cfg.get("hosts") or {}).get(srv, "ok")
        if rest.startswith("error.php"):
            return self.send_bytes(200, _page("Error", "<h1>Invalid or deleted file</h1>"))
        if mode == "dead":
            if srv == "mediafire":
                self.send_response(302)
                self.send_header("Location", "/mediafire/error.php?dkey=x")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self.send_bytes(200, _page("File not found", "<h1>The file was removed - file not found</h1>"))
        if mode == "deadtext":
            return self.send_bytes(200, _page("Gone", "<h1>This file has been deleted</h1>"))
        if mode == "missing":
            return self.send_bytes(404, _page("404", "404"))
        delay = ""
        if mode == "slow":
            delay = f'<script>var __x=document.getElementById("slot");</script>'
        fname = (cfg.get("file_for") or (lambda s, k: f"{k}.zip"))(srv, slug_ep_q)
        furl = f"/files/{srv}/{quote(fname)}"
        if rest.startswith("start/") or rest.startswith("dl/") or rest.startswith("f/"):
            return self.serve_file(f"/files/{srv}/{fname}", w.faults.get(f"/files/{srv}/{fname}"), attach=True)
        if srv == "mediafire":
            btn = f'<a id="downloadButton" href="{w.base}{furl}">Download (30MB)</a>'
        elif srv == "workupload":
            btn = f'<a class="btn-prio" href="/workupload/start/{slug_ep_q}" style="display:inline-block;padding:20px">Download</a>'
        elif srv == "gofile":
            btn = (f'<button data-action="download" style="padding:20px" '
                   f'onclick="location.href=\'/gofile/dl/{slug_ep_q}\'">Download</button>')
        elif srv in ("mp4upload", "hexload"):
            btn = f'<a href="/{srv}/f/{slug_ep_q}" style="display:inline-block;padding:20px">Download</a>'
        else:                                            # wahmi: only the page is needed for --links-only
            btn = '<button class="download-counter"><span class="counter-number">60</span></button>'
        if mode == "slow":
            btn = f'<div id="slot"></div><script>setTimeout(()=>{{document.getElementById("slot").innerHTML=`{btn}`}}, 15000)</script>'
        return self.send_bytes(200, _page(f"{srv} file", f"<h1>{srv}</h1>{btn}"))

    def _count_body(self, path, n):
        with self.server.lock:
            self.server.body_bytes[path] = self.server.body_bytes.get(path, 0) + n

    def serve_file(self, path, fault, attach=False):
        w = self.server
        blob = w.files.get(path)
        if blob is None:
            return self.send_bytes(404, _page("404", "<h1>File not found</h1>"))
        size = blob.size
        a, b = 0, size
        rng = self.headers.get("Range")
        code = 200
        if rng and rng.startswith("bytes="):
            s, _, e = rng[6:].partition("-")
            a = int(s or 0)
            b = int(e) + 1 if e else size
            if a >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        name = path.rsplit("/", 1)[-1]
        self.send_response(code)
        self.send_header("Content-Type", "application/zip" if name.endswith(".zip") else "video/mp4")
        self.send_header("Content-Length", str(b - a))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {a}-{b - 1}/{size}")
        if attach or w.faults.get("__attach__"):
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        if self.command == "HEAD":
            return
        data = blob.read(a, b)
        f = fault
        drop = f and f["mode"] == "drop" and f["times"] != 0 and a == 0
        try:
            if drop:
                if f["times"] > 0:
                    f["times"] -= 1
                self.wfile.write(data[:max(1, len(data) // 2)])
                self._count_body(path, max(1, len(data) // 2))
                self.wfile.flush()
                self.close_connection = True
                self.connection.close()
                return
            if f and f["mode"] == "slow":
                for i in range(0, len(data), 65536):
                    self.wfile.write(data[i:i + 65536])
                    self._count_body(path, len(data[i:i + 65536]))
                    time.sleep(f.get("delay", 0.05))
            else:
                self.wfile.write(data)
                self._count_body(path, len(data))
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---- 'Index of' pages for 111477
    def index_page(self, path):
        rows = ""
        for name, is_dir, size in self.server.index_tree[path]:
            href = quote(name) + ("/" if is_dir else "")
            sz = "-" if is_dir else f"{size / 1048576:.2f} MB" if size >= 1048576 else f"{size / 1024:.2f} KB"
            rows += f'<tr><td><a href="{href}">{name}{"/" if is_dir else ""}</a></td><td>{sz}</td></tr>'
        return self.send_bytes(200, _page(f"Index of {path}", f"<h1>Index of {path}</h1><a href=\"../\">../</a><table>{rows}</table>"))
