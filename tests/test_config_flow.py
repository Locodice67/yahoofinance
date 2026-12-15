"""Tests for the Yahoo Finance config and options flows."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.yahoofinance.config_flow import YAML_IMPORT_UNIQUE_ID
from custom_components.yahoofinance.const import (
    CONF_DECIMAL_PLACES,
    CONF_INCLUDE_DIVIDEND_VALUES,
    CONF_NO_UNIT,
    CONF_SCAN_INTERVAL,
    CONF_SHOW_TRENDING_ICON,
    CONF_SYMBOL,
    CONF_SYMBOLS,
    CONF_TARGET_CURRENCY,
    DEFAULT_CONF_DECIMAL_PLACES,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
    MANUAL_SCAN_INTERVAL,
)
from custom_components.yahoofinance.search import SearchResult
from homeassistant.config_entries import SOURCE_IMPORT, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

SETUP_ENTRY = "custom_components.yahoofinance.async_setup_entry"
SEARCH_YAHOO = "custom_components.yahoofinance.config_flow.async_search_yahoo"


def user_input(**overrides):
    """Build a complete user form submission."""
    data = {
        CONF_SYMBOLS: "aapl\nmsft",
        CONF_SCAN_INTERVAL: str(DEFAULT_SCAN_INTERVAL_SECONDS),
        CONF_TARGET_CURRENCY: "",
        CONF_DECIMAL_PLACES: DEFAULT_CONF_DECIMAL_PLACES,
        CONF_SHOW_TRENDING_ICON: False,
        CONF_INCLUDE_DIVIDEND_VALUES: False,
    }
    data.update(overrides)
    return data


def _schema_default(data_schema, field: str):
    """Return the default value for a field in a voluptuous schema."""
    for key, value in data_schema.schema.items():
        name = getattr(key, "schema", key)
        if name == field:
            marker = key if hasattr(key, "default") else value
            default = getattr(marker, "default", None)
            return default() if callable(default) else default
    raise AssertionError(f"Field {field!r} not found in schema")


async def _start_user_flow(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    return result


async def _start_manual_flow(hass: HomeAssistant):
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    return result


async def _start_search_flow(hass: HomeAssistant):
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "search"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "search"
    return result


async def _start_options_settings_flow(hass: HomeAssistant, entry_id: str):
    result = await hass.config_entries.options.async_init(entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "settings"
    return result


async def test_user_flow_creates_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A valid manual submission creates a normalized config entry."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        result = await _start_manual_flow(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input(
                symbols="aapl;eur;300\n^fchi;usd;manual;no_unit",
                scan_interval="600",
                target_currency="gbp",
                show_trending_icon=True,
            ),
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id.startswith("user_")
    assert entry.unique_id != "AAPL"
    assert entry.data[CONF_SYMBOLS] == [
        {
            CONF_SYMBOL: "AAPL",
            CONF_TARGET_CURRENCY: "EUR",
            CONF_SCAN_INTERVAL: 300,
        },
        {
            CONF_SYMBOL: "^FCHI",
            CONF_TARGET_CURRENCY: "USD",
            CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL,
            CONF_NO_UNIT: True,
        },
    ]
    assert entry.data[CONF_SCAN_INTERVAL] == 600
    assert entry.data[CONF_TARGET_CURRENCY] == "GBP"
    assert entry.data[CONF_SHOW_TRENDING_ICON] is True


async def test_user_flow_search_selects_symbol_and_prefills_manual(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Search resolves aliases, offers results and prefills the manual form."""
    result_data = SearchResult("^N225", "Nikkei 225", "Osaka", "Index")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[result_data])) as mock_search,
    ):
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "japon"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "search_results"
        assert mock_search.await_args.args[1] == "Nikkei 225"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"selection": [result_data.label], "search_again": False},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "manual"
        assert _schema_default(result["data_schema"], CONF_SYMBOLS) == "^N225"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input(symbols="^N225")
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data[CONF_SYMBOLS] == [{CONF_SYMBOL: "^N225"}]


