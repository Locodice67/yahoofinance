"""Config flow for the Yahoo Finance integration."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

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

YAML_IMPORT_UNIQUE_ID = "yaml_import"
DEFAULT_TITLE = "Yahoo Finance"


def _initial_values(config: dict | None = None) -> dict[str, Any]:
    """Build UI form values from a normalized integration config."""
    config = config or {}
    interval = config.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS)
    return {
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


class YahooFinanceConfigFlow(ConfigFlow, domain=DOMAIN):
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
        """Handle the initial setup form."""
        errors: dict[str, str] = {}
        values = _initial_values()

        if user_input is not None:
            normalized, errors = _validate_input(self.hass, user_input)
            if not errors and normalized is not None:
                await self.async_set_unique_id(f"user_{uuid4().hex}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=DEFAULT_TITLE, data=normalized)
            values.update(user_input)

        return self.async_show_form(
            step_id="user",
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


class YahooFinanceOptionsFlow(OptionsFlowWithReload):
    """Edit the symbols and global options of a Yahoo Finance entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the integration options."""
        values = _initial_values(merged_entry_config(self.config_entry))
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized, errors = _validate_input(
                self.hass,
                user_input,
                exclude_entry_id=self.config_entry.entry_id,
            )
            if not errors and normalized is not None:
                return self.async_create_entry(title="", data=normalized)
            values.update(user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(values),
            errors=errors,
        )
