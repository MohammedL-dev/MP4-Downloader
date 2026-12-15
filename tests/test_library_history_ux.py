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


def test_witanime_anime_metadata_never_uses_tmdb_and_keeps_page_episode_count(tmp_path):
    from unittest.mock import patch

    import library_metadata

    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    show_id = 'sample-anime-season-4'
    show_title = 'Sample Anime Season 4'
    folder = tmp_path / 'downloads' / show_id
    folder.mkdir(parents=True)
    (folder / 'E05 - Witanime.mkv').write_bytes(b'episode 5')
    _record_wit_history(history_db, show_id, show_title, range(1, 6))
    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    manager._run_scan([{'path': str(tmp_path / 'downloads'), 'category': 'tv'}])
    item = manager.get_items()[0]

    wit_page = {
        'title': show_title, 'alt_title': 'Sample Anime', 'episodes': [1, 2, 3, 4, 5],
        'declared': 20, 'rating': '8.2', 'poster': 'https://images.witanime.site/sample.jpg',
    }
    with patch('library_metadata.resolve_anime', return_value=None), \
         patch('library_metadata.fetch_anime_episode_timeline', return_value={}), \
         patch('library_metadata.resolve_tv_show', side_effect=AssertionError('TMDB must not be used for anime')), \
         patch('library_metadata.fetch_tv_show_details', side_effect=AssertionError('TMDB must not be used for anime')), \
         patch('library_metadata.fetch_episode_titles', side_effect=AssertionError('TMDB must not be used for anime')), \
         patch('wit_search.load_anime', return_value=wit_page):
        result = manager.enrich_metadata(item['id'], include_episode_titles=True)

    assert result['ok'] is True
    refreshed = manager.get_item(item['id'])
    assert refreshed['rating'] == 8.2
    assert refreshed['tmdb_id'] == 0
    assert refreshed['metadata_source'] == 'witanime'
    assert refreshed['season_count'] == 1
    assert refreshed['missing_count'] == 19
    episodes = manager.get_item_episodes(item['id'])
    assert len(episodes) == 20
    assert {episode['season_number'] for episode in episodes} == {1}
    assert episodes[4]['download_state'] == 'on_disk'
    assert episodes[5]['download_state'] == 'not_downloaded'


def test_deleting_episode_keeps_completed_record_and_library_title(tmp_path):
    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    show_id = 'solo-leveling'
    show_title = 'Solo Leveling'
    folder = tmp_path / 'downloads' / show_id
    folder.mkdir(parents=True)
    video = folder / 'E01 - Solo Leveling.mkv'
    video.write_bytes(b'episode 1')
    _record_wit_history(history_db, show_id, show_title, [1])

    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    manager._run_scan([{'path': str(tmp_path / 'downloads'), 'category': 'anime'}])
    item = manager.get_items()[0]
    episode = manager.get_item_episodes(item['id'])[0]
    result = manager.delete_episode(item['id'], episode['id'])

    assert result['ok'] is True
    assert not video.exists()
    items = manager.get_items()
    assert len(items) == 1
    assert items[0]['title'] == show_title
    assert items[0]['downloaded_episodes'] == 0
    assert items[0]['status'] == 'complete'
    remaining = manager.get_item_episodes(item['id'])
    assert len(remaining) == 1
    assert remaining[0]['download_state'] == 'downloaded_before'

    # The next scan must keep the completed title even though its last local
    # video file has gone; the History record is now its source of truth.
    manager._run_scan([{'path': str(tmp_path / 'downloads'), 'category': 'anime'}])
    after_rescan = manager.get_items()
    assert len(after_rescan) == 1
    assert after_rescan[0]['status'] == 'complete'
    assert manager.get_item_episodes(item['id'])[0]['download_state'] == 'downloaded_before'


def test_history_only_witanime_title_uses_declared_episode_count_without_tmdb(tmp_path):
    from unittest.mock import patch

    import library_metadata

    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    _record_wit_history(history_db, 'history-only-anime', 'History Only Anime', [1, 3])
    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    wit_page = {
        'title': 'History Only Anime', 'alt_title': '', 'episodes': [1, 3],
        'declared': 4, 'rating': '7.9', 'poster': 'https://images.witanime.site/poster.jpg',
    }
    with patch('wit_search.load_anime', return_value=wit_page), \
         patch('library_metadata.resolve_anime', return_value=None), \
         patch('library_metadata.resolve_tv_show', side_effect=library_metadata.LibraryMetadataError('No TMDB', 'no_credentials')):
        result = manager.enrich_history_metadata('wit', 'history-only-anime', 'History Only Anime', 'anime')

    assert result['ok'] is True
    assert result['item']['rating'] == 7.9
    assert len(result['episodes']) == 4
    assert [episode['download_state'] for episode in result['episodes']] == [
        'downloaded_before', 'not_downloaded', 'downloaded_before', 'not_downloaded'
    ]


