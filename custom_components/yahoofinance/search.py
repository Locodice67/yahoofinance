"""Yahoo Finance search helpers for the config and options flows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import unicodedata
from urllib.parse import urlencode

SEARCH_ENDPOINT = "https://query1.finance.yahoo.com/v1/finance/search"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Keys are normalized with _normalize_alias_key (lowercase, no accents, spaces).
MARKET_ALIASES: dict[str, str] = {
    "japon": "Nikkei 225",
    "japan": "Nikkei 225",
    "tokyo": "Nikkei 225",
    "tokio": "Nikkei 225",
    "paris": "CAC 40",
    "france": "CAC 40",
    "allemagne": "DAX",
    "germany": "DAX",
    "frankfurt": "DAX",
    "usa": "S&P 500",
    "us": "S&P 500",
    "etats unis": "S&P 500",
    "united states": "S&P 500",
    "hong kong": "Hang Seng Index",
    "hongkong": "Hang Seng Index",
    "chine": "Shanghai Composite",
    "china": "Shanghai Composite",
    "angleterre": "FTSE 100",
    "royaume uni": "FTSE 100",
    "uk": "FTSE 100",
    "united kingdom": "FTSE 100",
    "europe": "Euro Stoxx 50",
    "euro stoxx 50": "Euro Stoxx 50",
}


def _normalize_alias_key(value: str) -> str:
    """Normalize an alias for case/accent/whitespace-insensitive lookup."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    return " ".join(
        without_accents.lower().replace("-", " ").replace("_", " ").split()
    )


def _first_text(*values: Any) -> str:
    """Return the first non-empty string value, stripped."""
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


@dataclass(frozen=True)
class SearchResult:
    """A single Yahoo Finance search result."""

    symbol: str
    name: str
    exchange: str
    quote_type: str

    @property
    def label(self) -> str:
        """Return the UI label: Nom — SYMBOLE — Place (Type)."""
        parts = [self.name or self.symbol, self.symbol]
        if self.exchange:
            parts.append(self.exchange)
        label = " — ".join(part for part in parts if part)
        if self.quote_type:
            label = f"{label} ({self.quote_type})"
        return label


def format_result_label(result: SearchResult) -> str:
    """Return the display label for a search result."""
    return result.label


def resolve_search_query(query: str) -> str:
    """Trim a query and map known market aliases to a Yahoo search term."""
    trimmed = query.strip()
    if not trimmed:
        return ""
    return MARKET_ALIASES.get(_normalize_alias_key(trimmed), trimmed)


def parse_search_payload(payload: dict) -> list[SearchResult]:
    """Parse a Yahoo Finance search payload into deduplicated results."""
    if not isinstance(payload, dict):
        return []
    quotes = payload.get("quotes")
    if not isinstance(quotes, list):
        return []

    results: list[SearchResult] = []
    seen: set[str] = set()
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        symbol = _first_text(quote.get("symbol"))
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        results.append(
            SearchResult(
                symbol=symbol,
                name=_first_text(
                    quote.get("shortname"), quote.get("longname"), symbol
                ),
                exchange=_first_text(
                    quote.get("exchDisp"), quote.get("exchange")
                ),
                quote_type=_first_text(
                    quote.get("typeDisp"), quote.get("quoteType")
                ),
            )
        )
    return results


async def async_search_yahoo(
    session: Any, query: str, timeout: float = 10.0
) -> list[SearchResult]:
    """Search Yahoo Finance using the given aiohttp-like session."""
    resolved = resolve_search_query(query)
    if not resolved:
        return []

    url = f"{SEARCH_ENDPOINT}?{urlencode({'q': resolved, 'quotesCount': 10, 'newsCount': 0})}"
    try:
        import aiohttp
    except ImportError:
        timeout_value: Any = timeout
    else:
        timeout_value = aiohttp.ClientTimeout(total=timeout)

    async with session.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=timeout_value,
    ) as response:
        raise_for_status = getattr(response, "raise_for_status", None)
        if raise_for_status is not None:
            raise_for_status()
        elif getattr(response, "status", 200) >= 400:
            raise RuntimeError(f"Yahoo Finance search failed: HTTP {response.status}")
        payload = await response.json()
    return parse_search_payload(payload)