async def test_search_again_preserves_selected_symbols(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Selecting results across two searches keeps the earlier selection."""
    first = SearchResult("AMZN", "Amazon.com, Inc.", "NASDAQ", "Equity")
    second = SearchResult("^FCHI", "CAC 40", "Paris", "Index")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(side_effect=[[first], [second]])),
    ):
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "ama"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"selection": [first.label], "search_again": True},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "search"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "paris"}
        )
        assert result["step_id"] == "search_results"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"selection": [second.label], "search_again": False},
        )
        assert result["step_id"] == "manual"
        assert _schema_default(result["data_schema"], CONF_SYMBOLS) == (
            "AMZN\n^FCHI"
        )

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input(symbols="AMZN\n^FCHI")
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("mock_kwargs", "expected_error"),
    [
        ({"side_effect": TimeoutError("timeout")}, "search_failed"),
        ({"return_value": []}, "no_results"),
    ],
)
async def test_search_errors_show_translated_error(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_kwargs: dict,
    expected_error: str,
) -> None:
    """Network errors and empty results return the search form with errors."""
    with patch(SEARCH_YAHOO, AsyncMock(**mock_kwargs)):
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "ama"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "search"
    assert result["errors"] == {"base": expected_error}


def _user_form(**overrides):
    """Minimal required user form data merged with overrides."""
    base = user_input()
    base.update(overrides)
    return base


async def test_user_flow_duplicate_symbol_intra_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Duplicate symbols inside one submission are rejected."""
    result = await _start_manual_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _user_form(symbols="aapl\nAAPL")
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}


async def test_user_flow_duplicate_symbol_inter_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A symbol already used by another entry is rejected."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        first = await _start_manual_flow(hass)
        await hass.config_entries.flow.async_configure(
            first["flow_id"], _user_form(symbols="aapl")
        )
        await hass.async_block_till_done()

        second = await _start_manual_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            second["flow_id"], _user_form(symbols="AAPL\nmsft")
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}


@pytest.mark.parametrize(
    ("overrides", "error_field"),
    [
        ({"scan_interval": "10"}, CONF_SCAN_INTERVAL),
        ({"scan_interval": "invalid"}, CONF_SCAN_INTERVAL),
        ({"symbols": "AAPL;;10"}, CONF_SYMBOLS),
        ({"symbols": ""}, CONF_SYMBOLS),
    ],
)
async def test_user_flow_invalid_interval_and_symbols(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    overrides: dict,
    error_field: str,
) -> None:
    """Invalid intervals and empty symbols produce translated errors."""
    result = await _start_manual_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _user_form(**overrides)
    )
    assert result["type"] is FlowResultType.FORM
    expected = "invalid_symbols" if overrides.get("symbols") == "" else "invalid_scan_interval"
    assert result["errors"] == {error_field: expected}


async def test_import_flow_creates_yaml_import_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """YAML import creates one normalized entry with unique_id yaml_import."""
    import_data = {
        CONF_SYMBOLS: ["aapl", {"symbol": "brk-b", "target_currency": "eur"}],
        CONF_SCAN_INTERVAL: 300,
        CONF_TARGET_CURRENCY: "usd",
        CONF_SHOW_TRENDING_ICON: True,
        CONF_DECIMAL_PLACES: 3,
    }
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data=import_data
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == YAML_IMPORT_UNIQUE_ID
    assert entry.data[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "AAPL"},
        {CONF_SYMBOL: "BRK-B", CONF_TARGET_CURRENCY: "EUR"},
    ]
    assert entry.data[CONF_SCAN_INTERVAL] == 300
    assert entry.data[CONF_TARGET_CURRENCY] == "USD"
    assert entry.data[CONF_SHOW_TRENDING_ICON] is True
    assert entry.data[CONF_DECIMAL_PLACES] == 3


