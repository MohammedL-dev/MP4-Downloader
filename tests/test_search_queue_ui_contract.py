"""Source-level contract for the search, resolver and queue UI. A real browser check is still needed (see the report)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "ui" / "redesign.css").read_text(encoding="utf-8")


def test_no_search_or_open_call_can_wait_forever():
    assert "async function callTimeout(" in JS
    for api in ("wit_find", "wit_search", "wit_open", "wit_resolve", "wit_choose"):
        assert f"callTimeout('{api}'" in JS, api
        assert f"await call('{api}'" not in JS, api


def test_the_waiting_state_can_be_cancelled_and_says_when_it_is_slow():
    assert 'data-act="witcancel"' in JS and "witcancel()" in JS
    assert "WIT_SLOW_MS" in JS and "taking longer than usual" in JS


def test_recommendations_go_through_the_resolver_with_their_provider_id():
    assert "witrecommendopen(el)" in JS and "witResolveRecommendation(m)" in JS
    assert "witSearch(title)" not in JS
    assert "provider_id: String(fromAnilist" in JS


def test_unresolved_titles_show_a_candidate_list_inside_the_app():
    assert "function witChoiceHtml(" in JS and 'data-act="witchoose"' in JS
    assert "callTimeout('wit_choose'" in JS


def test_ratings_are_always_shown_out_of_ten():
    start = JS.index("function libRatingText(")
    body = JS[start:JS.index("function libPaintTitleHead")]
    assert "<small>/10</small>" in body and "<small>/5</small>" not in body and "denominator" not in body


def test_queue_knows_every_backend_status_and_reads_the_progress_snapshot():
    for status in ("pending", "running", "paused", "stopped", "needs_attention", "failed", "cancelled", "completed"):
        assert f"{status}:" in JS[JS.index("const QUEUE_STATUS"):JS.index("const QUEUE_UNFINISHED")], status
    assert "function queueProgress(item)" in JS and "item.progress && typeof item.progress === 'object'" in JS
    assert "Number(item.progress) || 0" not in JS[JS.index("async function renderQueue"):JS.index("// ---- Watchlist / History helpers")]


def test_failures_show_their_real_message():
    assert "item.error_text" in JS and 'class="queue-error"' in JS


def test_more_actions_menu_is_a_portal_with_keyboard_support_and_no_clipping_container():
    assert '<details class="queue-more">' not in JS
    assert "document.body.appendChild(m)" in JS and "setAttribute('role', 'menu')" in JS and 'role="menuitem"' in JS
    for key in ("ArrowDown", "ArrowUp", "Home", "End", "Escape"):
        assert f"'{key}'" in JS, key
    assert "aria-expanded" in JS and "aria-haspopup=\"menu\"" in JS
    assert "placement" in JS            # flips above the button near the bottom edge
    assert ".queue-panel { overflow: visible; }" in CSS
    assert 'class="panel" style="overflow-x:auto"' not in JS[JS.index("async function renderQueue"):JS.index("// ---- Watchlist / History helpers")]


def test_remove_is_confirmed_and_separate_from_deleting_files():
    block = JS[JS.index("async qremove(el)"):JS.index("qretryall(el)")]
    assert "confirmDialog" in block and "not deleted" in block.lower() or "stay on your disk" in block
    assert "queue_clear_finished" in JS
