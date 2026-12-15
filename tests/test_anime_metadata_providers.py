"""Offline regression tests for Tenrai/MAL and AniList anime metadata."""

import pytest

import library_metadata


def test_resolve_anime_combines_tenrai_and_anilist_fields(monkeypatch):
    library_metadata._anime_cache.clear()
    tenrai = {
        "data": [{
            "mal_id": 33142,
            "title": "Re:Zero kara Hajimeru Kyuukei Jikan (Break Time)",
            "title_english": "Re:ZERO ~Starting Break Time From Zero~",
            "title_japanese": "Re:ゼロから始める休憩時間",
            "title_synonyms": ["Re:Zero Break Time"],
            "year": 2016,
            "episodes": 11,
            "score": 6.67,
            "images": {"webp": {"large_image_url": "https://cdn.myanimelist.net/break-time.webp"}},
        }]
    }
    monkeypatch.setattr(library_metadata, "_provider_get", lambda url, params=None: tenrai)
    monkeypatch.setattr(library_metadata, "_fetch_anilist_by_mal", lambda mal_id: {
        "id": 145678, "idMal": mal_id,
        "title": {"english": "Re:ZERO ~Starting Break Time From Zero~", "romaji": "Re:Zero Break Time"},
        "coverImage": {"extraLarge": "https://s4.anilist.co/file/anilistcdn/cover.jpg"},
        "averageScore": 81, "episodes": 11, "startDate": {"year": 2016},
        "relations": {"edges": [{
            "relationType": "SEQUEL",
            "node": {"id": 145679, "idMal": 34111, "type": "ANIME",
                    "title": {"english": "Re:PETIT ~Starting Life in Another World From PETIT~"},
                    "coverImage": {"large": "https://s4.anilist.co/file/anilistcdn/re-petit.jpg"}},
        }]},
    })

    result = library_metadata.resolve_anime("Re:ZERO ~Starting Break Time From Zero~")

    assert result["mal_id"] == 33142
    assert result["anilist_id"] == 145678
    assert result["rating"] == 6.7  # MAL/Tenrai anime score, on a 10-point scale
    assert result["poster_url"] == "https://s4.anilist.co/file/anilistcdn/cover.jpg"
    assert result["relations"][0]["mal_id"] == 34111
    assert result["relations"][0]["relation"] == "SEQUEL"


def test_episode_timeline_joins_related_short_series_only_when_site_count_needs_it(monkeypatch):
    calls = []

    def episodes(mal_id):
        calls.append(mal_id)
        if mal_id == 33142:
            return {number: {"title": f"Break Time {number}", "rating": 4.2, "rating_scale": 5}
                    for number in range(1, 12)}
        if mal_id == 34111:
            return {number: {"title": f"Re:PETIT {number}", "rating": 4.5, "rating_scale": 5}
                    for number in range(1, 15)}
        raise AssertionError(mal_id)

    monkeypatch.setattr(library_metadata, "fetch_anime_episode_titles", episodes)
    anime = {"mal_id": 33142, "relations": [
        {"mal_id": 34111, "relation": "SEQUEL", "title": "Re:PETIT"},
        {"mal_id": 999, "relation": "PARENT", "title": "Main Re:Zero"},
    ]}

    short_timeline = library_metadata.fetch_anime_episode_timeline(anime, minimum_count=11)
    assert len(short_timeline) == 11
    assert calls == [33142]

    calls.clear()
    combined = library_metadata.fetch_anime_episode_timeline(anime, minimum_count=19)
    assert list(combined) == list(range(1, 20))
    assert combined[1]["title"] == "Break Time 1"
    assert combined[11]["title"] == "Break Time 11"
    assert combined[12]["title"] == "Re:PETIT 1"
    assert combined[19]["title"] == "Re:PETIT 8"
    assert calls == [33142, 34111]