def test_cached_anime_episode_titles_strip_parent_name_and_decode_entities():
    aliases = ['Re:ZERO ~Starting Break Time From Zero~', 'Re:ZERO']
    assert LibraryManager._clean_provider_episode_title(
        'Re:ZERO ~Starting Break Time From Zero~ World 2-&#x34;', aliases
    ) == 'World 2-4'
    assert LibraryManager._clean_provider_episode_title(
        'Re:ZERO: The Day of the Battle', aliases
    ) == 'The Day of the Battle'
    assert LibraryManager._clean_provider_episode_title(
        'The Day of the Battle', aliases
    ) == 'The Day of the Battle'


def test_witanime_season_title_selects_its_own_tenrai_entry_not_franchise_root(tmp_path):
    from unittest.mock import patch

    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    db.init_db(library_db)
    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    conn = db.get_connection(library_db)
    try:
        conn.execute(
            "INSERT INTO library_items (category,title,folder_path,last_scanned,history_source,history_show_id) "
            "VALUES ('anime','Re:Zero 4th Season',?,1,'wit','rezero-4th-season')",
            (str(tmp_path / 'ReZero'),),
        )
        item_id = conn.execute('SELECT id FROM library_items').fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    relations = [
        {'title': 'Re:Zero Season 1', 'kind': 'series', 'relation': 'PREQUEL', 'season_number': 1, 'mal_id': 1, 'anilist_id': 11, 'episodes': 25, 'year': 2016},
        {'title': 'Re:Zero Season 2', 'kind': 'series', 'relation': 'SEQUEL', 'season_number': 2, 'mal_id': 2, 'anilist_id': 22, 'episodes': 25, 'year': 2020},
        {'title': 'Re:Zero Season 3', 'kind': 'series', 'relation': 'SEQUEL', 'season_number': 3, 'mal_id': 3, 'anilist_id': 33, 'episodes': 16, 'year': 2024},
        {'title': 'Re:Zero Season 4', 'kind': 'series', 'relation': 'SEQUEL', 'season_number': 4, 'mal_id': 4, 'anilist_id': 44, 'episodes': 16, 'year': 2026},
        {'title': 'Memory Snow', 'kind': 'movie', 'relation': 'SIDE_STORY', 'format': 'MOVIE', 'year': 2018},
    ]
    resolved = {'mal_id': 1, 'anilist_id': 11, 'title': 'Re:Zero', 'episodes': 50, 'rating': 8.4,
                'year': 2016, 'poster_url': 'https://anilist.example/rezero.jpg',
                'metadata_source': 'tenrai+anilist', 'relations': relations}
    calls = []
    def episode_titles(mal_id):
        calls.append(mal_id)
        return {n: {'title': f'Season 4 Episode {n}', 'rating': 4.5, 'rating_scale': 5}
                for n in range(1, 17)}
    wit_page = {'title': 'Re:Zero 4th Season', 'alt_title': '', 'episodes': list(range(1, 17)),
                'declared': 16, 'rating': '8.2', 'poster': ''}
    with patch('wit_search.load_anime', return_value=wit_page), \
         patch('library_metadata.resolve_anime', return_value=resolved), \
         patch('library_metadata.fetch_anime_episode_titles', side_effect=episode_titles), \
         patch('library_metadata.fetch_anime_episode_timeline', side_effect=AssertionError('anime seasons must use their own MAL timelines')), \
         patch('library_metadata.resolve_tv_show', side_effect=AssertionError('TMDB must not be used for anime')), \
         patch('library_metadata.fetch_episode_titles', side_effect=AssertionError('TMDB must not be used for anime')):
        result = manager.enrich_metadata(item_id, include_episode_titles=True)
    assert result['ok'] is True
    item = manager.get_item(item_id)
    # The primary Witanime season is fetched first. Related franchise seasons
    # are loaded in parallel, so their completion order is intentionally free.
    assert calls[0] == 4
    assert sorted(calls[1:]) == [1, 2, 3]
    assert item['tmdb_id'] == 0
    assert item['mal_id'] == 4
    assert item['season_count'] == 4
    assert next(x for x in item['anime_relations'] if x['season_number'] == 4)['is_current'] is True
    episodes = manager.get_item_episodes(item_id)
    assert len(episodes) == 82  # all franchise seasons are listed, even without local files
    assert {ep['season_number'] for ep in episodes} == {1, 2, 3, 4}
    assert next(ep for ep in episodes if ep['season_number'] == 4 and ep['episode_number'] == 1)['episode_title'] == 'Season 4 Episode 1'
