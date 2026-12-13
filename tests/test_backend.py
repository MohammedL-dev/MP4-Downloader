import json, os, sys, tempfile, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAKE = str(ROOT / "tests" / "fake_engine.py")
os.environ["WITDL_SETTINGS"] = str(Path(tempfile.mkdtemp()) / "settings.json")
os.environ["WITDL_ENGINE_WIT"] = FAKE
os.environ["WITDL_ENGINE_IDX"] = FAKE
import app_backend as ab  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolation import isolate_api_test  # noqa: E402


def feed(tr, text):
    for line in text.split("\n"):
        tr.feed_line(line)


class TrackerWit(unittest.TestCase):
    def test_full_run_with_failure_and_unzip_problem(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: demo | episodes 1-4 | quality FHD | servers mediafire\nSaving to: /x\n"
                 "[EP 1]\n  trying FHD / mediafire ...\n    unzipping ...\n  -> OK: FHD/mediafire: saved\n"
                 "[EP 2]\n  trying FHD / mediafire ...\n  -> DEAD: FHD/mediafire: DEAD - file removed\n"
                 "[EP 3]\n  already downloaded, skipping\n"
                 "[EP 4]\n  -> OK: FHD/mediafire: saved; could not unzip (bad zip)")
        tr.finish(0)
        s = tr.snapshot()
        st = {e["id"]: e["status"] for e in s["episodes"]}
        self.assertEqual(st, {"1": "completed", "2": "failed", "3": "skipped", "4": "attention"})
        self.assertEqual(s["status"], "needs_attention")
        self.assertIn("removed", s["episodes"][1]["friendly"])
        self.assertEqual(s["episodes"][0]["server"], "mediafire")

    def test_all_failed_is_failed_and_stop_is_stopped(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: d | episodes 1-2 | quality FHD\n[EP 1]\n  -> FAILED: everything failed")
        tr.finish(1)
        self.assertEqual(tr.snapshot()["status"], "failed")
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: d | episodes 1-3 | quality FHD\n[EP 1]\n  -> OK: FHD/gofile: saved\n[EP 2]")
        tr.finish(1, stopped=True)
        s = tr.snapshot()
        self.assertEqual(s["status"], "stopped")
        self.assertEqual(s["episodes"][1]["status"], "stopped")
        self.assertEqual(s["episodes"][2]["status"], "pending")

    def test_progress_is_never_invented(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: d | episodes 1-1 | quality FHD\n[EP 1]\n  trying FHD / gofile ...\n    downloading (no progress bar for this host)")
        s = tr.snapshot()
        self.assertEqual(s["stage"], "downloading")
        self.assertIsNone(s["percent"]); self.assertIsNone(s["mb"]); self.assertIsNone(s["speed"])
        tr.feed_progress("   123.4 MB  45.6%")
        s = tr.snapshot()
        self.assertEqual((s["mb"], s["percent"]), (123.4, 45.6))
        self.assertIsNone(s["speed"])            # one sample is not enough to claim a speed

    def test_robot_check_flag_and_clear(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: d | episodes 1-2 | quality FHD\n[EP 1]\n    A robot check needs you.")
        self.assertTrue(tr.snapshot()["robot_check"])
        feed(tr, "  -> OK: FHD/mediafire: saved")
        self.assertFalse(tr.snapshot()["robot_check"])

    def test_wahmi_parallel_late_results(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "Anime: d | episodes 1-3 | quality FHD\n[EP 1]\n  trying FHD / wahmi ...\n    Wahmi countdown started\n[EP 2]")
        feed(tr, "[EP 1] Wahmi timer finished - downloading now\n[EP 1]  -> OK: FHD/wahmi: saved")
        self.assertEqual(tr.snapshot()["episodes"][0]["status"], "completed")

    def test_rate_limit_message_is_friendly(self):
        tr = ab.JobTracker("wit", "Demo", "FHD", "/x")
        feed(tr, "ERROR: the site said 1015 rate limited")
        tr.finish(1)
        self.assertIn("limiting requests", tr.snapshot()["error"]["friendly"])


class TrackerIdx(unittest.TestCase):
    def test_idx_run(self):
        eps = [{"id": "S01E01", "label": "S01E01"}, {"id": "S01E02", "label": "S01E02"}, {"id": "S01E03", "label": "S01E03"}]
        tr = ab.JobTracker("idx", "Show", "1080p", "/x", eps)
        feed(tr, "[EP S01E01] Show - S01E01.mkv\n  source: f (450 MB)\n  -> OK (450 MB)\n"
                 "[EP S01E02] Show - S01E02.mkv\n  already downloaded, skipping\n"
                 "[EP S01E03] Show - S01E03.mkv\n  -> FAILED: HTTP 403")
        tr.finish(1)
        s = tr.snapshot()
        self.assertEqual([e["status"] for e in s["episodes"]], ["completed", "skipped", "failed"])
        self.assertEqual(s["status"], "needs_attention")

    def test_disk_full(self):
        tr = ab.JobTracker("idx", "Show", "1080p", "/x", [{"id": "S01E01", "label": "S01E01"}, {"id": "S01E02", "label": "S01E02"}])
        feed(tr, "[EP S01E01] a.mkv\n  -> the disk is full - stopping here.")
        tr.finish(1)
        s = tr.snapshot()
        self.assertTrue(s["disk_full"]); self.assertEqual(s["episodes"][0]["status"], "failed")


class SettingsAndFolders(unittest.TestCase):
    def test_old_settings_migrate(self):
        p = Path(tempfile.mkdtemp()) / "s.json"
        p.write_text(json.dumps({"server_order": "Wahmi first", "start": "3", "end": "", "quality": "HD", "weird": 1}))
        d = ab.Settings(p).data
        self.assertEqual(d["server_priority"][0], "wahmi")
        self.assertEqual(d["wit_mode"], "range"); self.assertEqual(d["quality"], "HD")

    def test_roundtrip_and_unknown_keys_survive(self):
        p = Path(tempfile.mkdtemp()) / "s.json"
        p.write_text(json.dumps({"weird": 1}))
        s = ab.Settings(p); s.update({"theme": "dark", "nope": 5})
        saved = json.loads(p.read_text())
        self.assertEqual((saved["theme"], saved["weird"], saved["nope"]), ("dark", 1, 5))
        loaded = ab.Settings(p)
        self.assertEqual(loaded.data["theme"], "dark")
        self.assertEqual(loaded.get("nope"), 5)

    def test_validate_folder(self):
        d = tempfile.mkdtemp()
        self.assertTrue(ab.validate_folder(d)["ok"])
        r = ab.validate_folder(os.path.join(d, "new", "sub")); self.assertTrue(r["ok"]); self.assertFalse(r["exists"])
        self.assertFalse(ab.validate_folder("")["ok"])
        self.assertFalse(ab.validate_folder(os.path.join(d, 'bad?name'))["ok"])


def wait(api, cond, t=30):
    end = time.time() + t
    while time.time() < end:
        p = api.poll()
        if cond(p):
            return p
        time.sleep(0.15)
    raise AssertionError("timeout")


class ApiEndToEnd(unittest.TestCase):
    def setUp(self):
        tmp, self.set_scenario = isolate_api_test(self, ab, "ok")   # temp PLAN_FILE + per-test scenario file, restored by addCleanup
        self.api = ab.Api(); self.api.settings.update({"auto_audio_check": True}); self.dir = str(tmp / "downloads"); os.makedirs(self.dir)

    def tearDown(self):
        self.api.shutdown()

    def wit(self, **kw):
        o = dict(url="https://witanime.site/watch/demo/1", mode="onward", quality="FHD", servers={"mediafire": True},
                 priority=ab.DEFAULT_PRIORITY, dir=self.dir); o.update(kw); return self.api.wit_start(o)

    def test_wit_validation(self):
        self.assertEqual(self.wit(url="nope")["field"], "url")
        self.assertEqual(self.wit(mode="range", start="5", end="2")["field"], "range")
        self.assertEqual(self.wit(servers={})["field"], "servers")
        self.assertEqual(self.wit(dir="")["field"], "dir")

    def test_wit_run_and_busy(self):
        self.assertTrue(self.wit(mode="range", start="2", end="4")["ok"])
        self.assertEqual(self.wit()["code"], "busy")          # no second job while one runs
        p = wait(self.api, lambda p: p["job"] and p["job"]["status"] != "running")
        self.assertEqual(p["job"]["status"], "completed"); self.assertEqual(p["job"]["counts"]["completed"], 3)

    def test_wit_episodes_list(self):
        r = self.wit(episodes=[1, 3, 5])
        self.assertTrue(r["ok"])
        p = wait(self.api, lambda p: p["job"] and p["job"]["status"] != "running")
        self.assertEqual(p["job"]["status"], "completed")

    def test_stop(self):
        self.wit(mode="range", start="1", end="9"); time.sleep(1.2)
        self.assertTrue(self.api.stop()["ok"])
        p = wait(self.api, lambda p: p["job"]["status"] != "running")
        self.assertEqual(p["job"]["status"], "stopped")

    def test_idx_full_flow(self):
        self.assertTrue(self.api.idx_find("ben 10", "auto")["ok"])
        r = wait(self.api, lambda p: p["helper"]["done"])["helper"]["result"]
        self.assertEqual(len(r["candidates"]), 3)
        self.api.idx_load(r["candidates"][0]["url"])
        r = wait(self.api, lambda p: p["helper"]["done"] and p["helper"]["result"]["kind"] == "list")["helper"]["result"]
        self.assertEqual([s["label"] for s in r["seasons"]], ["Season 1", "Season 2"])
        v = self.api.idx_versions(1)
        self.assertEqual(len(v["versions"]), 2); self.assertEqual(v["versions"][0]["resolution"], 1080)
        wait(self.api, lambda p: not p["helper"]["running"] and any(a["state"] == "known" for a in p["audio"].values()))
        vid = v["versions"][1]["id"]
        eps = self.api.idx_episodes(vid)["episodes"]
        self.assertEqual(len(eps), 10); self.assertEqual([e["episode"] for e in eps if not e["available"]], [4, 8, 9, 10])
        sp = self.api.idx_parse_spec("1-3, 5")
        self.assertEqual(sp["keys"], ["1:1", "1:2", "1:3", "1:5"])
        self.assertFalse(self.api.idx_parse_spec("banana")["ok"])
        sm = self.api.idx_summary(vid, sp["keys"]); self.assertEqual((sm["files"], sm["episodes"]), (4, 4))
        self.assertEqual(sm["size"], 4 * 200 * 1024 ** 2)
        r = self.api.idx_start(dict(version_id=vid, keys=sp["keys"], dir=self.dir, naming=ab.NAMING["clean"], layout="plex"))
        self.assertTrue(r["ok"], r)
        p = wait(self.api, lambda p: p["job"]["status"] != "running")
        self.assertEqual(p["job"]["counts"]["completed"], 4)
        plan = json.loads(ab.PLAN_FILE.read_text()); self.assertEqual(plan["layout"], "plex"); self.assertEqual(len(plan["items"]), 4)

    def test_audio_check_disabled_by_default(self):
        self.api.settings.update({"auto_audio_check": False})
        self.api.idx_load("x")
        wait(self.api, lambda p: p["helper"]["done"])
        v = self.api.idx_versions(1)
        self.assertEqual(len(v["versions"]), 2)
        # Helper should NOT be running for audio
        time.sleep(0.5)
        p = self.api.poll()
        self.assertFalse(p["helper"]["running"])
        # Manual check works
        r = self.api.idx_check_audio()
        self.assertTrue(r["ok"])
        p = wait(self.api, lambda p: not p["helper"]["running"] and any(a["state"] == "known" for a in p["audio"].values()))
        self.assertTrue(p["audio"])

    def test_idx_low_space_confirmation(self):
        self.api.idx_load("x"); wait(self.api, lambda p: p["helper"]["done"])
        v = self.api.idx_versions(1); vid = v["versions"][0]["id"]
        keys = [e["key"] for e in self.api.idx_episodes(vid)["episodes"]]
        import shutil
        real = shutil.disk_usage
        shutil.disk_usage = lambda p: type("U", (), {"free": 1024 ** 3})()
        try:
            r = self.api.idx_start(dict(version_id=vid, keys=keys, dir=self.dir, naming=ab.NAMING["clean"], layout="flat"))
        finally:
            shutil.disk_usage = real
        self.assertEqual(r["code"], "low_space")
        r = self.api.idx_start(dict(version_id=vid, keys=keys[:1], dir=self.dir, naming="original", layout="flat", accept_low_space=True))
        self.assertTrue(r["ok"])


if __name__ == "__main__":
    unittest.main()
