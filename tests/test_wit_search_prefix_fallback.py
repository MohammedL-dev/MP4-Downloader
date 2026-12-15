"""Regression tests ensuring WitAnime searches preserve the exact user query."""
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import pytest
import wit_search


EMPTY = "<html><body>عذرًا، لم يتم العثور على محتوى</body></html>"
FOUND = (
    '<html><div data-preview-card><a href="https://witanime.site/anime/parasyte">'
    '<h3>Parasyte</h3></a></div></html>'
)


def setup_function():
    wit_search._search_cache.clear()


def test_confirmed_no_results_does_not_retry_a_shorter_prefix():
    calls = []

    def fake_fetch(url, _deadline=None):
        query = parse_qs(urlparse(url).query).get("q", [""])[0]
        calls.append(query)
        return EMPTY

    with patch("wit_search.fetch_html", side_effect=fake_fetch):
        result = wit_search.search("Parasyte")

    assert result["query"] == "Parasyte"
    assert result["results"] == []
    assert result["zero_confirmed"] is True
    assert calls == ["Parasyte"]


def test_timeout_is_reported_without_prefix_retries():
    calls = []

    def fake_fetch(url, _deadline=None):
        query = parse_qs(urlparse(url).query).get("q", [""])[0]
        calls.append(query)
        raise wit_search.SiteError("timeout", "timeout")

    with patch("wit_search.fetch_html", side_effect=fake_fetch):
        with pytest.raises(wit_search.SiteError, match="timeout"):
            wit_search.search("promise")

    assert calls == ["promise"]


def test_long_successful_query_is_sent_and_returned_unchanged():
    calls = []

    def fake_fetch(url, _deadline=None):
        calls.append(parse_qs(urlparse(url).query).get("q", [""])[0])
        return FOUND

    with patch("wit_search.fetch_html", side_effect=fake_fetch):
        result = wit_search.search("Parasyte")

    assert result["query"] == "Parasyte"
    assert result["results"][0]["slug"] == "parasyte"
    assert calls == ["Parasyte"]


def test_short_queries_keep_the_single_request_behavior():
    with patch("wit_search.fetch_html", return_value=FOUND) as fetch:
        result = wit_search.search("prom")

    assert result["results"][0]["slug"] == "parasyte"
    fetch.assert_called_once()


def test_long_query_is_not_rejected_by_an_arbitrary_length_cap():
    query = ("A Very Long Anime Search Query " * 6).strip()
    with patch("wit_search.fetch_html", return_value=FOUND) as fetch:
        result = wit_search.search(query)

    assert result["query"] == query
    assert fetch.call_count == 1
    assert parse_qs(urlparse(fetch.call_args.args[0]).query)["q"] == [query]
