# 03.12.26 - 1Waves: TMDB-backed film/series catalog.

from __future__ import annotations

from StreamingCommunity.services._base import Entries, EntriesManager
from StreamingCommunity.services._base.site_search_manager import (
    base_process_search_result,
    base_search,
)

# Internal utilities
from StreamingCommunity.utils import TVShowManager
from StreamingCommunity.utils.console.shared import console

# Logic
from .downloader import download_film, download_series, stream_film, stream_series
from .scrapper import search_titles

# Variable
indice = 27
_useFor = "Film_Serie"

entries_manager = EntriesManager()
table_show_manager = TVShowManager()


def title_search(query: str) -> int:
    """Fill ``entries_manager`` with the 1Waves search results."""
    entries_manager.clear()
    table_show_manager.clear()

    results = search_titles(query)
    for payload in results:
        entries_manager.add(Entries(**payload))

    if results:
        console.print(f"[green]1Waves: {len(results)} result(s) found")
    return len(results)


def process_search_result(select_title, selections=None, scrape_serie=None):
    import os

    streaming_mode = os.environ.get("STREAMING_MODE") == "1"

    return base_process_search_result(
        select_title=select_title,
        download_film_func=stream_film if streaming_mode else download_film,
        download_series_func=stream_series if streaming_mode else download_series,
        media_search_manager=entries_manager,
        table_show_manager=table_show_manager,
        selections=selections,
        scrape_serie=scrape_serie,
    )


def search(
    string_to_search: str | None = None,
    get_onlyDatabase: bool = False,
    direct_item: dict | None = None,
    selections: dict | None = None,
    scrape_serie=None,
):
    return base_search(
        title_search_func=title_search,
        process_result_func=process_search_result,
        media_search_manager=entries_manager,
        table_show_manager=table_show_manager,
        site_name="1Waves",
        string_to_search=string_to_search,
        get_onlyDatabase=get_onlyDatabase,
        direct_item=direct_item,
        selections=selections,
        scrape_serie=scrape_serie,
    )
