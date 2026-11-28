"""
gui_index.py - the "111477 / Index site" panel of the window app.
Pure tkinter; all network work is done by index_dl.py (started through the helper the main window gives us).
"""
import json
import re
import tempfile
from pathlib import Path

import index_core as ic

CATEGORY_CHOICES = ["Auto (search everywhere)", "tvs", "kdrama", "asiandrama", "movies", "misc"]
NAMING_CHOICES = [("Show - S01E01.ext  (clean names)", "{show} - S{season:02}E{episode:02}{ext}"),
                  ("Keep the original file names", "original")]
LAYOUT_CHOICES = [("One folder per show", "flat"), ("Show / Season 01 / ... (Plex, Jellyfin)", "plex")]


class IndexPanel:
    def __init__(self, parent, root, tk, ttk, messagebox, run_helper, set_status, saved):
        self.root, self.tk, self.ttk, self.mb = root, tk, ttk, messagebox
        self.run_helper, self.set_status = run_helper, set_status
        self.data = None
        self.versions = []       # [ic.Version] for the season shown
        self.order = []          # every (season, episode) that exists in the scope shown
        self.absolute = False    # True = plain numbers count over all seasons in a row
        self.num_season = None   # season the plain numbers belong to (when not absolute)
        self.audio = {}          # version key -> "Hebrew" / "English" / "" (not written in the file)
        self.audio_tried = set() # version keys already sent to the checker (never ask twice)
        self.checking = False
        self.audio_failed = set()
        self.candidates = []
        self.tmp = Path(tempfile.gettempdir())
        self.busy = False

        self.query = tk.StringVar(value=saved.get("idx_query", ""))
        self.category = tk.StringVar(value=saved.get("idx_category", CATEGORY_CHOICES[0]))
        self.naming = tk.StringVar(value=self._label(NAMING_CHOICES, saved.get("idx_naming", NAMING_CHOICES[0][1])))
        self.layout = tk.StringVar(value=self._label(LAYOUT_CHOICES, saved.get("idx_layout", "flat")))
        self.season_filter = tk.StringVar(value="")
        self.spec = tk.StringVar(value="")
        self.summary = tk.StringVar(value="")

        f = self.frame = ttk.Frame(parent)
        bold = ("Segoe UI", 10, "bold")
        grey = "#777"
        ttk.Label(f, text="1. Type the show name, or paste the link of its folder on the site:",
                  font=bold).grid(row=0, column=0, columnspan=4, sticky="w", padx=10, pady=(4, 2))
        ttk.Entry(f, textvariable=self.query).grid(row=1, column=0, columnspan=2, sticky="we", padx=10, pady=2)
        ttk.Combobox(f, textvariable=self.category, values=CATEGORY_CHOICES, state="readonly",
                     width=22).grid(row=1, column=2, sticky="w", padx=4)
        self.find_btn = ttk.Button(f, text="Find", command=self.on_find)
        self.find_btn.grid(row=1, column=3, sticky="we", padx=10)
        ttk.Label(f, text="Example:  Ben 10    or    https://a.111477.xyz/tvs/Ben%2010/    "
                          "(a link of one season also works)", foreground=grey).grid(
            row=2, column=0, columnspan=4, sticky="w", padx=10)

        self.cand_frame = ttk.Frame(f)
        self.cand_list = tk.Listbox(self.cand_frame, height=4, exportselection=False)
        self.cand_list.pack(side="left", fill="x", expand=True)
        self.use_btn = ttk.Button(self.cand_frame, text="Use this one", command=self.on_use_candidate)
        self.use_btn.pack(side="left", padx=8)
        self.cand_list.bind("<Double-Button-1>", lambda e: self.on_use_candidate())

        ttk.Label(f, text="2. Choose ONE version (all the versions found are listed):", font=bold).grid(
            row=4, column=0, columnspan=4, sticky="w", padx=10, pady=(10, 2))
        bar = ttk.Frame(f)
        bar.grid(row=5, column=0, columnspan=4, sticky="we", padx=10)
        ttk.Label(bar, text="Season").pack(side="left")
        self.season_combo = ttk.Combobox(bar, textvariable=self.season_filter, values=[],
                                         state="readonly", width=16)
        self.season_combo.pack(side="left", padx=6)
        self.season_combo.bind("<<ComboboxSelected>>", lambda e: self.fill_versions())

        tf = ttk.Frame(f)
        tf.grid(row=6, column=0, columnspan=4, sticky="we", padx=10, pady=4)
        cols = ("ver", "audio", "eps", "size")
        # fixed height on purpose: the list must always be visible (6 rows, then a scrollbar)
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", height=6, selectmode="browse")
        for c, t, w, st in (("ver", "Version  (quality | source | codec | type | group)", 300, True),
                            ("audio", "Audio language", 110, False),
                            ("eps", "Episodes it has", 120, False),
                            ("size", "Size", 150, False)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, stretch=st, anchor="w")
        sb = ttk.Scrollbar(tf, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="x", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("heb", foreground="#b45309")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_summary())
        ttk.Label(f, text="Audio language is read from the first bytes of one episode of each version. "
                          "'not in file' = the file does not say (download one episode to find out); 'could not read' = the site refused.",
                  foreground=grey, wraplength=760, justify="left").grid(
            row=7, column=0, columnspan=4, sticky="w", padx=10)

        ttk.Label(f, text="3. Which episodes of that version?", font=bold).grid(
            row=8, column=0, columnspan=4, sticky="w", padx=10, pady=(8, 2))
        er = ttk.Frame(f)
        er.grid(row=9, column=0, columnspan=4, sticky="we", padx=10)
        ttk.Entry(er, textvariable=self.spec, width=26).pack(side="left")
        self.hint = tk.StringVar(value="   empty = all of them.   Examples:  1-12     or     1,3,5-8")
        ttk.Label(er, textvariable=self.hint, foreground=grey, wraplength=520, justify="left").pack(side="left")
        self.spec.trace_add("write", lambda *a: self.update_summary())
        ttk.Label(f, textvariable=self.summary, foreground="#1d4ed8", wraplength=760, justify="left").grid(
            row=10, column=0, columnspan=4, sticky="w", padx=10, pady=(4, 0))

        ttk.Label(f, text="Names of the saved files").grid(row=11, column=0, sticky="e", padx=10, pady=2)
        ttk.Combobox(f, textvariable=self.naming, values=[l for l, _ in NAMING_CHOICES], state="readonly",
                     width=36).grid(row=11, column=1, columnspan=2, sticky="w", pady=2)
        ttk.Label(f, text="Folders").grid(row=12, column=0, sticky="e", padx=10, pady=2)
        ttk.Combobox(f, textvariable=self.layout, values=[l for l, _ in LAYOUT_CHOICES], state="readonly",
                     width=36).grid(row=12, column=1, columnspan=2, sticky="w", pady=2)
        f.columnconfigure(1, weight=1)

    # ---- helpers --------------------------------------------------------------------------------
    @staticmethod
    def _label(choices, value):
        return next((l for l, v in choices if v == value), choices[0][0])

    @staticmethod
    def _value(choices, label):
        return dict(choices).get(label, choices[0][1])

    def settings(self):
        return {"idx_query": self.query.get(), "idx_category": self.category.get(),
                "idx_naming": self._value(NAMING_CHOICES, self.naming.get()),
                "idx_layout": self._value(LAYOUT_CHOICES, self.layout.get())}

    def set_busy(self, busy):
        self.busy = busy
        st = "disabled" if busy else "normal"
        self.find_btn.configure(state=st)
        self.use_btn.configure(state=st)

    def helper_args(self):
        return []

    # ---- find / load -------------------------------------------------------------------------------
    def on_find(self):
        q = self.query.get().strip()
        if not q:
            self.mb.showinfo("Find", "Type a show name or paste a link first.")
            return
        self.cand_frame.grid_remove()
        if q.lower().startswith("http"):
            self.load(q)
            return
        cat = self.category.get()
        cat = "auto" if cat.startswith("Auto") else cat
        out = self.tmp / "witanime_found.json"
        out.unlink(missing_ok=True)
        self.set_busy(True)
        self.set_status("Searching the site ... (the first search can take a minute)")
        self.run_helper(["--find", q, "--category", cat, "--json-out", str(out)], lambda code: self.after_find(code, out))

    def after_find(self, code, out):
        self.set_busy(False)
        try:
            self.candidates = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            self.candidates = []
        if not self.candidates:
            self.set_status("Nothing found.")
            self.mb.showinfo("Nothing found",
                             "No show with that name was found.\n\nTry fewer words, or open the site in your browser, "
                             "go to the show's folder and paste that link here.")
            return
        if len(self.candidates) == 1 and self.candidates[0]["score"] >= 100:
            self.load(self.candidates[0]["url"])
            return
        self.cand_list.delete(0, "end")
        for c in self.candidates:
            self.cand_list.insert("end", f"{c['name']}    [{c['category']}]  {c['how']}")
        self.cand_list.selection_set(0)
        self.cand_frame.grid(row=3, column=0, columnspan=4, sticky="we", padx=10, pady=2)
        self.set_status("Pick the right show in the list, then press 'Use this one'.")

    def on_use_candidate(self):
        sel = self.cand_list.curselection()
        if not sel:
            return
        self.cand_frame.grid_remove()
        self.load(self.candidates[sel[0]]["url"])

    def load(self, url):
        out = self.tmp / "witanime_show.json"
        out.unlink(missing_ok=True)
        self.set_busy(True)
        self.set_status("Reading the list of episodes ...")
        self.run_helper(["--list", url, "--json-out", str(out)], lambda code: self.after_load(code, out))

    # ---- versions ----------------------------------------------------------------------------------
    @staticmethod
    def season_label(s):
        n = s["number"]
        return "Specials" if n == 0 else f"Season {n}" if n is not None else s["name"]

    @staticmethod
    def compress(nums):
        """[1,2,3,5,6,9] -> 'E01-E03, E05-E06, E09'"""
        out, i = [], 0
        while i < len(nums):
            j = i
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            out.append(f"E{nums[i]:02}" if i == j else f"E{nums[i]:02}-E{nums[j]:02}")
            i = j + 1
        return ", ".join(out)

    def scope_season(self):
        """-> season number, or None for 'All seasons'."""
        f = self.season_filter.get()
        for s in self.data["seasons"]:
            if self.season_label(s) == f:
                return s["number"]
        return None

    def fill_versions(self):
        self.tree.delete(*self.tree.get_children())
        self.versions = []
        if not self.data:
            return
        sn = self.scope_season()
        variants = []
        for s in self.data["seasons"]:
            if sn is None or s["number"] == sn:
                variants += [ic.Variant.from_dict(v) for v in s["variants"]]
        self.versions = ic.build_versions(variants)
        self.order = sorted({k for v in self.versions for k in v.episodes}, key=lambda k: (k[0] or 0, k[1] or 0))
        seasons = sorted({k[0] for k in self.order}, key=lambda x: x or 0)
        self.absolute = len(seasons) > 1
        self.num_season = seasons[0] if len(seasons) == 1 else sn
        if self.absolute:
            self.hint.set("   empty = all.   Numbers count all seasons in a row:  30, 31   or   40-45\n"
                          "   or by season:  S1E2, S3E10   S1E2-S1E5   S2 (the whole season)")
        else:
            self.hint.set("   empty = all of them.   Examples:  1-12     or     1,3,5-8")
        for i, ver in enumerate(self.versions):
            nums = ver.ep_numbers(sn)
            nse = len({k[0] for k in ver.episodes})
            eps = (f"{len(ver.episodes)} ep.   " + self.compress(nums) if sn is not None
                   else f"{len(ver.episodes)} ep. in {nse} season(s)")
            size = f"{ic.fmt_size(ver.avg_size())} each, {ic.fmt_size(ver.total_size())} in all"
            self.tree.insert("", "end", iid=str(i), values=(ver.label(), self.audio_text(ver), eps, size),
                             tags=self.audio_tags(ver))
        self.update_summary()
        self.start_audio_check()

    @staticmethod
    def vkey(ver):
        return "|".join(str(x) for x in ver.key)

    def audio_text(self, ver):
        k = self.vkey(ver)
        if k in self.audio_failed:
            return "could not read"
        if k in self.audio:
            return self.audio[k] or "not in file"
        return "checking ..." if self.checking and k in self.audio_tried else ""

    def audio_tags(self, ver):
        return ("heb",) if "Hebrew" in self.audio.get(self.vkey(ver), "") else ()

    def refresh_audio(self):
        for i, ver in enumerate(self.versions):
            if self.tree.exists(str(i)):
                self.tree.set(str(i), "audio", self.audio_text(ver))
                self.tree.item(str(i), tags=self.audio_tags(ver))

    def start_audio_check(self):
        """Ask the helper to read the first bytes of ONE episode of every version not checked yet."""
        if self.checking or self.busy or not self.versions:
            return
        todo = [v for v in self.versions if self.vkey(v) not in self.audio_tried and v.episodes]
        if not todo:
            return
        items = [{"key": self.vkey(v), "url": v.sample().url, "size": v.sample().size} for v in todo]
        infile, outfile = self.tmp / "witanime_langs_in.json", self.tmp / "witanime_langs_out.json"
        outfile.unlink(missing_ok=True)
        ic.dump_json(infile, items)
        self.audio_tried.update(it["key"] for it in items)
        self.checking = True
        self.set_busy(True)
        self.refresh_audio()
        self.set_status("Reading the audio language of each version (only the first bytes of one file each) ...")
        self.run_helper(["--langs", str(infile), "--json-out", str(outfile)],
                        lambda code: self.after_audio(code, outfile, [it["key"] for it in items]))

    def after_audio(self, code, outfile, keys):
        self.checking = False
        self.set_busy(False)
        try:
            res = ic.load_json(outfile)
        except Exception:
            res = {}
        blocked = "_blocked" in res
        for k in keys:
            r = res.get(k)
            if not r or r.get("status") == "failed":
                self.audio_failed.add(k)                 # the site refused / blocked: this says nothing about the file
                self.audio.pop(k, None)
                if blocked or not r:
                    self.audio_tried.discard(k)          # allow one more try later (after the block is over)
            else:
                self.audio_failed.discard(k)
                self.audio[k] = r.get("langs", "")
        self.refresh_audio()
        if self.data:
            self.set_status(f"{self.data['show']}: pick a version, then the episodes, then press Start.")

    def chosen_version(self):
        sel = self.tree.selection()
        return self.versions[int(sel[0])] if sel else None

    def selected_variants(self):
        """-> ([Variant], missing things, error text or None)"""
        ver = self.chosen_version()
        if ver is None:
            return [], [], "Click one version in the list (step 2)."
        try:
            keys, missing = ic.parse_selection(self.spec.get(), self.order, self.absolute, self.num_season)
        except ValueError as e:
            return [], [], str(e)
        vs = ic.pick_selection(ver, keys)
        if not vs:
            have = (self.compress(ver.ep_numbers(self.scope_season())) if not self.absolute
                    else f"{len(ver.episodes)} episodes in {len({k[0] for k in ver.episodes})} seasons")
            return [], missing, f"This version has no episode like that. It has: {have}"
        if keys is not None:                       # things asked for that this version lacks
            have_keys = {(v.season, n) for v in vs for n in range(v.episode, (v.episode_end or v.episode) + 1)}
            missing = missing + [self.key_text(k) for k in sorted(keys - have_keys, key=lambda k: (k[0] or 0, k[1] or 0))]
        return vs, missing, None

    @staticmethod
    def key_text(k):
        return f"S{k[0]}E{k[1]:02}" if k[0] is not None else f"E{k[1]:02}"

    def describe(self, vs):
        """[Variant] -> 'S1: E01-E05   S3: E10'"""
        per = {}
        for v in vs:
            per.setdefault(v.season, []).extend(range(v.episode, (v.episode_end or v.episode) + 1))
        parts = []
        for sn in sorted(per, key=lambda x: x or 0):
            parts.append((f"S{sn}: " if len(per) > 1 or self.absolute else "") + self.compress(sorted(set(per[sn]))))
        return "   ".join(parts)

    def update_summary(self):
        if not self.data:
            self.summary.set("")
            return
        vs, missing, err = self.selected_variants()
        if err:
            self.summary.set(err if self.chosen_version() else "Nothing selected yet. " + err)
            return
        total = sum(v.size for v in vs)
        msg = f"{len(vs)} episode(s) selected, about {ic.fmt_size(total)}:   {self.describe(vs)}"
        if missing:
            msg += "\nNot in this version: " + ", ".join(missing[:25]) + (" ..." if len(missing) > 25 else "")
        self.summary.set(msg)

    # ---- load a show ------------------------------------------------------------------------------------
    def after_load(self, code, out):
        self.set_busy(False)
        try:
            self.data = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            self.data = None
        if not self.data or not self.data.get("seasons"):
            self.set_status("Could not read that folder.")
            self.mb.showwarning("Nothing to show", "No episodes could be read from there. See the messages below.")
            return
        names = [self.season_label(s) for s in self.data["seasons"]]
        if len(names) > 1:
            names = ["All seasons"] + names
        self.season_combo.configure(values=names)
        self.season_filter.set(names[0])
        self.spec.set("")
        self.audio.clear()
        self.audio_tried.clear()
        self.audio_failed.clear()
        self.fill_versions()
        self.set_status(f"{self.data['show']}: pick a version, then the episodes, then press Start.")

    # ---- what to download ------------------------------------------------------------------------------
    def build_plan(self, base_dir):
        """-> (plan dict, None) or (None, error text)."""
        if not self.data:
            return None, "Find a show first (step 1), then pick a version."
        vs, _missing, err = self.selected_variants()
        if err:
            return None, err
        items, seen = [], set()
        for v in vs:
            if v.url in seen:
                continue
            seen.add(v.url)
            items.append({"season": v.season, "episode": v.episode, "episode_end": v.episode_end,
                          "name": v.name, "url": v.url, "size": v.size, "title": v.title,
                          "attrs": ic.asdict(v.attrs)})
        return {"show": self.data["show"], "out": str(base_dir), "items": items,
                "template": self._value(NAMING_CHOICES, self.naming.get()),
                "layout": self._value(LAYOUT_CHOICES, self.layout.get())}, None
