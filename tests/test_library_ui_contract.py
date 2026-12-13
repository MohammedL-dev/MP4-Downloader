from pathlib import Path


def test_history_card_uses_shared_title_page_and_no_legacy_dialog():
    app = Path(__file__).resolve().parents[1] / "ui" / "app.js"
    html = Path(__file__).resolve().parents[1] / "ui" / "index.html"
    js_source = app.read_text(encoding="utf-8")
    html_source = html.read_text(encoding="utf-8")
    assert 'data-act="histdetail"' in js_source
    assert "histdetail(el) { const g = (S.history.groups || [])[+el.dataset.gi]; if (g) openHistoryTitleInLibrary(g); }" in js_source
    assert "item.historyOrigin ? 'histback'" in js_source
    assert "openLibraryTitle(item.id, false, true)" in js_source
    assert "function libTitleShellHtml(item)" in js_source
    assert "historyDlg" not in js_source
    assert "historyDlg" not in html_source


def test_library_shows_future_episode_status_and_watchlist_episode_numbers():
    app = Path(__file__).resolve().parents[1] / "ui" / "app.js"
    source = app.read_text(encoding="utf-8")
    assert "Not downloaded yet" in source
    assert "Not aired yet" in source
    assert "New: ${esc(newText" in source
    assert "${wlEpisodeText(r.new_episodes)" in source


def test_anime_movies_have_a_tab_next_to_season_tabs():
    app = Path(__file__).resolve().parents[1] / "ui" / "app.js"
    source = app.read_text(encoding="utf-8")
    assert "filter(x => x && x.kind === 'movie'" in source
    assert 'data-act="libmovies"' in source
    assert "S.libraryTitleView.tab = 'movies'" in source
    assert "if (v.tab === 'movies')" in source
    assert "No related movies found." in source


def test_anime_movies_render_poster_cards_with_metadata():
    app = Path(__file__).resolve().parents[1] / "ui" / "app.js"
    css = Path(__file__).resolve().parents[1] / "ui" / "styles.css"
    js_source = app.read_text(encoding="utf-8")
    css_source = css.read_text(encoding="utf-8")
    assert 'class="lt-movie-card"' in js_source
    assert 'class="lt-movie-poster"' in js_source
    assert 'alt="Poster for ${esc(title)}"' in js_source
    assert 'lt-movie-meta-chip' in js_source
    assert "if (movies.length) loadPosters();" in js_source
    assert "#view-library .lt-movie-grid" in css_source
    assert ".lt-movie-poster > img" in css_source
    assert ".lt-movie-title" in css_source
