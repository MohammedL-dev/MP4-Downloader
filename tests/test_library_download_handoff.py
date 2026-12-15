"""Regression tests for queueing exact episode selections from the Library."""


import db
import wit_search
from app_backend import Api, DEFAULTS, DEFAULT_PRIORITY
from queue_manager import QueueManager


class _Settings:
    def __init__(self, directory):
        self.data = {}
        self._snapshot = {
            "dir": str(directory),
            "quality": "FHD",
            "server_checks": dict(DEFAULTS["server_checks"]),
            "server_priority": list(DEFAULT_PRIORITY),
            "parallel": 2,
            "browser": "auto",
            "unzip": True,
        }

    def snapshot(self):
        return dict(self._snapshot)


def _api(tmp_path):
    database = tmp_path / "queue.sqlite3"
    db.init_db(database)
    api = Api.__new__(Api)
    api.settings = _Settings(tmp_path / "downloads")
    api.queue_mgr = QueueManager(db_path=database, autostart=False)
    return api


def test_library_wit_download_queues_exact_episodes_and_deduplicates(tmp_path, monkeypatch):
    api = _api(tmp_path)
    monkeypatch.setattr(wit_search, "load_anime", lambda kind, slug: {
        "title": "Sample Anime", "slug": slug, "episodes": [1, 2, 3, 4],
        "watch_url": "https://witanime.site/watch/sample-anime/1", "poster": "",
    })

    try:
        result = api.library_queue_wit("sample-anime", "Sample Anime", "", [4, 2, 2])
        assert result["ok"] is True
        assert result["created"] is True
        assert result["episodes"] == [2, 4]

        queued = api.queue_mgr.get_all()
        assert len(queued) == 1
        assert queued[0]["source"] == "wit"
        assert queued[0]["status"] == "pending"
        assert queued[0]["payload"]["episodes"] == [2, 4]
        assert queued[0]["payload"]["mode"] == "range"
        assert queued[0]["payload"]["start"] == 2
        assert queued[0]["payload"]["end"] == 4

        repeated = api.library_queue_wit("sample-anime", "Sample Anime", "", [2, 4])
        assert repeated["ok"] is True
        assert repeated["created"] is False
        assert repeated["id"] == result["id"]
        assert len(api.queue_mgr.get_all()) == 1
    finally:
        api.queue_mgr.stop_scheduler()


def test_library_wit_download_refuses_episode_not_on_source(tmp_path, monkeypatch):
    api = _api(tmp_path)
    monkeypatch.setattr(wit_search, "load_anime", lambda kind, slug: {
        "title": "Sample Anime", "slug": slug, "episodes": [1, 2],
        "watch_url": "https://witanime.site/watch/sample-anime/1", "poster": "",
    })
    try:
        result = api.library_queue_wit("sample-anime", "Sample Anime", "", [3])
        assert result["ok"] is False
        assert "no longer lists" in result["error"].lower()
        assert api.queue_mgr.get_all() == []
    finally:
        api.queue_mgr.stop_scheduler()


def test_library_index_download_handoff_builds_plan_for_exact_selected_keys(tmp_path):
    import index_core as ic

    api = _api(tmp_path)
    api.settings.get = lambda key, default=None: default
    first = ic.Variant(
        name="Sample Show S01E01.mkv", url="https://files.example/ep1.mkv", size=100,
        season=1, episode=1, attrs=ic.Attrs(resolution=1080, source="WEB-DL", codec="x264", container="mkv"),
        title="Episode 1",
    )
    second = ic.Variant(
        name="Sample Show S01E02.mkv", url="https://files.example/ep2.mkv", size=100,
        season=1, episode=2, attrs=ic.Attrs(resolution=1080, source="WEB-DL", codec="x264", container="mkv"),
        title="Episode 2",
    )
    version = ic.Version(key=("group", "WEB-DL", "x264", 1080, "mkv", ""),
                         episodes={(1, 1): first, (1, 2): second})
    api.idx = {
        "data": {"show": "Sample Show", "url": "https://index.example/tvs/sample-show/",
                 "movie_mode": False, "subtitles": []},
        "versions": [version], "absolute": False,
    }
    dedupe = "library:idx:sample-show:1:2"
    options = {
        "version_id": api._vkey(version), "keys": ["1:2"], "dir": str(tmp_path / "index-downloads"),
        "naming": "clean", "layout": "flat", "library_dedupe_key": dedupe,
    }

    try:
        result = api.queue_add_idx(options)
        assert result["ok"] is True
        assert result["created"] is True
        queued = api.queue_mgr.get_item(result["id"])
        plan = queued["payload"]["plan"]
        assert [(entry["season"], entry["episode"], entry["title"]) for entry in plan["items"]] == [
            (1, 2, "Episode 2")
        ]

        repeated = api.queue_add_idx(options)
        assert repeated["ok"] is True
        assert repeated["created"] is False
        assert repeated["id"] == result["id"]
    finally:
        api.queue_mgr.stop_scheduler()