def test_tenrai_episode_scores_keep_their_five_point_scale(monkeypatch):
    library_metadata._anime_cache.clear()
    monkeypatch.setattr(library_metadata, "_provider_get", lambda url, params=None: {
        "pagination": {"has_next_page": False},
        "data": [{
            "mal_id": 1, "title": "World 1-1", "title_romanji": "World 1-1",
            "score": 4.6, "aired": "2016-04-08T00:00:00+00:00", "filler": False, "recap": False,
        }],
    })

    result = library_metadata.fetch_anime_episode_titles(33142)

    assert result[1]["title"] == "World 1-1"
    assert result[1]["rating"] == 4.6
    assert result[1]["rating_scale"] == 5
    assert result[1]["source"] == "tenrai"


def test_recommendations_merge_tenrai_and_anilist_without_duplicate_mal_ids(monkeypatch):
    library_metadata._anime_cache.clear()

    def provider_get(url, params=None):
        return {"data": [
            {"entry": {"mal_id": 100, "title": "Recommendation A", "images": {"jpg": {"large_image_url": "https://cdn.myanimelist.net/a.jpg"}}}, "votes": 8},
            {"entry": {"mal_id": 200, "title": "Recommendation B", "images": {"jpg": {"large_image_url": "https://cdn.myanimelist.net/b.jpg"}}}, "votes": 5},
        ]}

    def anilist_graphql(query, variables, cache_key):
        return {"Media": {"recommendations": {"nodes": [
            {"rating": 40, "mediaRecommendation": {
                "id": 900, "idMal": 100, "title": {"english": "Recommendation A"},
                "coverImage": {"large": "https://s4.anilist.co/file/a.jpg"},
                "averageScore": 85, "startDate": {"year": 2020},
            }},
            {"rating": 55, "mediaRecommendation": {
                "id": 901, "idMal": 300, "title": {"english": "Recommendation C"},
                "coverImage": {"large": "https://s4.anilist.co/file/c.jpg"},
                "averageScore": 90, "startDate": {"year": 2022},
            }},
        ]}}}

    monkeypatch.setattr(library_metadata, "_provider_get", provider_get)
    monkeypatch.setattr(library_metadata, "_anilist_graphql", anilist_graphql)
    result = library_metadata.fetch_anime_recommendations(33142, 145678)

    assert [item["title"] for item in result] == ["Recommendation A", "Recommendation B", "Recommendation C"]
    assert result[0]["source"] == "Tenrai / MyAnimeList"
    assert result[2]["source"] == "AniList"
    assert result[2]["rating"] == 9.0


def test_resolve_anime_uses_tenrai_relations_when_anilist_relations_are_unavailable(monkeypatch):
    library_metadata._anime_cache.clear()

    def provider_get(url, params=None):
        if url.endswith('/anime'):
            return {'data': [{
                'mal_id': 33142, 'title': 'Re:Zero Break Time', 'title_english': 'Re:ZERO Break Time',
                'year': 2016, 'episodes': 11, 'score': 6.7,
            }]}
        if url.endswith('/anime/33142/relations'):
            return {'data': [{
                'relation': 'Sequel',
                'entry': [{'mal_id': 34111, 'type': 'anime', 'name': 'Re:PETIT'}],
            }]}
        raise AssertionError(url)

    monkeypatch.setattr(library_metadata, '_provider_get', provider_get)
    monkeypatch.setattr(library_metadata, '_fetch_anilist_by_mal', lambda _mal_id: None)

    result = library_metadata.resolve_anime('Re:ZERO Break Time')

    assert result['mal_id'] == 33142
    assert result['metadata_source'] == 'tenrai'
    assert result['relations'] == [{'mal_id': 34111, 'title': 'Re:PETIT', 'relation': 'SEQUEL'}]


