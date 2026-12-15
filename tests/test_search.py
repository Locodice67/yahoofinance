"""Tests for the Yahoo Finance search helpers."""

import asyncio
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

try:
    import aiohttp
except ImportError:  # pragma: no cover - aiohttp is present in HA
    aiohttp = None

from custom_components.yahoofinance.search import (
    MARKET_ALIASES,
    SearchResult,
    async_search_yahoo,
    format_result_label,
    parse_search_payload,
    resolve_search_query,
)


def test_market_aliases_normalized_lookup() -> None:
    """Aliases match regardless of case, accents and surrounding spaces."""
    assert resolve_search_query("japon") == "Nikkei 225"
    assert resolve_search_query("  JAPON  ") == "Nikkei 225"
    assert resolve_search_query("Japan") == "Nikkei 225"
    assert resolve_search_query("Tokyo") == "Nikkei 225"
    assert resolve_search_query("paris") == "CAC 40"
    assert resolve_search_query(" France ") == "CAC 40"
    assert resolve_search_query("allemagne") == "DAX"
    assert resolve_search_query("usa") == "S&P 500"
    assert resolve_search_query("États-Unis") == "S&P 500"
    assert resolve_search_query("ETATS UNIS") == "S&P 500"
    assert resolve_search_query("Hong Kong") == "Hang Seng Index"
    assert resolve_search_query("chine") == "Shanghai Composite"
    assert resolve_search_query("Angleterre") == "FTSE 100"
    assert resolve_search_query("Royaume-Uni") == "FTSE 100"
    assert resolve_search_query("EUROPE") == "Euro Stoxx 50"
    # All alias values are non-empty Yahoo queries.
    assert all(isinstance(value, str) and value for value in MARKET_ALIASES.values())


def test_resolve_query_passthrough_and_empty() -> None:
    """Unknown queries are trimmed and passed through, empty stays empty."""
    assert resolve_search_query("  Ama  ") == "Ama"
    assert resolve_search_query("CAC 40") == "CAC 40"
    assert resolve_search_query("Apple Inc.") == "Apple Inc."
    assert resolve_search_query("") == ""
    assert resolve_search_query("   ") == ""


def test_parse_search_payload_ama_dedup_and_fallbacks() -> None:
    """Parse a simplified real 'Ama' payload, dedupe and skip invalid entries."""
    payload = {
        "quotes": [
            {
                "symbol": "AMZN",
                "shortname": "Amazon.com, Inc.",
                "longname": "Amazon.com, Inc.",
                "exchDisp": "NASDAQ",
                "exchange": "NMS",
                "typeDisp": "Equity",
                "quoteType": "EQUITY",
            },
            {
                "symbol": "AMZN",
                "shortname": "Amazon duplicate",
                "exchDisp": "NASDAQ",
                "typeDisp": "Equity",
            },
            {"shortname": "No symbol"},
            {},
            "not-a-dict",
            {
                "symbol": "  ",
                "shortname": "Blank symbol",
            },
            {
                "symbol": "AMZ.DE",
                "longname": "Amazon.com, Inc.",
                "exchange": "GER",
                "quoteType": "EQUITY",
            },
        ]
    }

    results = parse_search_payload(payload)

    assert [result.symbol for result in results] == ["AMZN", "AMZ.DE"]
    assert results[0] == SearchResult(
        symbol="AMZN",
        name="Amazon.com, Inc.",
        exchange="NASDAQ",
        quote_type="Equity",
    )
    assert results[0].label == "Amazon.com, Inc. — AMZN — NASDAQ (Equity)"
    assert results[1] == SearchResult(
        symbol="AMZ.DE",
        name="Amazon.com, Inc.",
        exchange="GER",
        quote_type="EQUITY",
    )


def test_parse_search_payload_index_and_name_fallback() -> None:
    """Index results keep their label format and fallback to symbol when unnamed."""
    payload = {
        "quotes": [
            {
                "symbol": "^FCHI",
                "shortname": "CAC 40",
                "exchDisp": "Paris",
                "typeDisp": "Index",
            },
            {"symbol": "NONAME"},
        ]
    }

    results = parse_search_payload(payload)

    assert results[0].label == "CAC 40 — ^FCHI — Paris (Index)"
    assert format_result_label(results[0]) == results[0].label
    assert SearchResult("AAPL", "Apple Inc.", "NASDAQ", "Equity").label == (
        "Apple Inc. — AAPL — NASDAQ (Equity)"
    )
    assert results[1].name == "NONAME"
    assert results[1].exchange == ""
    assert results[1].quote_type == ""
    assert results[1].label == "NONAME — NONAME"


def test_parse_search_payload_empty_and_malformed() -> None:
    """Empty or malformed payloads return an empty list."""
    assert parse_search_payload({}) == []
    assert parse_search_payload({"quotes": []}) == []
    assert parse_search_payload({"quotes": None}) == []
    assert parse_search_payload({"quotes": "bad"}) == []
    assert parse_search_payload(None) == []  # type: ignore[arg-type]


class _FakeResponse:
    status = 200

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    def raise_for_status(self) -> None:
        return None

    async def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs: object) -> _FakeResponse:
        self.calls.append((url, dict(kwargs)))
        return _FakeResponse(self.payload)


def test_async_search_yahoo_url_encoding_headers_and_parse() -> None:
    """The request encodes special characters, sends UA and parses quotes."""
    payload = {
        "quotes": [
            {
                "symbol": "AMZN",
                "shortname": "Amazon.com, Inc.",
                "exchDisp": "NASDAQ",
                "typeDisp": "Equity",
            }
        ]
    }
    session = _FakeSession(payload)

    results = asyncio.run(async_search_yahoo(session, "  S&P & Co  "))

    assert [result.symbol for result in results] == ["AMZN"]
    assert len(session.calls) == 1
    url, kwargs = session.calls[0]
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "query1.finance.yahoo.com"
    assert parsed.path == "/v1/finance/search"
    assert parse_qs(parsed.query) == {
        "q": ["S&P & Co"],
        "quotesCount": ["10"],
        "newsCount": ["0"],
    }
    assert "S&P" not in url  # ampersand and spaces are URL-encoded
    headers = kwargs["headers"]
    assert "Mozilla/5.0" in headers["User-Agent"]
    timeout = kwargs["timeout"]
    if aiohttp is not None:
        assert isinstance(timeout, aiohttp.ClientTimeout)
        assert timeout.total == 10.0
    else:
        assert timeout == 10.0


def test_async_search_yahoo_timeout_float_without_aiohttp() -> None:
    """Falls back to a plain timeout when aiohttp is unavailable."""
    session = _FakeSession({"quotes": []})
    with patch.dict(sys.modules, {"aiohttp": None}):
        asyncio.run(async_search_yahoo(session, "ama"))

    assert len(session.calls) == 1
    assert session.calls[0][1]["timeout"] == 10.0


def test_async_search_yahoo_alias_and_empty_query() -> None:
    """Aliases are resolved before the request, empty queries skip HTTP."""
    session = _FakeSession({"quotes": []})

    assert asyncio.run(async_search_yahoo(session, "japon")) == []
    assert len(session.calls) == 1
    assert parse_qs(urlparse(session.calls[0][0]).query)["q"] == ["Nikkei 225"]

    assert asyncio.run(async_search_yahoo(session, "   ")) == []
    assert len(session.calls) == 1
