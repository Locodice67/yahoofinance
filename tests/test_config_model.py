"""Tests for the shared Yahoo Finance configuration model."""

from types import SimpleNamespace

import pytest

from custom_components.yahoofinance.config_model import (
    format_symbols_text,
    merged_entry_config,
    normalize_config,
    parse_symbols_text,
    resolve_scan_interval,
)
from custom_components.yahoofinance.const import (
    CONF_DECIMAL_PLACES,
    CONF_INCLUDE_DIVIDEND_VALUES,
    CONF_INCLUDE_FIFTY_DAY_VALUES,
    CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
    CONF_INCLUDE_POST_VALUES,
    CONF_INCLUDE_PRE_VALUES,
    CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
    CONF_NO_UNIT,
    CONF_SCAN_INTERVAL,
    CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
    CONF_SHOW_OFF_MARKET_VALUES,
    CONF_SHOW_TRENDING_ICON,
    CONF_SYMBOL,
    CONF_SYMBOLS,
    CONF_TARGET_CURRENCY,
    DEFAULT_CONF_DECIMAL_PLACES,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    MANUAL_SCAN_INTERVAL,
)

BOOLEAN_OPTIONS = (
    CONF_SHOW_TRENDING_ICON,
    CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
    CONF_INCLUDE_FIFTY_DAY_VALUES,
    CONF_INCLUDE_POST_VALUES,
    CONF_INCLUDE_PRE_VALUES,
    CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
    CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
    CONF_INCLUDE_DIVIDEND_VALUES,
    CONF_SHOW_OFF_MARKET_VALUES,
)


def test_parse_symbols_text_simple_and_special() -> None:
    """Simple symbols, blanks and special Yahoo symbols are preserved."""
    text = "\n  aapl \n^fchi\nBRK-B\n\n AI.PA \n"
    assert parse_symbols_text(text) == [
        {CONF_SYMBOL: "AAPL"},
        {CONF_SYMBOL: "^FCHI"},
        {CONF_SYMBOL: "BRK-B"},
        {CONF_SYMBOL: "AI.PA"},
    ]
    assert parse_symbols_text("") == []


def test_parse_symbols_text_advanced() -> None:
    """Advanced semicolon syntax parses optional fields."""
    text = "\n".join(
        [
            "aapl;eur;300;true",
            "msft;;manual;no_unit",
            "tsla;USD",
            "nvda;;600",
            "oracle;usd;300;false",
        ]
    )
    assert parse_symbols_text(text) == [
        {
            CONF_SYMBOL: "AAPL",
            CONF_TARGET_CURRENCY: "EUR",
            CONF_SCAN_INTERVAL: 300,
            CONF_NO_UNIT: True,
        },
        {
            CONF_SYMBOL: "MSFT",
            CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL,
            CONF_NO_UNIT: True,
        },
        {CONF_SYMBOL: "TSLA", CONF_TARGET_CURRENCY: "USD"},
        {CONF_SYMBOL: "NVDA", CONF_SCAN_INTERVAL: 600},
        {
            CONF_SYMBOL: "ORACLE",
            CONF_TARGET_CURRENCY: "USD",
            CONF_SCAN_INTERVAL: 300,
        },
    ]


@pytest.mark.parametrize(
    "line",
    [
        "AAPL;;10",
        "AAPL;;29",
        "AAPL;;abc",
        "AAPL;;300;maybe",
        "AAPL;EUR;300;true;extra",
        ";EUR;300",
    ],
)
def test_parse_symbols_text_invalid(line: str) -> None:
    """Invalid lines raise ValueError."""
    with pytest.raises(ValueError):
        parse_symbols_text(line)


def test_normalize_config_defaults_and_deduplicates() -> None:
    """Defaults are applied, symbols uppercased and duplicates removed."""
    result = normalize_config(
        {
            CONF_SYMBOLS: [
                "aapl",
                {CONF_SYMBOL: "AAPL", CONF_TARGET_CURRENCY: "eur"},
                "^fchi",
                {CONF_SYMBOL: "BRK-B", CONF_NO_UNIT: True, CONF_SCAN_INTERVAL: 600},
                {CONF_SYMBOL: "AI.PA", CONF_NO_UNIT: False},
            ]
        }
    )
    assert result[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "AAPL"},
        {CONF_SYMBOL: "^FCHI"},
        {CONF_SYMBOL: "BRK-B", CONF_NO_UNIT: True, CONF_SCAN_INTERVAL: 600},
        {CONF_SYMBOL: "AI.PA"},
    ]
    assert result[CONF_SCAN_INTERVAL] == DEFAULT_SCAN_INTERVAL_SECONDS
    assert result[CONF_TARGET_CURRENCY] == ""
    assert result[CONF_DECIMAL_PLACES] == DEFAULT_CONF_DECIMAL_PLACES
    for option in BOOLEAN_OPTIONS:
        assert result[option] is False