def test_witanime_page_count_caps_combined_anime_timeline_and_keeps_episode_score_scale(tmp_path, monkeypatch):
    import db
    from library_manager import LibraryManager

    library_db = tmp_path / 'library.sqlite3'
    history_db = tmp_path / 'history.sqlite3'
    downloads = tmp_path / 'downloads'
    show_id = 'rezero-break-time'
    folder = downloads / show_id
    folder.mkdir(parents=True)
    (folder / 'E07 - Witanime.mkv').write_bytes(b'episode 7')
    db.init_db(library_db)
    for number in range(1, 8):
        db.record_download('wit', show_id, 'Re:ZERO Starting Break Time From Zero', 1, number,
                           str(number), media_type='anime', db_path=history_db)

    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    manager._run_scan([{'path': str(downloads), 'category': 'tv'}])
    item = manager.get_items()[0]

    anime = {
        'mal_id': 33142, 'anilist_id': 145678, 'episodes': 11,
        'rating': 6.7, 'poster_url': 'https://s4.anilist.co/file/cover.jpg',
        'metadata_source': 'tenrai+anilist',
        'relations': [{'mal_id': 34111, 'title': 'Re:PETIT', 'relation': 'SEQUEL'}],
    }
    timeline = {
        number: {
            'title': f'Break Time {number}' if number <= 11 else f'Re:PETIT {number - 11}',
            'rating': 4.4, 'rating_scale': 5,
            'source': 'tenrai' if number <= 11 else 'tenrai_related',
        }
        for number in range(1, 20)
    }
    from unittest.mock import patch
    with patch('wit_search.load_anime', return_value={
        'title': 'Re:ZERO Starting Break Time From Zero', 'alt_title': 'Re:ZERO Break Time',
        'episodes': list(range(1, 20)), 'declared': 19,
        'rating': '8.0', 'poster': '',
    }), patch('library_metadata.resolve_anime', return_value=anime), \
         patch('library_metadata.fetch_anime_episode_timeline', return_value=timeline) as fetch_timeline, \
         patch('library_metadata.resolve_tv_show', return_value=None):
        result = manager.enrich_metadata(item['id'], include_episode_titles=True, force=True)

    assert result['ok'] is True
    fetch_timeline.assert_called_once_with(anime, 19)
    refreshed = manager.get_item(item['id'])
    assert refreshed['total_episodes'] == 19
    assert refreshed['rating'] == 6.7
    assert refreshed['poster_url'] == 'https://s4.anilist.co/file/cover.jpg'
    episodes = manager.get_item_episodes(item['id'])
    assert len(episodes) == 19
    assert episodes[0]['episode_title'] == 'Break Time 1'
    assert episodes[10]['episode_title'] == 'Break Time 11'
    assert episodes[11]['episode_title'] == 'Re:PETIT 1'
    assert episodes[18]['episode_title'] == 'Re:PETIT 8'
    # Tenrai episode polls are 0-5; the library stores every rating on the 10-point scale (4.4/5 -> 8.8/10).
    assert episodes[18]['rating'] == pytest.approx(8.8)
    assert episodes[18]['rating_scale'] == 10
    assert episodes[18]['metadata_source'] == 'tenrai_related'


def test_resolve_anime_builds_numbered_season_chain_and_separates_movies(monkeypatch):
    library_metadata._anime_cache.clear()
    monkeypatch.setattr(library_metadata, '_provider_get', lambda url, params=None: {'data': [{
        'mal_id': 100, 'title': 'Example Anime Season 2', 'title_english': 'Example Anime Season 2',
        'year': 2022, 'episodes': 12, 'score': 8.1,
    }]})
    root = {
        'id': 200, 'idMal': 100, 'format': 'TV', 'episodes': 12,
        'title': {'english': 'Example Anime Season 2'}, 'startDate': {'year': 2022},
        'relations': {'edges': [
            {'relationType': 'PREQUEL', 'node': {'id': 199, 'idMal': 99, 'type': 'ANIME', 'format': 'TV', 'episodes': 12, 'startDate': {'year': 2019}, 'title': {'english': 'Example Anime Season 1'}}},
            {'relationType': 'SIDE_STORY', 'node': {'id': 300, 'idMal': 300, 'type': 'ANIME', 'format': 'MOVIE', 'episodes': 1, 'startDate': {'year': 2021}, 'title': {'english': 'Example Anime Movie'}, 'coverImage': {'large': 'https://img.example/movie.jpg'}, 'averageScore': 84}},
        ]},
    }
    season_one = {
        'id': 199, 'idMal': 99, 'format': 'TV', 'episodes': 12,
        'title': {'english': 'Example Anime Season 1'}, 'startDate': {'year': 2019},
        'relations': {'edges': []},
    }
    monkeypatch.setattr(library_metadata, '_fetch_anilist_by_mal', lambda _id: root)
    monkeypatch.setattr(library_metadata, '_fetch_anilist_by_ids', lambda ids: {199: season_one} if 199 in ids else {})
    result = library_metadata.resolve_anime('Example Anime Season 2')
    seasons = [x for x in result['relations'] if x.get('season_number')]
    movies = [x for x in result['relations'] if x.get('kind') == 'movie']
    assert [(x['season_number'], x['title']) for x in seasons] == [
        (1, 'Example Anime Season 1'), (2, 'Example Anime Season 2')]
    assert [x['title'] for x in movies] == ['Example Anime Movie']
    assert movies[0]['poster'] == 'https://img.example/movie.jpg'
    assert movies[0]['rating'] == 8.4


