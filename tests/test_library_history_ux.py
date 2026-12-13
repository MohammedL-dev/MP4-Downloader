import json
from pathlib import Path

import db
from library_manager import LibraryManager


def _record_wit_history(history_db, show_id, show_title, episodes, poster=''):
    for episode in episodes:
        db.record_download(
            'wit', show_id, show_title, 1, episode, str(episode),
            poster_url=poster, media_type='anime', db_path=history_db,
        )


def test_witanime_leading_episode_recovers_title_poster_and_old_episodes(tmp_path):
    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    show_id = 'rezero-kara-hajimeru-isekai-seikatsu-4th-season'
    show_title = 'Re:Zero kara Hajimeru Isekai Seikatsu 4th season'
    folder = tmp_path / 'downloads' / show_id
    folder.mkdir(parents=True)
    (folder / 'E07 - [Witanime com] RZKHIS4S EP 07 FHD.mkv').write_bytes(b'episode 7')
    poster = 'https://images.witanime.site/posters/rezero.jpg'
    _record_wit_history(history_db, show_id, show_title, range(1, 8), poster)

    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    result = manager._run_scan([{'path': str(tmp_path / 'downloads'), 'category': 'tv'}])
    assert result['ok']

    items = manager.get_items()
    assert len(items) == 1
    item = items[0]
    assert item['title'] == show_title
    assert item['category'] == 'anime'  # history metadata beats a conflicting folder hint
    assert item['poster_url'] == poster
    assert item['history_source'] == 'wit'
    assert item['history_show_id'] == show_id
    assert item['episode_count'] == 1
    assert item['missing_count'] == 6
    assert item['added_at'] > 0
    assert item['last_scanned_at'] > 0

    episodes = manager.get_item_episodes(item['id'])
    assert [x['episode_number'] for x in episodes] == list(range(1, 8))
    assert [x['download_state'] for x in episodes[:6]] == ['downloaded_before'] * 6
    assert episodes[-1]['download_state'] == 'on_disk'
    assert episodes[-1]['file_name'].startswith('E07')


def test_history_corrects_ben10_category_and_duplicate_folder_hint(tmp_path):
    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    show_id = 'Ben 10 - Alien Force'
    folder = tmp_path / 'downloads' / show_id
    folder.mkdir(parents=True)
    (folder / 'Ben 10 - Alien Force S01E01.mkv').write_bytes(b'episode 1')
    db.record_download('idx', show_id, show_id, 1, 1, '1:1', media_type='tv', db_path=history_db)

    specs = LibraryManager._normalise_folder_specs(
        [{'path': folder.parent, 'category': 'anime'}, {'path': folder.parent, 'category': 'tv'}],
        'auto',
    )
    assert len(specs) == 1
    assert specs[0]['category'] == 'auto'

    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    manager._run_scan([{'path': str(folder.parent), 'category': 'anime'}])
    items = manager.get_items()
    assert len(items) == 1
    assert items[0]['title'] == show_id
    assert items[0]['category'] == 'tv'


def test_history_only_title_and_soft_delete_undo(tmp_path):
    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    _record_wit_history(history_db, 'solo-leveling', 'Solo Leveling', [1, 2, 3])
    manager = LibraryManager(db_path=library_db, history_db_path=history_db)

    item = manager.get_history_item('wit', 'solo-leveling')
    assert item and item['history_only'] is True
    assert item['title'] == 'Solo Leveling'
    episodes = manager.get_history_item_episodes('wit', 'solo-leveling')
    assert [x['download_state'] for x in episodes] == ['downloaded_before'] * 3

    assert db.clear_download_history('wit', 'solo-leveling', db_path=history_db)
    assert db.get_download_history('wit', 'solo-leveling', db_path=history_db) == []
    assert db.restore_download_history('wit', 'solo-leveling', db_path=history_db)
    restored = db.get_download_history('wit', 'solo-leveling', db_path=history_db)
    assert len(restored) == 3