async def test_import_flow_aborts_when_already_imported(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A second YAML import is aborted as already configured."""
    import_data = {CONF_SYMBOLS: ["aapl"]}
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        first = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data=import_data
        )
        await hass.async_block_till_done()
        second = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data=import_data
        )
        await hass.async_block_till_done()

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_configured"


async def test_import_flow_aborts_on_symbol_owned_by_another_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """YAML import refuses symbols already configured in another entry."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        created = await _start_manual_flow(hass)
        await hass.config_entries.flow.async_configure(
            created["flow_id"], _user_form(symbols="msft")
        )
        await hass.async_block_till_done()

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={CONF_SYMBOLS: ["aapl", "MSFT"]},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "duplicate_symbol"


async def test_options_flow_updates_options_and_excludes_current_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Options flow prefills, updates entry.options and allows own symbols."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        created = await _start_manual_flow(hass)
        created = await hass.config_entries.flow.async_configure(
            created["flow_id"],
            _user_form(symbols="aapl", scan_interval="300"),
        )
        await hass.async_block_till_done()
        entry = created["result"]

        # Another entry owns MSFT; AAPL belongs to the entry being edited.
        other = await _start_manual_flow(hass)
        await hass.config_entries.flow.async_configure(
            other["flow_id"], _user_form(symbols="msft")
        )
        await hass.async_block_till_done()

        result = await _start_options_settings_flow(hass, entry.entry_id)

        # Duplicate with another entry is rejected.
        error_result = await hass.config_entries.options.async_configure(
            result["flow_id"], _user_form(symbols="aapl\nmsft", scan_interval="300")
        )
        assert error_result["type"] is FlowResultType.FORM
        assert error_result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}

        # Same symbol as the current entry is allowed and options are saved.
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            _user_form(
                symbols="aapl;eur;600",
                scan_interval="manual",
                target_currency="eur",
                show_trending_icon=True,
                decimal_places=4,
            ),
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [
        {
            CONF_SYMBOL: "AAPL",
            CONF_TARGET_CURRENCY: "EUR",
            CONF_SCAN_INTERVAL: 600,
        }
    ]
    assert entry.options[CONF_SCAN_INTERVAL] == MANUAL_SCAN_INTERVAL
    assert entry.options[CONF_TARGET_CURRENCY] == "EUR"
    assert entry.options[CONF_SHOW_TRENDING_ICON] is True
    assert entry.options[CONF_DECIMAL_PLACES] == 4


async def test_options_flow_search_adds_symbols_without_losing_options(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Searching in options flow merges symbols and keeps existing settings."""
    found = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        created = await _start_manual_flow(hass)
        created = await hass.config_entries.flow.async_configure(
            created["flow_id"],
            _user_form(
                symbols="aapl;eur;600",
                scan_interval="300",
                target_currency="gbp",
                show_trending_icon=True,
                decimal_places=3,
            ),
        )
        await hass.async_block_till_done()
        entry = created["result"]

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        assert menu["type"] is FlowResultType.MENU
        assert menu["step_id"] == "init"
        search_form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "search"}
        )
        assert search_form["type"] is FlowResultType.FORM
        assert search_form["step_id"] == "search"
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "microsoft"}
        )
        assert results["step_id"] == "search_results"
        result = await hass.config_entries.options.async_configure(
            results["flow_id"],
            {"selection": [found.label], "search_again": False},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [
        {
            CONF_SYMBOL: "AAPL",
            CONF_TARGET_CURRENCY: "EUR",
            CONF_SCAN_INTERVAL: 600,
        },
        {CONF_SYMBOL: "MSFT"},
    ]
    assert entry.options[CONF_SCAN_INTERVAL] == 300
    assert entry.options[CONF_TARGET_CURRENCY] == "GBP"
    assert entry.options[CONF_SHOW_TRENDING_ICON] is True
    assert entry.options[CONF_DECIMAL_PLACES] == 3


async def test_options_flow_search_empty_selection_keeps_symbols(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """An empty selection in options search does not remove existing symbols."""
    found = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        created = await _start_manual_flow(hass)
        created = await hass.config_entries.flow.async_configure(
            created["flow_id"], _user_form(symbols="aapl")
        )
        await hass.async_block_till_done()
        entry = created["result"]

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        search_form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "search"}
        )
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "microsoft"}
        )
        result = await hass.config_entries.options.async_configure(
            results["flow_id"], {"selection": [], "search_again": False}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [{CONF_SYMBOL: "AAPL"}]


async def test_options_flow_search_duplicate_symbol_is_purged_on_error(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A conflicting selected symbol is dropped so the user can recover."""
    found = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        created = await _start_manual_flow(hass)
        created = await hass.config_entries.flow.async_configure(
            created["flow_id"], _user_form(symbols="aapl")
        )
        await hass.async_block_till_done()
        entry = created["result"]

        other = await _start_manual_flow(hass)
        await hass.config_entries.flow.async_configure(
            other["flow_id"], _user_form(symbols="msft")
        )
        await hass.async_block_till_done()

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        search_form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "search"}
        )
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "microsoft"}
        )
        result = await hass.config_entries.options.async_configure(
            results["flow_id"],
            {"selection": [found.label], "search_again": False},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "search_results"
        assert result["errors"] == {"base": "duplicate_symbol"}

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"selection": [], "search_again": False}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [{CONF_SYMBOL: "AAPL"}]
