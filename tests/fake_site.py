"""A tiny fake 'Index of' site for testing (listing pages, Range downloads, optional Cloudflare-like gate)."""
import hashlib
import http.server
import threading
from urllib.parse import unquote

FILES = {}   # path -> bytes
for ep in (1, 2, 3):
    FILES[f"/tvs/Test Show/Season 1/Test.Show.S01E0{ep}.1080p.WEBRip.x265-RARBG.mp4"] = hashlib.sha256(
        str(ep).encode()).digest() * 8000                      # 256 KB
    FILES[f"/tvs/Test Show/Season 1/Test Show (2005) - S01E0{ep} - Ep {ep} [WEBDL-1080p][EAC3 2.0][x264]-L1avZh.mkv"] = \
        hashlib.sha256(b"x%d" % ep).digest() * 24000           # 768 KB
FILES["/tvs/Other Show/Season 1/Other.Show.S01E01.720p.HDTV.x264-GRP.mkv"] = b"z" * 50000


def listing(path):
    p = path if path.endswith("/") else path + "/"
    kids = {}
    for f, data in FILES.items():
        if f.startswith(p):
            rest = f[len(p):]
            seg = rest.split("/")[0]
            kids[seg + ("/" if "/" in rest else "")] = None if "/" in rest else len(data)
    if not kids and p != "/":
        return None
    rows = "".join(
        f'<tr><td><a href="{k.replace(" ", "%20")}">{k}</a> <button>\U0001F4CB</button></td>'
        f'<td>{"-" if s is None else f"{s / 1024:.0f} KB"}</td></tr>' for k, s in sorted(kids.items()))
    return f'<html><head><title>Index of {p}</title></head><body><h1>Index of {p}</h1>' \
           f'<a href="../">../ Parent Directory</a><table>{rows}</table></body></html>'


class Handler(http.server.BaseHTTPRequestHandler):
    gate = False          # Cloudflare-like: need cookie cf_clearance=ok for everything

    def log_message(self, *a):
        pass

    def _gated(self):
        return self.gate and "cf_clearance=ok" not in (self.headers.get("Cookie") or "")

    def do_GET(self):
        path = unquote(self.path.split("?")[0])
        if self._gated():
            body = (b"<html><head><title>Just a moment...</title></head><body>checking your browser"
                    b"<script>setTimeout(()=>{document.cookie='cf_clearance=ok; path=/';location.reload()},1200)"
                    b"</script></body></html>")
            self.send_response(403)
            self.send_header("cf-mitigated", "challenge")
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/bulk"):
            from urllib.parse import urlparse, parse_qs
            u = parse_qs(urlparse(self.path).query)["u"][0]
            fp = unquote(urlparse(u).path)
            data = FILES[fp]
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="x.mp4"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path in FILES:
            data = FILES[path]
            rng = self.headers.get("Range")
            start = 0
            if rng and rng.startswith("bytes="):
                start = int(rng[6:].split("-")[0] or 0)
                if start >= len(data):
                    self.send_response(416)
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:])
            return
        html = listing(path)
        if html is None:
            self.send_response(404)
            self.end_headers()
            return
        b = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def start(gate=False, port=0):
    Handler.gate = gate
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":
    import sys
    s, u = start(gate="--gate" in sys.argv, port=8765)
    print(u)
    threading.Event().wait()
