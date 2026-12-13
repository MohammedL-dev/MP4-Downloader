import json

import db
from app_backend import Settings
from queue_manager import QueueManager
from watchlist_manager import WatchlistManager


def test_new_palette_and_unknown_settings_survive_save_and_restart(tmp_path):
    path = tmp_path / 'settings.json'
    settings = Settings(path)
    result = settings.update({'palette': 'slate', 'future_setting': {'enabled': True}})
    assert result['palette'] == 'slate'
    assert result['future_setting'] == {'enabled': True}

    loaded = Settings(path)
    assert loaded.snapshot()['palette'] == 'slate'
    assert loaded.get('future_setting') == {'enabled': True}
    assert json.loads(path.read_text(encoding='utf-8'))['palette'] == 'slate'


def test_watchlist_stores_canonical_url_and_acknowledges_only_queued_episodes(tmp_path):
    database = tmp_path / 'watchlist.sqlite3'
    db.init_db(database)
    queue = QueueManager(db_path=database)
    queue.stop_scheduler()
    watchlist = WatchlistManager(queue_mgr=queue, db_path=database)
    try:
        show_id = watchlist.add_show({
            'source': 'wit',
            'url': 'https://witanime.site/watch/re-zero-kara-hajimeru-isekai-seikatsu/7',
            'title': 'Re:Zero',
            'latest_episode': 7,
        })
        show = watchlist.get_show(show_id)
        assert show['source_id'] == 're-zero-kara-hajimeru-isekai-seikatsu'
        assert show['url'].endswith('/re-zero-kara-hajimeru-isekai-seikatsu/1')
        assert show['known_episodes'] == [str(n) for n in range(1, 8)]
        assert show['has_new'] is False

        # Simulate two releases being detected, then queue only the first one.
        with db._write_lock:
            conn = db.get_connection(database)
            conn.execute('UPDATE watchlist SET new_episodes_json=? WHERE id=?', ('["8", "9"]', show_id))
            conn.commit()
            conn.close()
        assert watchlist.clear_new_episodes(show_id, ['8'])
        show = watchlist.get_show(show_id)
        assert show['has_new'] is True
        assert show['new_episodes'] == ['9']
        assert '8' in show['known_episodes']
    finally:
        queue.stop_scheduler()
        watchlist.stop_auto_checker()