def test_normalize_config_global_options() -> None:
    """Global options are normalized and validated."""
    from datetime import timedelta

    result = normalize_config(
        {
            CONF_SYMBOLS: ["aapl"],
            CONF_SCAN_INTERVAL: timedelta(seconds=300),
            CONF_TARGET_CURRENCY: "eur",
            CONF_DECIMAL_PLACES: "3",
            CONF_SHOW_TRENDING_ICON: True,
            CONF_SHOW_OFF_MARKET_VALUES: "yes",
        }
    )
    assert result[CONF_SCAN_INTERVAL] == 300
    assert result[CONF_TARGET_CURRENCY] == "EUR"
    assert result[CONF_DECIMAL_PLACES] == 3
    assert result[CONF_SHOW_TRENDING_ICON] is True
    assert result[CONF_SHOW_OFF_MARKET_VALUES] is True
    assert result[CONF_INCLUDE_DIVIDEND_VALUES] is False

    manual = normalize_config(
        {CONF_SYMBOLS: [{"symbol": "aapl", CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL}],
         CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL}
    )
    assert manual[CONF_SCAN_INTERVAL] == MANUAL_SCAN_INTERVAL
    assert manual[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL}
    ]


@pytest.mark.parametrize("interval", [10, "10", -30, "invalid", 30.5])
def test_normalize_config_invalid_scan_interval(interval) -> None:
    """Invalid global scan intervals raise ValueError."""
    with pytest.raises(ValueError):
        normalize_config({CONF_SYMBOLS: ["aapl"], CONF_SCAN_INTERVAL: interval})


def test_normalize_config_invalid_symbol_interval() -> None:
    """Invalid per-symbol scan intervals raise ValueError."""
    with pytest.raises(ValueError):
        normalize_config(
            {CONF_SYMBOLS: [{CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: 10}]}
        )


def test_format_symbols_text_roundtrip() -> None:
    """Formatting then parsing symbols preserves normalized definitions."""
    symbols = normalize_config(
        {
            CONF_SYMBOLS: [
                "aapl",
                {CONF_SYMBOL: "^FCHI", CONF_TARGET_CURRENCY: "eur"},
                {CONF_SYMBOL: "BRK-B", CONF_SCAN_INTERVAL: 300},
                {
                    CONF_SYMBOL: "AI.PA",
                    CONF_TARGET_CURRENCY: "USD",
                    CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL,
                    CONF_NO_UNIT: True,
                },
                {
                    CONF_SYMBOL: "MSFT",
                    CONF_NO_UNIT: True,
                },
            ]
        }
    )[CONF_SYMBOLS]

    text = format_symbols_text(symbols)
    assert text.splitlines() == [
        "AAPL",
        "^FCHI;EUR",
        "BRK-B;;300",
        "AI.PA;USD;manual;true",
        "MSFT;;;true",
    ]
    assert parse_symbols_text(text) == symbols
    assert format_symbols_text([]) == ""


def test_merged_entry_config_options_win() -> None:
    """Options override data before normalization."""
    entry = SimpleNamespace(
        data={
            CONF_SYMBOLS: ["aapl", "msft"],
            CONF_SCAN_INTERVAL: 300,
            CONF_SHOW_TRENDING_ICON: True,
            CONF_DECIMAL_PLACES: 3,
        },
        options={
            CONF_SYMBOLS: [{"symbol": "oracle", CONF_TARGET_CURRENCY: "usd"}],
            CONF_SCAN_INTERVAL: 600,
            CONF_SHOW_TRENDING_ICON: False,
        },
    )
    result = merged_entry_config(entry)
    assert result[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "ORACLE", CONF_TARGET_CURRENCY: "USD"}
    ]
    assert result[CONF_SCAN_INTERVAL] == 600
    assert result[CONF_SHOW_TRENDING_ICON] is False
    assert result[CONF_DECIMAL_PLACES] == 3


@pytest.mark.parametrize(
    ("symbol", "global_interval", "expected"),
    [
        ({CONF_SYMBOL: "AAPL"}, 3600, 3600),
        ({CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: 300}, 3600, 300),
        ({CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: 300}, MANUAL_SCAN_INTERVAL, 300),
        ({CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL}, 3600, None),
        ({CONF_SYMBOL: "AAPL"}, MANUAL_SCAN_INTERVAL, None),
        ({CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: "manual"}, 3600, None),
    ],
)
def test_resolve_scan_interval(symbol, global_interval, expected) -> None:
    """Symbol override wins over global; manual resolves to None."""
    assert resolve_scan_interval(symbol, global_interval) == expected


def test_resolve_scan_interval_invalid() -> None:
    """Invalid intervals are rejected."""
    with pytest.raises(ValueError):
        resolve_scan_interval({CONF_SYMBOL: "AAPL", CONF_SCAN_INTERVAL: 10}, 3600)
