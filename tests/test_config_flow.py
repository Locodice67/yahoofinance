"""Tests for the Yahoo Finance config and options flows."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.yahoofinance.config_flow import (
    YAML_IMPORT_UNIQUE_ID,
    _currency_options,
)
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
from homeassistant.helpers import selector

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


def _schema_fields(data_schema) -> list[str]:
    """Return field names in a voluptuous schema."""
    return [getattr(key, "schema", key) for key in data_schema.schema]


def _schema_validator(data_schema, field: str):
    """Return the validator for a field in a voluptuous schema."""
    for key, value in data_schema.schema.items():
        if getattr(key, "schema", key) == field:
            return value
    raise AssertionError(f"Field {field!r} not found in schema")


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


async def _start_settings_flow(hass: HomeAssistant):
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "settings"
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


async def _start_options_search_flow(hass: HomeAssistant, entry_id: str):
    result = await hass.config_entries.options.async_init(entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "search"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "search"
    return result


async def _create_entry(hass: HomeAssistant, **overrides):
    result = await _start_settings_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(**overrides)
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result["result"]


async def test_user_flow_menu_offers_search_and_settings(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """The initial menu exposes Search and Settings, without manual."""
    result = await _start_user_flow(hass)
    assert list(result["menu_options"]) == ["search", "settings"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "settings"
    fields = _schema_fields(result["data_schema"])
    assert "name" not in fields
    assert CONF_SYMBOLS in fields
    assert CONF_TARGET_CURRENCY in fields

    currency_validator = _schema_validator(
        result["data_schema"], CONF_TARGET_CURRENCY
    )
    assert isinstance(currency_validator, selector.SelectSelector)
    options = currency_validator.config["options"]
    values = [option["value"] for option in options]
    assert "" in values
    assert "EUR" in values and "USD" in values
    assert options[0]["label"] == "None (keep native currency)"
    eur = next(option for option in options if option["value"] == "EUR")
    assert eur["label"] == "EUR — €"


async def test_user_flow_settings_creates_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A valid Settings submission creates a normalized config entry."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        result = await _start_settings_flow(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input(
                symbols="aapl;eur;300\n^fchi;usd;manual;no_unit",
                scan_interval="600",
                target_currency="GBP",
                show_trending_icon=True,
            ),
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.title == "Yahoo Finance"
    assert "name" not in entry.data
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


async def test_user_flow_search_finish_creates_entry_with_defaults(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Search results are clickable and Finish creates the entry directly."""
    result_data = SearchResult("^N225", "Nikkei 225", "Osaka", "Index")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[result_data])) as mock_search,
    ):
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "japon"}
        )
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "search_results"
        assert mock_search.await_args.args[1] == "Nikkei 225"
        assert list(result["menu_options"]) == ["pick_0"]
        assert result["menu_options"]["pick_0"] == result_data.label

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "search_actions"
        assert list(result["menu_options"]) == [
            "search_results",
            "search",
            "finish",
        ]

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.title == "Yahoo Finance"
    assert entry.unique_id.startswith("user_")
    assert entry.data == {
        CONF_SYMBOLS: [{CONF_SYMBOL: "^N225"}],
        CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL_SECONDS,
        CONF_TARGET_CURRENCY: "",
        CONF_DECIMAL_PLACES: DEFAULT_CONF_DECIMAL_PLACES,
        CONF_SHOW_TRENDING_ICON: False,
        CONF_INCLUDE_DIVIDEND_VALUES: False,
        "show_currency_symbol_as_unit": False,
        "include_fifty_day_values": False,
        "include_post_values": False,
        "include_pre_values": False,
        "include_two_hundred_day_values": False,
        "include_fifty_two_week_values": False,
        "show_off_market_values": False,
    }


async def test_search_results_mark_selected_and_avoid_duplicates(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Returning to results marks picked symbols and picking twice is safe."""
    found = SearchResult("AMZN", "Amazon.com, Inc.", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "ama"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "search_results"}
        )
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "search_results"
        assert result["menu_options"]["pick_0"].startswith("✓ ")
        assert result["menu_options"]["pick_0"].endswith(found.label)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        assert result["step_id"] == "search_actions"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data[CONF_SYMBOLS] == [{CONF_SYMBOL: "AMZN"}]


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
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "search"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "search"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "paris"}
        )
        assert result["step_id"] == "search_results"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        assert result["step_id"] == "search_actions"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "AMZN"},
        {CONF_SYMBOL: "^FCHI"},
    ]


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


async def test_user_flow_duplicate_symbol_intra_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Duplicate symbols inside one submission are rejected."""
    result = await _start_settings_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(symbols="aapl\nAAPL")
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}


