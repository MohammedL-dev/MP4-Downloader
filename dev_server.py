#!/usr/bin/env python3
"""
dev_server.py - runs the SAME front-end and the SAME Api class in an ordinary browser, for development and
automated UI tests (no pywebview needed).   python dev_server.py [port]
Only folder-picking differs: a dev page cannot open the Windows folder dialog, so it asks you to type a path.
"""
import inspect
import sys
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

import app_backend

UI = Path(__file__).resolve().parent / "ui"
app = Flask(__name__, static_folder=None)
api = app_backend.Api()

SHIM = """
window.__DEV__ = true;
window.pywebview = { api: new Proxy({}, { get: (_, name) => (...args) =>
  fetch('/rpc/' + name, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(args)})
    .then(r => r.json()) }) };
window.addEventListener('DOMContentLoaded', () => setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 0));
"""


@app.get("/")
def index():
    html = (UI / "index.html").read_text(encoding="utf-8").replace("</head>", '<script src="/dev-shim.js"></script></head>')
    return html, 200, {"Content-Type": "text/html; charset=utf-8"}


@app.get("/dev-shim.js")
def shim():
    return SHIM, 200, {"Content-Type": "application/javascript"}


@app.get("/logo-pack/<path:p>")
def logo_files(p):
    return send_from_directory(UI.parent / "logo-pack", p)


@app.get("/<path:p>")
def static_files(p):
    return send_from_directory(UI, p)


@app.post("/rpc/<name>")
def rpc(name):
    fn = getattr(api, name, None)
    if name.startswith("_") or not callable(fn) or name == "shutdown":
        return jsonify({"ok": False, "error": "unknown method"}), 404
    args = request.get_json(silent=True) or []
    return jsonify(fn(*args))


if __name__ == "__main__":
    app.run("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 5173, threaded=True)
