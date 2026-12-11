"""
Scraper for VLR.GG search results.

Uses vlr.gg's built-in search endpoint to find teams, players, events,
and series by name. Results are categorized by entity type.
"""
from urllib.parse import quote_plus, urlsplit

from utils.cache_manager import cache_manager
from utils.constants import CACHE_TTL_SEARCH, VLR_BASE_URL
from utils.error_handling import handle_scraper_errors, raise_for_upstream_status
from utils.html_parsers import extract_text_content, normalize_image_url, parse_html
from utils.http_client import fetch_with_retries, get_http_client
from utils.id_mapper import id_mapper


def _extract_id_from_search_href(href: str) -> str:
    """Extract IDs from legacy redirects and current VLR entity URLs."""
    if not href:
        return ""
    parts = [part for part in urlsplit(href).path.strip("/").split("/") if part]
    if len(parts) >= 4 and parts[:2] == ["search", "r"]:
        parts = parts[3:]
    elif parts and parts[0] in {"team", "player", "event", "events", "series"}:
        parts = parts[1:]
    return next((part for part in parts if part.isdigit()), "")


def _infer_type_from_href(href: str) -> str:
    """Infer the entity type from legacy or current VLR result links.

    /search/r/player/9/idx  → player
    /search/r/team/16647/idx → team
    /team/16647/loud         → team
    """
    if not href:
        return "unknown"
    parts = [part for part in urlsplit(href).path.strip("/").split("/") if part]
    if len(parts) >= 3 and parts[:2] == ["search", "r"]:
        entity_type = parts[2]
    elif parts:
        entity_type = parts[0]
    else:
        return "unknown"
    if entity_type == "events":
        return "event"
    if entity_type == "series":
        return "event"
    if entity_type in {"player", "team", "event"}:
        return entity_type
    return "unknown"


def _parse_search_results(html) -> dict[str, list[dict]]:
    """Parse both legacy search-item cards and current sr-row results."""
    results: dict[str, list[dict]] = {
        "players": [],
        "teams": [],
        "events": [],
    }
    seen_hrefs: set[str] = set()
    items = [*html.css(".search-item"), *html.css("a.sr-row")]

    for item in items:
        href = item.attributes.get("href", "")
        if not href or href in seen_hrefs:
            continue
        seen_hrefs.add(href)

        entity_type = _infer_type_from_href(href)
        entity_id = _extract_id_from_search_href(href)
        name_elem = item.css_first(".sr-name") or item.css_first(
            ".search-item-title"
        )
        name = extract_text_content(name_elem) if name_elem else ""
        if not entity_id or not name:
            continue

        desc_elem = (
            item.css_first(".sr-sub")
            or item.css_first(".search-item-desc")
            or item.css_first(".sr-count")
        )
        description = extract_text_content(desc_elem) if desc_elem else ""

        img_elem = item.css_first(".sr-thumb")
        if not img_elem:
            img_elem = item.css_first(".search-item-thumb img")
        image = (
            normalize_image_url(img_elem.attributes.get("src", ""))
            if img_elem
            else ""
        )

        tag = ""
        legacy_title = item.css_first(".search-item-title")
        if legacy_title:
            tag_elem = item.css_first(".search-item-title span")
            if tag_elem:
                tag = extract_text_content(tag_elem)
                if name.endswith(tag):
                    name = name[: -len(tag)].strip()

        entry = {
            "id": entity_id,
            "name": name,
            "img": image,
            "description": description,
            "tag": tag,
        }
        if entity_type == "player":
            results["players"].append(entry)
        elif entity_type == "team":
            results["teams"].append(entry)
            id_mapper.register_team(name, entity_id)
        elif entity_type == "event":
            results["events"].append(entry)
            id_mapper.register_event(name, entity_id)

    return results


@handle_scraper_errors
async def vlr_search(query: str) -> dict:
    """Search VLR.GG for teams, players, events, and series matching a query.

    Args:
        query: Search term (e.g., player name, team name, event keyword).

    Returns:
        Categorized results dict with players, teams, events keys.
    """
    async def build():
        encoded = quote_plus(query.strip())
        url = f"{VLR_BASE_URL}/search/?q={encoded}&type=all"
        client = get_http_client()
        resp = await fetch_with_retries(url, client=client)
        status = resp.status_code
        raise_for_upstream_status(status, f"search for '{query}'")

        html = parse_html(resp.text)

        results = _parse_search_results(html)

        data = {
            "data": {
                "status": status,
                "segments": {
                    "query": query.strip(),
                    "results": results,
                },
            }
        }
        return data

    return await cache_manager.get_or_create_async(
        CACHE_TTL_SEARCH, build, "search", query.strip()
    )
