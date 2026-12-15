"""Config flow for the Yahoo Finance integration."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import uuid4

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .config_model import (
    BOOLEAN_OPTIONS,
    format_symbols_text,
    merged_entry_config,
    normalize_config,
    parse_symbols_text,
)
from .const import (
    CONF_DECIMAL_PLACES,
    CONF_SCAN_INTERVAL,
    CONF_SYMBOL,
    CONF_SYMBOLS,
    CONF_TARGET_CURRENCY,
    DEFAULT_CONF_DECIMAL_PLACES,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
)
from .search import (
    SearchResult,
    async_search_yahoo,
    format_result_label,
    resolve_search_query,
)

YAML_IMPORT_UNIQUE_ID = "yaml_import"
DEFAULT_TITLE = "Yahoo Finance"

CONF_NAME = "name"
CONF_SEARCH_QUERY = "query"
CONF_SEARCH_SELECTION = "selection"
CONF_SEARCH_AGAIN = "search_again"

_SEARCH_EXCEPTIONS = (
    aiohttp.ClientError,
    TimeoutError,
    asyncio.TimeoutError,
    json.JSONDecodeError,
    ValueError,
    RuntimeError,
    OSError,
)


def _initial_values(config: dict | None = None) -> dict[str, Any]:
    """Build UI form values from a normalized integration config."""
    config = config or {}
    interval = config.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS)
    return {
        CONF_NAME: DEFAULT_TITLE,
        CONF_SYMBOLS: format_symbols_text(config.get(CONF_SYMBOLS, [])),
        CONF_SCAN_INTERVAL: str(interval),
        CONF_TARGET_CURRENCY: config.get(CONF_TARGET_CURRENCY, ""),
        CONF_DECIMAL_PLACES: config.get(
            CONF_DECIMAL_PLACES, DEFAULT_CONF_DECIMAL_PLACES
        ),
        **{option: bool(config.get(option, False)) for option in BOOLEAN_OPTIONS},
    }


def _build_schema(values: dict[str, Any]) -> vol.Schema:
    """Build the shared symbols/options schema."""
    schema: dict[Any, Any] = {
        vol.Optional(
            CONF_NAME, default=values.get(CONF_NAME, DEFAULT_TITLE)
        ): str,
        vol.Required(
            CONF_SYMBOLS, default=values.get(CONF_SYMBOLS, "")
        ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
        vol.Optional(
            CONF_SCAN_INTERVAL,
            default=values.get(
                CONF_SCAN_INTERVAL, str(DEFAULT_SCAN_INTERVAL_SECONDS)
            ),
        ): str,
        vol.Optional(
            CONF_TARGET_CURRENCY, default=values.get(CONF_TARGET_CURRENCY, "")
        ): str,
        vol.Optional(
            CONF_DECIMAL_PLACES,
            default=values.get(
                CONF_DECIMAL_PLACES, DEFAULT_CONF_DECIMAL_PLACES
            ),
        ): vol.All(vol.Coerce(int), vol.Range(min=-1)),
    }
    for option in BOOLEAN_OPTIONS:
        schema[vol.Optional(option, default=values.get(option, False))] = bool
    return vol.Schema(schema)


def _search_schema(query: str = "") -> vol.Schema:
    """Build the search query form schema."""
    return vol.Schema(
        {
            vol.Required(CONF_SEARCH_QUERY, default=query): selector.TextSelector(),
        }
    )


def _search_results_schema(options: list[str]) -> vol.Schema:
    """Build the search results multi-select form schema."""
    return vol.Schema(
        {
            vol.Optional(CONF_SEARCH_SELECTION, default=[]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, multiple=True)
            ),
            vol.Optional(CONF_SEARCH_AGAIN, default=False): selector.BooleanSelector(),
        }
    )


def _existing_symbols(
    hass: HomeAssistant,
    exclude_entry_id: str | None = None,
    exclude_unique_id: str | None = None,
) -> set[str]:
    """Return symbols already configured in other Yahoo Finance entries."""
    symbols: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == exclude_entry_id:
            continue
        if exclude_unique_id is not None and entry.unique_id == exclude_unique_id:
            continue
        try:
            config = merged_entry_config(entry)
        except ValueError:
            continue
        symbols.update(item[CONF_SYMBOL] for item in config[CONF_SYMBOLS])
    return symbols


def _validate_input(
    hass: HomeAssistant,
    user_input: dict[str, Any],
    exclude_entry_id: str | None = None,
) -> tuple[dict | None, dict[str, str]]:
    """Validate form input and return normalized config or field errors."""
    errors: dict[str, str] = {}

    try:
        symbols = parse_symbols_text(user_input.get(CONF_SYMBOLS, ""))
    except ValueError as err:
        errors[CONF_SYMBOLS] = (
            "invalid_scan_interval"
            if "scan interval" in str(err).lower()
            else "invalid_symbols"
        )
        return None, errors

    if not symbols:
        errors[CONF_SYMBOLS] = "invalid_symbols"
        return None, errors

    seen: set[str] = set()
    for item in symbols:
        symbol = item[CONF_SYMBOL]
        if symbol in seen:
            errors[CONF_SYMBOLS] = "duplicate_symbol"
            return None, errors
        seen.add(symbol)

    if seen & _existing_symbols(hass, exclude_entry_id):
        errors[CONF_SYMBOLS] = "duplicate_symbol"
        return None, errors

    raw = {
        CONF_SYMBOLS: symbols,
        CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL),
        CONF_TARGET_CURRENCY: user_input.get(CONF_TARGET_CURRENCY),
        CONF_DECIMAL_PLACES: user_input.get(
            CONF_DECIMAL_PLACES, DEFAULT_CONF_DECIMAL_PLACES
        ),
        **{option: user_input.get(option, False) for option in BOOLEAN_OPTIONS},
    }
    try:
        return normalize_config(raw), errors
    except ValueError as err:
        message = str(err).lower()
        if "scan interval" in message:
            errors[CONF_SCAN_INTERVAL] = "invalid_scan_interval"
        elif "decimal" in message:
            errors[CONF_DECIMAL_PLACES] = "invalid_decimal_places"
        elif "symbol" in message:
            errors[CONF_SYMBOLS] = "invalid_symbols"
        else:
            errors["base"] = "invalid_config"
        return None, errors


class _YahooFinanceSearchFlowMixin:
    """Shared search steps for the config and options flows."""

    hass: HomeAssistant
    _selected_symbols: list[str]
    _search_results: list[SearchResult]
    _search_choices: dict[str, str]
    _last_query: str

    def __init__(self) -> None:
        """Initialize search flow state."""
        super().__init__()
        self._selected_symbols = []
        self._search_results = []
        self._search_choices = {}
        self._last_query = ""

    async def async_step_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a Yahoo Finance search query."""
        errors: dict[str, str] = {}
        query_default = self._last_query

        if user_input is not None:
            query = str(user_input.get(CONF_SEARCH_QUERY, "") or "")
            self._last_query = query
            query_default = query
            resolved = resolve_search_query(query)
            if not resolved:
                errors["base"] = "no_results"
            else:
                try:
                    session = async_get_clientsession(self.hass)
                    results = await async_search_yahoo(session, resolved)
                except _SEARCH_EXCEPTIONS:
                    errors["base"] = "search_failed"
                else:
                    if results:
                        self._search_results = list(results)
                        self._search_choices = {
                            format_result_label(result): result.symbol
                            for result in results
                        }
                        return await self.async_step_search_results()
                    errors["base"] = "no_results"

        return self.async_show_form(
            step_id="search",
            data_schema=_search_schema(query_default),
            errors=errors,
        )

    async def async_step_search_results(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the search results selection."""
        if not self._search_results:
            return await self.async_step_search()

        if user_input is not None:
            selection = user_input.get(CONF_SEARCH_SELECTION, [])
            if isinstance(selection, str):
                selection = [selection]
            elif selection is None:
                selection = []
            known = {symbol.upper() for symbol in self._selected_symbols}
            for item in selection:
                symbol = self._search_choices.get(item, item)
                if not isinstance(symbol, str):
                    continue
                symbol = symbol.strip()
                if symbol and symbol.upper() not in known:
                    self._selected_symbols.append(symbol)
                    known.add(symbol.upper())
            if bool(user_input.get(CONF_SEARCH_AGAIN, False)):
                return await self.async_step_search()
            return await self._async_search_completed()

        return self.async_show_form(
            step_id="search_results",
            data_schema=_search_results_schema(list(self._search_choices)),
        )

    async def _async_search_completed(self) -> ConfigFlowResult:
        """Finish the search flow."""
        raise NotImplementedError


class YahooFinanceConfigFlow(_YahooFinanceSearchFlowMixin, ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Yahoo Finance."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> YahooFinanceOptionsFlow:
        """Return the options flow."""
        return YahooFinanceOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial setup menu."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["search", "manual"],
        )

    async def _async_search_completed(self) -> ConfigFlowResult:
        """Continue to the shared symbols/options form with selected symbols."""
        return await self.async_step_manual()

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the shared symbols/options form and create the entry."""
        errors: dict[str, str] = {}
        values = _initial_values()
        if self._selected_symbols:
            values[CONF_SYMBOLS] = format_symbols_text(
                [{CONF_SYMBOL: symbol} for symbol in self._selected_symbols]
            )

        if user_input is not None:
            normalized, errors = _validate_input(self.hass, user_input)
            if not errors and normalized is not None:
                title = str(user_input.get(CONF_NAME) or "").strip() or DEFAULT_TITLE
                await self.async_set_unique_id(f"user_{uuid4().hex}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=title, data=normalized)
            values.update(user_input)

        return self.async_show_form(
            step_id="manual",
            data_schema=_build_schema(values),
            errors=errors,
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Import the legacy YAML configuration once."""
        await self.async_set_unique_id(YAML_IMPORT_UNIQUE_ID)
        self._abort_if_unique_id_configured()

        try:
            normalized = normalize_config(import_data)
        except ValueError:
            return self.async_abort(reason="invalid_config")

        if not normalized[CONF_SYMBOLS]:
            return self.async_abort(reason="invalid_config")

        imported_symbols = {item[CONF_SYMBOL] for item in normalized[CONF_SYMBOLS]}
        if imported_symbols & _existing_symbols(
            self.hass, exclude_unique_id=YAML_IMPORT_UNIQUE_ID
        ):
            return self.async_abort(reason="duplicate_symbol")

        return self.async_create_entry(title=DEFAULT_TITLE, data=normalized)


class YahooFinanceOptionsFlow(_YahooFinanceSearchFlowMixin, OptionsFlowWithReload):
    """Edit the symbols and global options of a Yahoo Finance entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["settings", "search"],
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the integration settings and symbols."""
        values = _initial_values(merged_entry_config(self.config_entry))
        values[CONF_NAME] = self.config_entry.title or DEFAULT_TITLE
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized, errors = _validate_input(
                self.hass,
                user_input,
                exclude_entry_id=self.config_entry.entry_id,
            )
            if not errors and normalized is not None:
                title = str(user_input.get(CONF_NAME) or "").strip() or DEFAULT_TITLE
                if title != self.config_entry.title:
                    self.hass.config_entries.async_update_entry(
                        self.config_entry, title=title
                    )
                return self.async_create_entry(title="", data=normalized)
            values.update(user_input)

        return self.async_show_form(
            step_id="settings",
            data_schema=_build_schema(values),
            errors=errors,
        )

    async def _async_search_completed(self) -> ConfigFlowResult:
        """Merge selected symbols into the existing entry options and save."""
        current = merged_entry_config(self.config_entry)
        symbols = [dict(item) for item in current.get(CONF_SYMBOLS, [])]
        known = {str(item[CONF_SYMBOL]).upper() for item in symbols}
        for symbol in self._selected_symbols:
            normalized_symbol = symbol.strip().upper()
            if normalized_symbol and normalized_symbol not in known:
                symbols.append({CONF_SYMBOL: normalized_symbol})
                known.add(normalized_symbol)

        merged = {**current, CONF_SYMBOLS: symbols}
        candidate = {
            CONF_SYMBOLS: format_symbols_text(symbols),
            CONF_SCAN_INTERVAL: merged.get(CONF_SCAN_INTERVAL),
            CONF_TARGET_CURRENCY: merged.get(CONF_TARGET_CURRENCY, ""),
            CONF_DECIMAL_PLACES: merged.get(
                CONF_DECIMAL_PLACES, DEFAULT_CONF_DECIMAL_PLACES
            ),
            **{option: bool(merged.get(option, False)) for option in BOOLEAN_OPTIONS},
        }
        normalized, errors = _validate_input(
            self.hass,
            candidate,
            exclude_entry_id=self.config_entry.entry_id,
        )
        if errors or normalized is None:
            if normalized is not None:
                valid_symbols = {
                    str(item[CONF_SYMBOL]).upper()
                    for item in normalized.get(CONF_SYMBOLS, [])
                }
            else:
                other_symbols = _existing_symbols(
                    self.hass, exclude_entry_id=self.config_entry.entry_id
                )
                valid_symbols = {
                    str(item[CONF_SYMBOL]).upper()
                    for item in symbols
                    if str(item[CONF_SYMBOL]).upper() not in other_symbols
                }
            self._selected_symbols = [
                symbol
                for symbol in self._selected_symbols
                if symbol.strip().upper() in valid_symbols
            ]
            return self.async_show_form(
                step_id="search_results",
                data_schema=_search_results_schema(list(self._search_choices)),
                errors={"base": next(iter(errors.values()), "invalid_config")},
            )
        return self.async_create_entry(title="", data=normalized)
