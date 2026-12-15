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
from homeassistant.config_entries import SOURCE_IMPORT, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

SETUP_ENTRY = "custom_components.yahoofinance.async_setup_entry"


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


async def _start_user_flow(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_user_flow_creates_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A valid user submission creates a normalized config entry."""
    with patch(SETUP_ENTRY, AsyncMock(return_value=True)):
        result = await _start_user_flow(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "user"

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


def _user_form(**overrides):
    """Minimal required user form data merged with overrides."""
    base = user_input()
    base.update(overrides)
    return base


async def test_user_flow_duplicate_symbol_intra_entry(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Duplicate symbols inside one submission are rejected."""
    result = await _start_user_flow(hass)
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
        first = await _start_user_flow(hass)
        await hass.config_entries.flow.async_configure(
            first["flow_id"], _user_form(symbols="aapl")
        )
        await hass.async_block_till_done()

        second = await _start_user_flow(hass)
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
    result = await _start_user_flow(hass)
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
        created = await _start_user_flow(hass)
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
        created = await _start_user_flow(hass)
        created = await hass.config_entries.flow.async_configure(
            created["flow_id"],
            _user_form(symbols="aapl", scan_interval="300"),
        )
        await hass.async_block_till_done()
        entry = created["result"]

        # Another entry owns MSFT; AAPL belongs to the entry being edited.
        other = await _start_user_flow(hass)
        await hass.config_entries.flow.async_configure(
            other["flow_id"], _user_form(symbols="msft")
        )
        await hass.async_block_till_done()

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "init"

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
