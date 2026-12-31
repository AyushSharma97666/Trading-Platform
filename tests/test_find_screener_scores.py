from unittest.mock import MagicMock

import find_screener_scores as fss


def fake_session(payload: list[dict]) -> MagicMock:
    session = MagicMock()
    session.get.return_value.json.return_value = payload
    return session


def test_normalize_ignores_suffix_case_and_punctuation() -> None:
    assert fss.normalize_company_name("Divi's Laboratories Ltd.") == fss.normalize_company_name(
        "Divis Laboratories Ltd"
    )
    assert fss.normalize_company_name("The Federal Bank Ltd.") == "federal bank"


def test_search_query_strips_ltd_suffix() -> None:
    assert fss.search_query("Laurus Labs Ltd.") == "Laurus Labs"
    assert fss.search_query("Indian Bank") == "Indian Bank"


def test_normalize_treats_and_as_ampersand() -> None:
    assert fss.normalize_company_name("Lotus Eye Hospital And Institute Ltd.") == (
        fss.normalize_company_name("Lotus Eye Hospital & Institute Ltd")
    )


def test_candidate_queries_clean_then_shorten() -> None:
    assert fss.candidate_queries("Dr. Reddy's Laboratories Ltd.") == [
        "Dr. Reddy's Laboratories", "Dr Reddys Laboratories", "Dr Reddys",
    ]
    assert fss.cleaned_query("The Federal Bank Ltd.") == "Federal Bank"
    assert fss.cleaned_query("One97 Communications Ltd.") == "One 97 Communications"
    assert fss.cleaned_query("NGL Fine-Chem Ltd.") == "NGL Fine Chem"


def test_find_falls_back_to_next_query() -> None:
    session = MagicMock()
    session.get.return_value.json.side_effect = [
        [],
        [{"id": 7, "name": "Federal Bank Ltd", "url": "/company/FEDERALBNK/consolidated/"}],
    ]
    searcher = fss.ScreenerSymbolSearch(session=session)
    assert searcher.find("The Federal Bank Ltd.") == fss.SymbolMatch("FEDERALBNK", "Federal Bank Ltd")


def test_find_returns_first_company_result() -> None:
    searcher = fss.ScreenerSymbolSearch(session=fake_session([
        {"id": 1, "name": "Cian Healthcare Ltd", "url": "/company/542678/consolidated/"},
        {"id": None, "name": "Search everywhere: Cian", "url": "/full-text-search/?q=Cian"},
    ]))
    assert searcher.find("Cian Healthcare Ltd.") == fss.SymbolMatch("542678", "Cian Healthcare Ltd")


def test_find_returns_none_when_only_full_text_entry() -> None:
    searcher = fss.ScreenerSymbolSearch(session=fake_session([
        {"id": None, "name": "Search everywhere: xyz", "url": "/full-text-search/?q=xyz"},
    ]))
    assert searcher.find("xyz") is None