async def test_user_flow_duplicate_symbol_inter_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A symbol already used by another entry is rejected."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        await _create_entry(hass, symbols="aapl")

        second = await _start_settings_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            second["flow_id"], user_input(symbols="AAPL\nmsft")
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}


async def test_search_pick_duplicate_inter_entry_blocks_and_prefills_query(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Picking a symbol owned by another entry returns to search with error."""
    owned = SearchResult("AAPL", "Apple Inc.", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[owned])),
    ):
        await _create_entry(hass, symbols="aapl")
        result = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"query": "apple"}
        )
        assert result["step_id"] == "search_results"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "search"
    assert result["errors"] == {"base": "duplicate_symbol"}
    assert _schema_default(result["data_schema"], "query") == "apple"


async def test_config_finish_validation_error_returns_settings_prefilled(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Finish validation errors return to Settings with selected symbols."""
    found = SearchResult("AMZN", "Amazon.com, Inc.", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        flow = await _start_search_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"query": "ama"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        assert result["step_id"] == "search_actions"

        # Another entry takes AMZN before Finish validates the selection.
        await _create_entry(hass, symbols="AMZN")

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "settings"
        assert result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}
        assert _schema_default(result["data_schema"], CONF_SYMBOLS) == "AMZN"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input(symbols="MSFT")
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].title == "Yahoo Finance"
    assert result["result"].data[CONF_SYMBOLS] == [{CONF_SYMBOL: "MSFT"}]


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
    result = await _start_settings_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(**overrides)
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
    assert entry.title == "Yahoo Finance"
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
        await _create_entry(hass, symbols="msft")

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={CONF_SYMBOLS: ["aapl", "MSFT"]},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "duplicate_symbol"


async def test_options_flow_settings_updates_options_and_excludes_current_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Options flow prefills, updates entry.options and allows own symbols."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        entry = await _create_entry(hass, symbols="aapl", scan_interval="300")
        await _create_entry(hass, symbols="msft")
        hass.config_entries.async_update_entry(entry, title="Custom Title")

        result = await _start_options_settings_flow(hass, entry.entry_id)
        assert "name" not in _schema_fields(result["data_schema"])

        # Duplicate with another entry is rejected.
        error_result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input(symbols="aapl\nmsft", scan_interval="300"),
        )
        assert error_result["type"] is FlowResultType.FORM
        assert error_result["errors"] == {CONF_SYMBOLS: "duplicate_symbol"}

        # Same symbol as the current entry is allowed and options are saved.
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input(
                symbols="aapl;eur;600",
                scan_interval="manual",
                target_currency="EUR",
                show_trending_icon=True,
                decimal_places=4,
            ),
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.title == "Custom Title"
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


