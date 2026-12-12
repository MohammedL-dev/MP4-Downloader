#!/usr/bin/env python3
"""
WitAnime Downloader - simple window (no terminal needed).
It runs witanime_dl.py in the background and shows its messages here.
"""
import codecs
import ctypes
import importlib.util
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
from app_data import mark_startup_ready
SCRIPT = APP_DIR / "witanime_dl.py"
SCRIPT_INDEX = APP_DIR / "index_dl.py"
SETTINGS = Path(os.environ.get("WITDL_SETTINGS") or (APP_DIR / "settings.json"))
IS_WIN = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
if IS_WIN:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WitAnime.Downloader")
    except Exception:
        pass

URL_RE = re.compile(r"https?://[^/\s]+/watch/([^/?#\s]+)/(\d+)")


class LineFeeder:
    """
    Turns the raw output of the downloader into:
      - finished lines (go to the log)
      - 'progress' updates, the lines rewritten with a carriage return (go to the status bar)
    """

    def __init__(self, on_line, on_progress):
        self.line = ""
        self.cr = False  # a '\r' was just seen; is it the start of '\r\n' (Windows newline)?
        self.on_line = on_line
        self.on_progress = on_progress

    def _newline(self):
        if self.line.strip():
            self.on_line(self.line.rstrip())
        self.line = ""

    def feed(self, text):
        for ch in text:
            if self.cr:
                self.cr = False
                if ch == "\n":          # '\r\n' = normal Windows line ending
                    self._newline()
                    continue
                if self.line.strip():    # lone '\r' = progress line being rewritten
                    self.on_progress(self.line.strip())
                self.line = ""
            if ch == "\r":
                self.cr = True
            elif ch == "\n":
                self._newline()
            else:
                self.line += ch


def build_command(python_exe, url, start, end, quality, servers, out_dir,
                  allow_lower, links_only, detailed, browser="auto",
                  unzip=True, keep_zip=False, show_browser=False, parallel=3,
                  episodes=None):
    cmd = [python_exe, "-u", str(SCRIPT), url,
           "--quality", quality, "--servers", servers, "--out", str(out_dir),
           "--browser", browser, "--parallel", str(parallel)]
    if start:
        cmd += ["--start", str(start)]
    if end:
        cmd += ["--end", str(end)]
    if episodes:
        cmd += ["--episodes", ",".join(str(e) for e in episodes)]
    if allow_lower:
        cmd.append("--allow-lower")
    if links_only:
        cmd.append("--links-only")
    if detailed:
        cmd.append("--detailed-log")
    if not unzip:
        cmd.append("--no-unzip")
    if keep_zip:
        cmd.append("--keep-zip")
    if show_browser:
        cmd.append("--show-browser")
    return cmd


def console_python():
    """pythonw.exe has no output pipes; use python.exe for the background job."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


def kill_tree(proc):
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           creationflags=NO_WINDOW, capture_output=True)
        else:
            proc.terminate()
    except Exception:
        pass


LOCK_PORT = 47653


def single_instance():
    """Returns a socket that must be kept alive, or None if another copy is already open."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(1)
        return sock
    except OSError:
        return None


# (key, label, ticked by default)
HOSTS = [("mediafire", "Mediafire", True), ("workupload", "Workupload", True),
         ("gofile", "Gofile", True), ("wahmi", "Wahmi (60 s wait)", True),
         ("mp4upload", "Mp4upload (experimental)", False), ("hexload", "Hexload (experimental)", False)]
ORDERS = [("Mediafire, Workupload, Gofile, Wahmi", ["mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"]),
          ("Workupload first", ["workupload", "mediafire", "gofile", "wahmi", "mp4upload", "hexload"]),
          ("Gofile first", ["gofile", "mediafire", "workupload", "wahmi", "mp4upload", "hexload"]),
          ("Wahmi first", ["wahmi", "mediafire", "workupload", "gofile", "mp4upload", "hexload"])]

BROWSER_CHOICES = [("Automatic (recommended)", "auto"), ("Brave", "brave"),
                   ("Microsoft Edge", "msedge"), ("Google Chrome", "chrome")]


