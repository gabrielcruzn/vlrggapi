from api.scrapers.search import (
    _extract_id_from_search_href,
    _infer_type_from_href,
    _parse_search_results,
)
from utils.html_parsers import parse_html


def test_search_parser_reads_current_team_result_markup():
    html = parse_html(
        """
        <div class="wf-card mod-flush">
          <a class="sr-row" href="/team/6961/loud">
            <img class="sr-thumb" src="//owcdn.net/img/loud.png">
            <span class="sr-main">
              <span class="sr-title"><span class="sr-name">LOUD</span></span>
            </span>
            <span class="sr-count"><b>123</b> matches played</span>
          </a>
        </div>
        """
    )

    results = _parse_search_results(html)

    assert results["teams"] == [
        {
            "id": "6961",
            "name": "LOUD",
            "img": "https://owcdn.net/img/loud.png",
            "description": "123 matches played",
            "tag": "",
        }
    ]


def test_search_parser_keeps_legacy_result_markup():
    html = parse_html(
        """
        <div class="wf-card">
          <a class="search-item" href="/search/r/team/16647/idx">
            <span class="search-item-title">Paper Rex<span>PRX</span></span>
            <span class="search-item-desc">Singapore</span>
            <span class="search-item-thumb"><img src="/logo.png"></span>
          </a>
        </div>
        """
    )

    results = _parse_search_results(html)

    assert results["teams"][0]["id"] == "16647"
    assert results["teams"][0]["name"] == "Paper Rex"
    assert results["teams"][0]["tag"] == "PRX"
    assert results["teams"][0]["description"] == "Singapore"


def test_search_url_helpers_support_current_and_legacy_links():
    assert _infer_type_from_href("/team/6961/loud") == "team"
    assert _infer_type_from_href("/search/r/player/9/idx") == "player"
    assert _extract_id_from_search_href("/team/6961/loud") == "6961"
    assert _extract_id_from_search_href("/search/r/player/9/idx") == "9"