async def test_options_flow_search_finish_merges_and_saves(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Searching in options flow merges symbols and Finish saves directly."""
    found = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        entry = await _create_entry(
            hass,
            symbols="aapl;eur;600",
            scan_interval="300",
            target_currency="GBP",
            show_trending_icon=True,
            decimal_places=3,
        )

        search_form = await _start_options_search_flow(hass, entry.entry_id)
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "microsoft"}
        )
        assert results["type"] is FlowResultType.MENU
        assert results["step_id"] == "search_results"
        actions = await hass.config_entries.options.async_configure(
            results["flow_id"], {"next_step_id": "pick_0"}
        )
        assert actions["step_id"] == "search_actions"
        result = await hass.config_entries.options.async_configure(
            actions["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.title == "Yahoo Finance"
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


async def test_options_flow_search_existing_symbol_marked_and_deduped(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A symbol already in the edited entry is marked and not duplicated."""
    found = SearchResult("AAPL", "Apple Inc.", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        entry = await _create_entry(hass, symbols="aapl")

        search_form = await _start_options_search_flow(hass, entry.entry_id)
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "apple"}
        )
        assert results["menu_options"]["pick_0"].startswith("✓ ")
        actions = await hass.config_entries.options.async_configure(
            results["flow_id"], {"next_step_id": "pick_0"}
        )
        result = await hass.config_entries.options.async_configure(
            actions["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [{CONF_SYMBOL: "AAPL"}]


async def test_options_flow_search_duplicate_inter_entry_blocked_at_pick(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A search result owned by another entry is refused when clicked."""
    found = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(return_value=[found])),
    ):
        entry = await _create_entry(hass, symbols="aapl")
        await _create_entry(hass, symbols="msft")

        search_form = await _start_options_search_flow(hass, entry.entry_id)
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "microsoft"}
        )
        result = await hass.config_entries.options.async_configure(
            results["flow_id"], {"next_step_id": "pick_0"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "search"
    assert result["errors"] == {"base": "duplicate_symbol"}
    assert _schema_default(result["data_schema"], "query") == "microsoft"
    assert entry.options == {}


async def test_options_flow_finish_conflict_purges_and_recovers(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A Finish conflict purges the conflicting symbol and allows recovery."""
    first = SearchResult("AMZN", "Amazon.com, Inc.", "NASDAQ", "Equity")
    second = SearchResult("MSFT", "Microsoft Corporation", "NASDAQ", "Equity")
    with (
        patch(SETUP_ENTRY, AsyncMock(return_value=True)),
        patch(SEARCH_YAHOO, AsyncMock(side_effect=[[first], [second]])),
    ):
        entry = await _create_entry(hass, symbols="aapl")

        search_form = await _start_options_search_flow(hass, entry.entry_id)
        results = await hass.config_entries.options.async_configure(
            search_form["flow_id"], {"query": "amazon"}
        )
        actions = await hass.config_entries.options.async_configure(
            results["flow_id"], {"next_step_id": "pick_0"}
        )
        assert actions["step_id"] == "search_actions"

        # Another entry takes AMZN before Finish validates the selection.
        await _create_entry(hass, symbols="amzn")

        result = await hass.config_entries.options.async_configure(
            actions["flow_id"], {"next_step_id": "finish"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "search"
        assert result["errors"] == {"base": "duplicate_symbol"}
        assert _schema_default(result["data_schema"], "query") == "amazon"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"query": "microsoft"}
        )
        assert result["step_id"] == "search_results"
        actions = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "pick_0"}
        )
        result = await hass.config_entries.options.async_configure(
            actions["flow_id"], {"next_step_id": "finish"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SYMBOLS] == [
        {CONF_SYMBOL: "AAPL"},
        {CONF_SYMBOL: "MSFT"},
    ]


async def test_options_flow_preserves_target_currency_outside_list(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """An existing currency missing from the selector stays selectable."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={
                CONF_SYMBOLS: ["aapl"],
                CONF_TARGET_CURRENCY: "XAU",
            },
        )
        await hass.async_block_till_done()
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]

        settings = await _start_options_settings_flow(hass, entry.entry_id)
        assert _schema_default(settings["data_schema"], CONF_TARGET_CURRENCY) == "XAU"
        validator = _schema_validator(
            settings["data_schema"], CONF_TARGET_CURRENCY
        )
        values = [option["value"] for option in validator.config["options"]]
        assert "XAU" in values


def test_currency_options_localized_and_major_codes() -> None:
    """Currency options include majors, symbols and localized empty label."""
    en_options = _currency_options(
        SimpleNamespace(config=SimpleNamespace(language="en")), ""
    )
    assert en_options[0] == {
        "value": "",
        "label": "None (keep native currency)",
    }
    labels = {option["value"]: option["label"] for option in en_options}
    assert labels["EUR"] == "EUR — €"
    assert labels["USD"] == "USD — $"
    assert labels["JPY"] == "JPY — ¥"
    for code in ("GBP", "CHF", "CAD", "AUD", "AED", "CNY", "INR", "SAR", "ZAR"):
        assert code in labels

    fr_options = _currency_options(
        SimpleNamespace(config=SimpleNamespace(language="fr")), ""
    )
    assert fr_options[0] == {
        "value": "",
        "label": "Aucune (devise d'origine)",
    }