def main():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    lock = single_instance()
    if lock is None:
        root.withdraw()
        messagebox.showinfo("Already open",
                            "WitAnime Downloader is already open.\nLook for its window in the taskbar.")
        return
    root._lock = lock  # keep the socket alive for as long as the window exists
    root.title("WitAnime Downloader")
    if IS_WIN:
        try:
            root.iconbitmap(default=str(APP_DIR / "ui" / "icon-window.ico"))
        except Exception:
            pass
    root.geometry("820x880")
    root.minsize(720, 700)

    # ---- saved settings ------------------------------------------------------
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        saved = {}

    default_dir = str(Path.home() / "Downloads" / "WitAnime")

    url_var = tk.StringVar(value=saved.get("url", ""))
    start_var = tk.StringVar(value=saved.get("start", ""))
    end_var = tk.StringVar(value=saved.get("end", ""))
    quality_var = tk.StringVar(value=saved.get("quality", "FHD"))
    saved_checks = saved.get("server_checks", {})
    host_vars = {k: tk.BooleanVar(value=saved_checks.get(k, default)) for k, _, default in HOSTS}
    order_labels = [l for l, _ in ORDERS]
    order_var = tk.StringVar(value=saved.get("server_order", order_labels[0])
                             if saved.get("server_order") in order_labels else order_labels[0])
    parallel_var = tk.StringVar(value=str(saved.get("parallel", 3)))
    lower_var = tk.BooleanVar(value=saved.get("allow_lower", False))
    links_var = tk.BooleanVar(value=saved.get("links_only", False))
    detail_var = tk.BooleanVar(value=saved.get("detailed", False))
    dir_var = tk.StringVar(value=saved.get("dir", default_dir))
    unzip_var = tk.BooleanVar(value=saved.get("unzip", True))
    keepzip_var = tk.BooleanVar(value=saved.get("keep_zip", False))
    showbrowser_var = tk.BooleanVar(value=saved.get("show_browser", False))
    browser_labels = [l for l, _ in BROWSER_CHOICES]
    saved_browser = next((l for l, k in BROWSER_CHOICES if k == saved.get("browser", "auto")), browser_labels[0])
    browser_var = tk.StringVar(value=saved_browser)
    status_var = tk.StringVar(value="Ready.")

    pad = {"padx": 10, "pady": 4}
    frm = ttk.Frame(root, padding=10)
    frm.pack(fill="both", expand=True)

    # ---- form ----------------------------------------------------------------
    ttk.Label(frm, text="Paste the link of ANY episode of the anime:",
              font=("Segoe UI", 10, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", **pad)
    ttk.Entry(frm, textvariable=url_var).grid(row=1, column=0, columnspan=4, sticky="we", **pad)
    ttk.Label(frm, text="Example: https://witanime.site/watch/chii-fuyo/1",
              foreground="#777").grid(row=2, column=0, columnspan=4, sticky="w", padx=10)

    ttk.Label(frm, text="Choose episodes:", font=("Segoe UI", 10, "bold")).grid(
        row=3, column=0, columnspan=4, sticky="w", **pad)
    ttk.Label(frm, text="From episode").grid(row=4, column=0, sticky="e", **pad)
    ttk.Entry(frm, textvariable=start_var, width=8).grid(row=4, column=1, sticky="w", **pad)
    ttk.Label(frm, text="To episode").grid(row=4, column=2, sticky="e", **pad)
    ttk.Entry(frm, textvariable=end_var, width=8).grid(row=4, column=3, sticky="w", **pad)
    ttk.Label(frm, text="(leave both empty = from the link's episode to the last one)",
              foreground="#777").grid(row=5, column=0, columnspan=4, sticky="w", padx=10)

    ttk.Label(frm, text="Quality and server", font=("Segoe UI", 10, "bold")).grid(
        row=6, column=0, columnspan=4, sticky="w", **pad)
    ttk.Label(frm, text="Quality").grid(row=7, column=0, sticky="e", **pad)
    ttk.Combobox(frm, textvariable=quality_var, values=["FHD", "HD", "SD"],
                 state="readonly", width=8).grid(row=7, column=1, sticky="w", **pad)
    ttk.Checkbutton(frm, text="If it fails, try a lower quality",
                    variable=lower_var).grid(row=7, column=2, columnspan=2, sticky="w", **pad)

    ttk.Label(frm, text="Servers").grid(row=8, column=0, sticky="ne", **pad)
    sv = ttk.Frame(frm)
    sv.grid(row=8, column=1, columnspan=3, sticky="w", padx=10)
    for i, (k, label, _) in enumerate(HOSTS):
        ttk.Checkbutton(sv, text=label, variable=host_vars[k]).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 18))
    ttk.Label(frm, text="Try them in this order").grid(row=9, column=0, sticky="e", **pad)
    ttk.Combobox(frm, textvariable=order_var, values=order_labels, state="readonly",
                 width=38).grid(row=9, column=1, columnspan=3, sticky="w", **pad)
    ttk.Label(frm, text="Wahmi: episodes at once").grid(row=10, column=0, sticky="e", **pad)
    ttk.Spinbox(frm, textvariable=parallel_var, from_=1, to=8, width=5).grid(row=10, column=1, sticky="w", **pad)
    ttk.Label(frm, text="(Wahmi waits 60 s - other episodes count down meanwhile)",
              foreground="#777").grid(row=10, column=2, columnspan=2, sticky="w")

    ttk.Label(frm, text="Browser to use").grid(row=11, column=0, sticky="e", **pad)
    ttk.Combobox(frm, textvariable=browser_var, values=browser_labels, state="readonly",
                 width=24).grid(row=11, column=1, columnspan=2, sticky="w", **pad)
    ttk.Label(frm, text="(its own browser window - 'Automatic' is fine)",
              foreground="#777").grid(row=11, column=3, sticky="w")

    ttk.Label(frm, text="4. Where to save the files?", font=("Segoe UI", 10, "bold")).grid(
        row=12, column=0, columnspan=4, sticky="w", **pad)
    ttk.Entry(frm, textvariable=dir_var).grid(row=13, column=0, columnspan=3, sticky="we", **pad)

    def browse():
        d = filedialog.askdirectory(initialdir=dir_var.get() or str(Path.home()))
        if d:
            dir_var.set(d)

    ttk.Button(frm, text="Browse...", command=browse).grid(row=13, column=3, sticky="we", **pad)

    ttk.Checkbutton(frm, text="Unzip each episode automatically, right after it finishes downloading",
                    variable=unzip_var).grid(row=14, column=0, columnspan=4, sticky="w", **pad)
    ttk.Checkbutton(frm, text="Keep the .zip file after unzipping (uses double the disk space)",
                    variable=keepzip_var).grid(row=15, column=0, columnspan=4, sticky="w", padx=34)

    # ---- second source: Index sites (a.111477.xyz) ---------------------------------------------
    import gui_index
    import index_core
    SOURCES = [("WitAnime (anime, Arabic site)", "wit"), ("111477 (series & movies, many versions)", "idx")]
    source_var = tk.StringVar(value=next((l for l, k in SOURCES if k == saved.get("source", "wit")), SOURCES[0][0]))
    default_dir_idx = str(Path.home() / "Downloads" / "Series")
    dirs = {"wit": saved.get("dir", default_dir), "idx": saved.get("dir_idx", default_dir_idx)}
    cur_source = {"k": "wit"}
    top = ttk.Frame(root)
    top.pack(before=frm, fill="x", padx=14, pady=(10, 0))
    ttk.Label(top, text="Download from:", font=("Segoe UI", 10, "bold")).pack(side="left")
    ttk.Combobox(top, textvariable=source_var, values=[l for l, _ in SOURCES], state="readonly",
                 width=40).pack(side="left", padx=8)
    wit_widgets = [w for r in list(range(0, 12)) + [14, 15] for w in frm.grid_slaves(row=r)]

    ttk.Checkbutton(frm, text="Only collect download links (do not download) - for Free Download Manager",
                    variable=links_var).grid(row=16, column=0, columnspan=4, sticky="w", **pad)
    ttk.Checkbutton(frm, text="Detailed log (only turn on if something goes wrong)",
                    variable=detail_var).grid(row=17, column=0, columnspan=4, sticky="w", padx=10)
    ttk.Checkbutton(frm, text="Keep the browser window visible all the time (only for troubleshooting)",
                    variable=showbrowser_var).grid(row=18, column=0, columnspan=4, sticky="w", padx=10)

    btns = ttk.Frame(frm)
    btns.grid(row=19, column=0, columnspan=4, sticky="we", pady=8)
    start_btn = ttk.Button(btns, text="Start")
    stop_btn = ttk.Button(btns, text="Stop", state="disabled")
    open_btn = ttk.Button(btns, text="Open folder")
    toggle_btn = ttk.Button(btns, text="Show / hide browser window", state="disabled")
    start_btn.pack(side="left", padx=10)
    stop_btn.pack(side="left", padx=4)
    open_btn.pack(side="left", padx=4)
    toggle_btn.pack(side="left", padx=4)

    ttk.Label(frm, text="The browser works hidden in the background. If a 'robot check' appears, its window "
                        "opens by itself - solve it there and it hides again.",
              foreground="#b45309").grid(row=20, column=0, columnspan=4, sticky="w", padx=10)

    ttk.Label(frm, textvariable=status_var, foreground="#1d4ed8").grid(
        row=21, column=0, columnspan=4, sticky="w", padx=10, pady=(6, 0))

    logf = ttk.Frame(frm)
    logf.grid(row=22, column=0, columnspan=4, sticky="nsew", padx=10, pady=6)
    text = tk.Text(logf, height=12, wrap="word", state="disabled", font=("Consolas", 9))
    sb = ttk.Scrollbar(logf, command=text.yview)
    text.configure(yscrollcommand=sb.set)
    text.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    text.tag_configure("good", foreground="#15803d")
    text.tag_configure("bad", foreground="#b91c1c")
    text.tag_configure("head", font=("Consolas", 9, "bold"))
    text.tag_configure("warn", foreground="#b45309")

    frm.columnconfigure(1, weight=1)
    frm.columnconfigure(3, weight=1)
    frm.rowconfigure(22, weight=1)

    # ---- logging helpers -----------------------------------------------------
    def append(line):
        tag = ()
        if "-> OK" in line or "already downloaded" in line or "All episodes done" in line:
            tag = ("good",)
        elif "->" in line and any(k in line for k in ("FAILED", "DEAD", "NOT AVAILABLE", "NOT FOUND", "ERROR", "STOPPED")):
            tag = ("bad",)
        elif line.startswith("[EP") and any(k in line for k in ("TIMEOUT", "DEAD", "ERROR")):
            tag = ("warn",)
        elif line.startswith("[EP"):
            tag = ("head",)
        elif "robot check" in line.lower() or "opened for you" in line or line.strip().startswith("[browser window"):
            tag = ("warn",)
        elif "need attention" in line or line.startswith(("UNEXPECTED ERROR", "Could not", "No internet",
                                                           "Cannot save", "The link must")):
            tag = ("bad",)
        text.configure(state="normal")
        text.insert("end", line + "\n", tag)
        text.see("end")
        text.configure(state="disabled")

    def on_line(line):
        state["tail"] = (state["tail"] + [line.strip()])[-6:]
        append(line)
        if "robot check" in line.lower() and "needs you" in line.lower() or "opened for you" in line:
            status_var.set("A robot check needs you - solve it in the browser window that opened.")
            try:
                root.bell()
            except Exception:
                pass

    feeder = LineFeeder(on_line, lambda s: status_var.set(s))

    state = {"proc": None, "out": None, "stopping": False, "tail": []}
    q = queue.Queue()

    def reader(proc):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                q.put(dec.decode(chunk))
        except Exception as e:
            q.put(f"\n[reader error] {e}\n")
        q.put(None)

    def poll():
        try:
            while True:
                item = q.get_nowait()
                if item is None:
                    finished()
                    break
                feeder.feed(item)
        except queue.Empty:
            pass
        root.after(100, poll)

    def set_running(running):
        start_btn.configure(state="disabled" if running else "normal")
        stop_btn.configure(state="normal" if running else "disabled")
        toggle_btn.configure(state="normal" if running else "disabled")

    def finished():
        proc = state["proc"]
        code = proc.wait() if proc else 0
        state["proc"] = None
        set_running(False)
        status_var.set("Finished." if code == 0 else f"Stopped (exit code {code}).")
        append("-" * 50)
        if code != 0 and not state["stopping"]:
            tail = [l for l in state["tail"] if l and not l.startswith(("=", "-"))]
            reason = tail[-1] if tail else "Unknown problem."
            messagebox.showwarning(
                "It stopped before finishing",
                reason + "\n\nIf this keeps happening, tick 'Detailed log', run it again, and send the "
                "'debug' folder (inside the anime's download folder) to the person who gave you this program.")
        state["stopping"] = False

    # ---- helper runs (find / list) for the 111477 panel ------------------------------------------
    hq = queue.Queue()
    hstate = {"proc": None, "done": None}

    def run_helper(args, on_done):
        if hstate["proc"] or state["proc"]:
            messagebox.showinfo("Busy", "Please wait until the current job has finished.")
            on_done(-1)
            return
        missing = [n for n in ("playwright", "requests") if importlib.util.find_spec(n) is None]
        if missing or not SCRIPT_INDEX.exists():
            messagebox.showerror("Setup not finished", "Some parts are missing (" + ", ".join(missing or [SCRIPT_INDEX.name])
                                 + ").\nStart the program with 'Start WitAnime Downloader.bat' "
                                 "(or run 'Repair setup.bat').")
            on_done(-1)
            return
        cmd = [console_python(), "-u", str(SCRIPT_INDEX)] + args + [
            "--browser", dict(BROWSER_CHOICES).get(browser_var.get(), "auto")]
        if showbrowser_var.get():
            cmd.append("--show-browser")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PLAYWRIGHT_BROWSERS_PATH=str(APP_DIR / "browsers"))
        try:
            proc = subprocess.Popen(cmd, cwd=str(APP_DIR), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        except Exception as e:
            messagebox.showerror("Cannot start", str(e))
            on_done(-1)
            return
        hstate["proc"], hstate["done"] = proc, on_done
        start_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        toggle_btn.configure(state="normal")

        def rd():
            dec = codecs.getincrementaldecoder("utf-8")("replace")
            try:
                while True:
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    hq.put(dec.decode(chunk))
            except Exception as e:
                hq.put(f"\n[reader error] {e}\n")
            hq.put(None)

        threading.Thread(target=rd, daemon=True).start()

    def poll_helper():
        try:
            while True:
                item = hq.get_nowait()
                if item is None:
                    proc, done = hstate["proc"], hstate["done"]
                    code = proc.wait() if proc else -1
                    hstate["proc"] = hstate["done"] = None
                    set_running(False)
                    if done:
                        done(code)
                    break
                feeder.feed(item)
        except queue.Empty:
            pass
        root.after(100, poll_helper)

    idx = gui_index.IndexPanel(frm, root, tk, ttk, messagebox, run_helper, lambda t: status_var.set(t), saved)
    idx.frame.grid(row=0, column=0, columnspan=4, rowspan=12, sticky="nsew")
    idx.frame.grid_remove()

    def show_source(*_):
        prev = cur_source["k"]
        dirs[prev] = dir_var.get()
        k = dict(SOURCES).get(source_var.get(), "wit")
        cur_source["k"] = k
        dir_var.set(dirs[k])
        if k == "idx":
            for w in wit_widgets:
                w.grid_remove()
            idx.frame.grid()
            frm.rowconfigure(0, weight=0)
            frm.rowconfigure(22, weight=1, minsize=130)
            try:
                root.minsize(780, 860)
                if root.winfo_height() < 860:
                    root.geometry(f"{max(root.winfo_width(), 820)}x900")
            except Exception:
                pass
        else:
            idx.frame.grid_remove()
            for w in wit_widgets:
                w.grid()
            frm.rowconfigure(0, weight=0)
            frm.rowconfigure(22, weight=1, minsize=0)
            root.minsize(720, 700)

    source_var.trace_add("write", show_source)

    def save_settings():
        try:
            dirs[cur_source["k"]] = dir_var.get()
            SETTINGS.write_text(json.dumps({**idx.settings(), "minimum_free_disk_space_mb": saved.get("minimum_free_disk_space_mb", 300),
                "source": cur_source["k"], "dir_idx": dirs["idx"],
                "url": url_var.get(), "start": start_var.get(), "end": end_var.get(),
                "quality": quality_var.get(), "server_checks": {k: v.get() for k, v in host_vars.items()},
                "server_order": order_var.get(), "parallel": parallel_var.get(),
                "allow_lower": lower_var.get(), "links_only": links_var.get(),
                "detailed": detail_var.get(), "dir": dirs["wit"],
                "browser": dict(BROWSER_CHOICES).get(browser_var.get(), "auto"),
                "unzip": unzip_var.get(), "keep_zip": keepzip_var.get(), "show_browser": showbrowser_var.get(),
            }), encoding="utf-8")
        except Exception:
            pass

    def on_start_idx():
        missing = [n for n in ("playwright", "requests") if importlib.util.find_spec(n) is None]
        if missing or not SCRIPT_INDEX.exists():
            messagebox.showerror("Setup not finished", "Some parts are missing (" + ", ".join(missing or [SCRIPT_INDEX.name])
                                 + ").\nStart the program with 'Start WitAnime Downloader.bat' (or run 'Repair setup.bat').")
            return
        base_dir = Path(dir_var.get().strip() or default_dir_idx)
        plan, err = idx.build_plan(base_dir)
        if err:
            messagebox.showerror("Nothing to download", err)
            return
        if not links_var.get():
            try:
                import shutil
                base_dir.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(base_dir).free
                need = sum(it.get("size", 0) for it in plan["items"])
                min_free_mb = max(0, min(1048576, int(saved.get("minimum_free_disk_space_mb", 300) or 0)))
                reserve = min_free_mb * 1024 ** 2
                if need and free < need + reserve:
                    fit, acc = 0, 0
                    for it in plan["items"]:
                        acc += it.get("size", 0)
                        if acc > max(0, free - reserve):
                            break
                        fit += 1
                    reserve_label = f"{min_free_mb} MB" if min_free_mb else "disabled"
                    if not messagebox.askokcancel(
                            "Not enough free space",
                            f"You selected about {index_core.fmt_size(need)} but this disk only has "
                            f"{index_core.fmt_size(free)} free.\nYour Minimum free disk space setting is {reserve_label}.\n\n"
                            f"It will download the episodes in order (about {fit} of {len(plan['items'])} fit) "
                            f"and stop when the reserve is reached.\n\nChange this in Settings, set it to 0 MB to disable, "
                            f"or choose another drive. Continue?"):
                        return
            except Exception:
                pass
        try:
            base_dir.mkdir(parents=True, exist_ok=True)
            plan_file = Path(os.environ.get("WITDL_PLAN_FILE") or (APP_DIR / "plan_111477.json"))
            index_core.dump_json(plan_file, plan)
        except Exception as e:
            messagebox.showerror("Folder problem", f"Cannot use this folder:\n{e}")
            return
        save_settings()
        state["out"] = base_dir / index_core.safe_filename(plan["show"])
        cmd = [console_python(), "-u", str(SCRIPT_INDEX), "--download", str(plan_file), "--out", str(base_dir),
               "--browser", dict(BROWSER_CHOICES).get(browser_var.get(), "auto")]
        if links_var.get():
            cmd.append("--links-only")
        if detail_var.get():
            cmd.append("--detailed-log")
        if showbrowser_var.get():
            cmd.append("--show-browser")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PLAYWRIGHT_BROWSERS_PATH=str(APP_DIR / "browsers"))
        env["WITDL_MIN_FREE_BYTES"] = str(reserve)
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.configure(state="disabled")
        status_var.set("Starting ...")
        try:
            proc = subprocess.Popen(cmd, cwd=str(APP_DIR), env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        except Exception as e:
            messagebox.showerror("Cannot start", str(e))
            return
        state["proc"], state["stopping"], state["tail"] = proc, False, []
        set_running(True)
        threading.Thread(target=reader, args=(proc,), daemon=True).start()

    def on_start():
        if cur_source["k"] == "idx":
            on_start_idx()
        else:
            on_start_wit()

    def on_start_wit():
        url = url_var.get().strip()
        m = URL_RE.search(url)
        if not m:
            messagebox.showerror("Link problem",
                                 "The link must look like:\nhttps://witanime.site/watch/anime-name/1")
            return
        url = m.group(0)
        slug = m.group(1)
        missing = [n for n in ("playwright", "requests") if importlib.util.find_spec(n) is None]
        if missing:
            messagebox.showerror("Setup not finished",
                                 "Some parts are not installed yet (" + ", ".join(missing) + ").\n"
                                 "Please close this window and start the program with\n"
                                 "'Start WitAnime Downloader.bat' (or run 'Repair setup.bat').")
            return
        if not SCRIPT.exists():
            messagebox.showerror("File missing", f"{SCRIPT.name} is missing. Please extract the whole zip again.")
            return
        try:
            start = int(start_var.get()) if start_var.get().strip() else None
            end = int(end_var.get()) if end_var.get().strip() else None
        except ValueError:
            messagebox.showerror("Episode numbers", "Episode numbers must be plain numbers (e.g. 1 and 12).")
            return
        if start and end and end < start:
            messagebox.showerror("Episode numbers", "'To episode' must not be smaller than 'From episode'.")
            return
        order = dict(ORDERS)[order_var.get()]
        servers = ",".join(h for h in order if host_vars[h].get())
        if not servers:
            messagebox.showerror("Servers", "Tick at least one server.")
            return
        try:
            parallel = max(1, min(8, int(parallel_var.get())))
        except ValueError:
            messagebox.showerror("Episodes at once", "'Wahmi: episodes at once' must be a number (for example 3).")
            return
        base_dir = Path(dir_var.get().strip() or default_dir)
        out_dir = base_dir / slug
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Folder problem", f"Cannot use this folder:\n{e}")
            return
        save_settings()
        state["out"] = out_dir

        cmd = build_command(console_python(), url, start, end, quality_var.get(),
                            servers, out_dir, lower_var.get(), links_var.get(),
                            detail_var.get(), dict(BROWSER_CHOICES).get(browser_var.get(), "auto"),
                            unzip_var.get(), keepzip_var.get(), showbrowser_var.get(), parallel)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(APP_DIR / "browsers")

        text.configure(state="normal")
        text.delete("1.0", "end")
        text.configure(state="disabled")
        status_var.set("Starting... (the browser window takes a few seconds)")
        try:
            proc = subprocess.Popen(cmd, cwd=str(APP_DIR), env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=NO_WINDOW)
        except Exception as e:
            messagebox.showerror("Cannot start", str(e))
            return
        state["proc"] = proc
        state["stopping"] = False
        state["tail"] = []
        set_running(True)
        threading.Thread(target=reader, args=(proc,), daemon=True).start()

    def on_stop():
        proc = state["proc"] or hstate["proc"]
        if proc:
            state["stopping"] = True
            kill_tree(proc)
            status_var.set("Stopping...")

    def on_toggle():
        proc = state["proc"] or hstate["proc"]
        if proc and proc.stdin:
            try:
                proc.stdin.write(b"toggle\n")
                proc.stdin.flush()
            except Exception:
                pass

    def on_open():
        target = state["out"] or Path(dir_var.get().strip() or default_dir)
        target = Path(target)
        target.mkdir(parents=True, exist_ok=True)
        try:
            if IS_WIN:
                os.startfile(str(target))  # noqa
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as e:
            messagebox.showerror("Cannot open", str(e))

    def on_close():
        if hstate["proc"]:
            kill_tree(hstate["proc"])
        if state["proc"]:
            if not messagebox.askyesno("Still working", "A download is running. Stop it and close?"):
                return
            kill_tree(state["proc"])
        save_settings()
        root.destroy()

    start_btn.configure(command=on_start)
    stop_btn.configure(command=on_stop)
    open_btn.configure(command=on_open)
    toggle_btn.configure(command=on_toggle)
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(100, poll)
    root.after(100, poll_helper)
    show_source()
    mark_startup_ready()
    root.mainloop()


if __name__ == "__main__":
    try:
        from app_data import register_running_process
        register_running_process()
        # The modern window (app.py: HTML interface in Edge WebView2) is tried first. If it cannot start on this PC
        # (pywebview / WebView2 missing) the classic Tk window below opens instead, so the program always opens.
        # Set WITDL_CLASSIC=1 to force the classic window.
        if os.environ.get("WITDL_CLASSIC") != "1":
            _lock = single_instance()
            if _lock is None:
                import app as _app
                _app.message_box("Already open", "WitAnime Downloader is already open.\nLook for its window in the taskbar.")
                sys.exit(0)
            import app as _app
            if _app.launch():
                sys.exit(0)
            _lock.close()
        main()
    except Exception:
        err = traceback.format_exc()
        try:
            (Path(os.environ.get("WITDL_LOG_DIR") or APP_DIR) / "gui_error.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("WitAnime Downloader crashed",
                                 "Something went wrong.\nPlease send the file gui_error.log to the person "
                                 "who gave you this program.\n\n" + err[-600:])
        except Exception:
            pass