def test_tmdb_and_anime_searches_use_separate_catalogues(monkeypatch):
    from types import SimpleNamespace
    import app_backend

    api = app_backend.Api.__new__(app_backend.Api)
    updates = []
    api.settings = SimpleNamespace(update=lambda value: updates.append(value))
    tmdb_response = {'results': [{'title': 'Re:Zero (TV)', 'media_type': 'tv'}], 'total': 1}
    monkeypatch.setattr(app_backend.tmdb_client, 'search', lambda _query: tmdb_response)
    result = api.tmdb_search('Re:Zero', check_anime=True)
    assert result['ok'] is True
    assert result['results'] == tmdb_response['results']
    assert 'anime_direct' not in result

    anime_response = {
        'tenrai': [{'title': 'Re:Zero', 'source': 'Tenrai / MyAnimeList'}],
        'anilist': [{'title': 'Re:Zero', 'source': 'AniList'}], 'errors': [],
    }
    monkeypatch.setattr(library_metadata, 'search_anime_catalogues', lambda _query: anime_response)
    anime_result = api.anime_search('Re:Zero')
    assert anime_result['ok'] is True
    assert anime_result['tenrai'] == anime_response['tenrai']
    assert anime_result['anilist'] == anime_response['anilist']


def test_anime_season_without_files_still_lists_full_episode_catalogue(tmp_path):
    import json
    import db
    from library_manager import LibraryManager

    library_db = tmp_path / 'library.sqlite3'
    db.init_db(library_db)
    manager = LibraryManager(db_path=library_db, history_db_path=tmp_path / 'history.sqlite3')
    folder = tmp_path / 'anime'
    folder.mkdir()
    conn = db.get_connection(library_db)
    try:
        conn.execute("INSERT INTO library_items (category,title,folder_path,last_scanned) VALUES ('anime','Example Anime',?,1)", (str(folder),))
        item_id = conn.execute('SELECT id FROM library_items').fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    conn = db.get_connection(library_db)
    try:
        conn.execute(
            "UPDATE library_items SET category='anime', anime_tmdb_season=2, anime_relations_json=? WHERE id=?",
            (json.dumps([
                {'season_number': 1, 'episodes': 12, 'title': 'Example Season 1', 'kind': 'series'},
                {'season_number': 2, 'episodes': 3, 'title': 'Example Season 2', 'kind': 'series', 'is_current': True},
            ]), item_id),
        )
        conn.execute(
            "INSERT INTO library_episode_metadata (item_id,season,episode,title,source,updated_at) VALUES (?,?,?,?,?,?)",
            (item_id, 2, 1, 'The Beginning', 'tenrai', 1),
        )
        conn.execute(
            "INSERT INTO library_episode_metadata (item_id,season,episode,title,source,updated_at) VALUES (?,?,?,?,?,?)",
            (item_id, 2, 2, 'A New Journey', 'tenrai', 1),
        )
        conn.commit()
    finally:
        conn.close()

    episodes = manager.get_item_episodes(item_id)
    season_two = [episode for episode in episodes if episode['season_number'] == 2]
    assert [episode['episode_number'] for episode in season_two] == [1, 2, 3]
    assert all(episode['download_state'] == 'not_downloaded' for episode in season_two)
    assert [episode['episode_title'] for episode in season_two] == ['The Beginning', 'A New Journey', '']
