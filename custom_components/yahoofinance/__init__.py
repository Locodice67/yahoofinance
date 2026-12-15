"""The Yahoo finance component.

https://github.com/iprak/yahoofinance
"""

from __future__ import annotations

from datetime import timedelta
from functools import partial
import inspect

import voluptuous as vol

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import (
    CONF_SCAN_INTERVAL,
    EVENT_HOMEASSISTANT_STOP,
    SERVICE_RELOAD,
    Platform,
)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .config_model import merged_entry_config, resolve_scan_interval
from .const import (
    CONF_DECIMAL_PLACES,
    CONF_INCLUDE_DIVIDEND_VALUES,
    CONF_INCLUDE_FIFTY_DAY_VALUES,
    CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
    CONF_INCLUDE_POST_VALUES,
    CONF_INCLUDE_PRE_VALUES,
    CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
    CONF_NO_UNIT,
    CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
    CONF_SHOW_OFF_MARKET_VALUES,
    CONF_SHOW_TRENDING_ICON,
    CONF_SYMBOL,
    CONF_SYMBOLS,
    CONF_TARGET_CURRENCY,
    DEFAULT_CONF_DECIMAL_PLACES,
    DEFAULT_CONF_INCLUDE_DIVIDEND_VALUES,
    DEFAULT_CONF_INCLUDE_FIFTY_DAY_VALUES,
    DEFAULT_CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
    DEFAULT_CONF_INCLUDE_POST_VALUES,
    DEFAULT_CONF_INCLUDE_PRE_VALUES,
    DEFAULT_CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
    DEFAULT_CONF_NO_UNIT,
    DEFAULT_CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
    DEFAULT_CONF_SHOW_OFF_MARKET_VALUES,
    DEFAULT_CONF_SHOW_TRENDING_ICON,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
    HASS_DATA_WEBSESSION,
    LOGGER,
    MANUAL_SCAN_INTERVAL,
    MAX_LINE_SIZE,
    MINIMUM_SCAN_INTERVAL,
    SERVICE_REFRESH,
)
from .coordinator import CrumbCoordinator, YahooSymbolUpdateCoordinator
from .dataclasses import SymbolDefinition, YahooFinanceEntryRuntimeData

BASIC_SYMBOL_SCHEMA = vol.All(cv.string, vol.Upper)


def minimum_scan_interval(value: timedelta) -> timedelta:
    """Validate scan_interval is the minimum value."""
    if value < MINIMUM_SCAN_INTERVAL:
        raise vol.Invalid(f"Scan interval should be at least {MINIMUM_SCAN_INTERVAL.total_seconds()} seconds")
    return value


MANUAL_SCAN_INTERVAL_SCHEMA = vol.All(vol.Lower, MANUAL_SCAN_INTERVAL)
CUSTOM_SCAN_INTERVAL_SCHEMA = vol.All(cv.time_period, minimum_scan_interval)
SCAN_INTERVAL_SCHEMA = vol.Any(MANUAL_SCAN_INTERVAL_SCHEMA, CUSTOM_SCAN_INTERVAL_SCHEMA)

COMPLEX_SYMBOL_SCHEMA = vol.All(
    dict,
    vol.Schema(
        {
            vol.Required("symbol"): BASIC_SYMBOL_SCHEMA,
            vol.Optional(CONF_TARGET_CURRENCY): BASIC_SYMBOL_SCHEMA,
            vol.Optional(CONF_SCAN_INTERVAL): SCAN_INTERVAL_SCHEMA,
            vol.Optional(CONF_NO_UNIT, default=DEFAULT_CONF_NO_UNIT): cv.boolean,
        }
    ),
)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_SYMBOLS): vol.All(
                    cv.ensure_list,
                    [vol.Any(BASIC_SYMBOL_SCHEMA, COMPLEX_SYMBOL_SCHEMA)],
                ),
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=timedelta(seconds=DEFAULT_SCAN_INTERVAL_SECONDS),
                ): SCAN_INTERVAL_SCHEMA,
                vol.Optional(CONF_TARGET_CURRENCY): vol.All(cv.string, vol.Upper),
                vol.Optional(
                    CONF_SHOW_TRENDING_ICON, default=DEFAULT_CONF_SHOW_TRENDING_ICON
                ): cv.boolean,
                vol.Optional(
                    CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
                    default=DEFAULT_CONF_SHOW_CURRENCY_SYMBOL_AS_UNIT,
                ): cv.boolean,
                vol.Optional(
                    CONF_DECIMAL_PLACES, default=DEFAULT_CONF_DECIMAL_PLACES
                ): vol.Coerce(int),
                vol.Optional(
                    CONF_INCLUDE_FIFTY_DAY_VALUES,
                    default=DEFAULT_CONF_INCLUDE_FIFTY_DAY_VALUES,
                ): cv.boolean,
                vol.Optional(
                    CONF_INCLUDE_POST_VALUES, default=DEFAULT_CONF_INCLUDE_POST_VALUES
                ): cv.boolean,
                vol.Optional(
                    CONF_INCLUDE_PRE_VALUES, default=DEFAULT_CONF_INCLUDE_PRE_VALUES
                ): cv.boolean,
                vol.Optional(
                    CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
                    default=DEFAULT_CONF_INCLUDE_TWO_HUNDRED_DAY_VALUES,
                ): cv.boolean,
                vol.Optional(
                    CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
                    default=DEFAULT_CONF_INCLUDE_FIFTY_TWO_WEEK_VALUES,
                ): cv.boolean,
                vol.Optional(
                    CONF_INCLUDE_DIVIDEND_VALUES,
                    default=DEFAULT_CONF_INCLUDE_DIVIDEND_VALUES,
                ): cv.boolean,
                vol.Optional(
                    CONF_SHOW_OFF_MARKET_VALUES,
                    default=DEFAULT_CONF_SHOW_OFF_MARKET_VALUES,
                ): cv.boolean,
            }
        )
    },
    # The complete HA configuration is passed down to`async_setup`, allow the extra keys.
    extra=vol.ALLOW_EXTRA,
)


def normalize_input_symbols(defined_symbols: list) -> list[SymbolDefinition]:
    """Normalize input and remove duplicates."""
    symbols = set()
    symbol_definitions: list[SymbolDefinition] = []

    for value in defined_symbols:
        if isinstance(value, str):
            if value not in symbols:
                symbols.add(value)
                symbol_definitions.append(SymbolDefinition(value))
        else:
            symbol = value["symbol"]
            if symbol not in symbols:
                symbols.add(symbol)
                symbol_definitions.append(
                    SymbolDefinition(
                        symbol,
                        target_currency=value.get(CONF_TARGET_CURRENCY),
                        scan_interval=value.get(CONF_SCAN_INTERVAL),
                        no_unit=value.get(CONF_NO_UNIT),
                    )
                )

    return symbol_definitions


async def _async_handle_refresh_symbols(
    hass: HomeAssistant, _call: ServiceCall
) -> None:
    """Refresh symbol data for every loaded Yahoo Finance entry."""
    LOGGER.info("Processing refresh_symbols")

    seen: set[int] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        coordinators = getattr(runtime, "coordinators", None) or {}
        for coordinator in coordinators.values():
            if id(coordinator) in seen:
                continue
            seen.add(id(coordinator))
            await coordinator.async_refresh()


async def _async_handle_reload(hass: HomeAssistant, _call: ServiceCall) -> None:
    """Reload every Yahoo Finance config entry."""
    LOGGER.info("Processing reload")
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register Yahoo Finance services once."""
    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH):
        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH,
            partial(_async_handle_refresh_symbols, hass),
        )
    if not hass.services.has_service(DOMAIN, SERVICE_RELOAD):
        hass.services.async_register(
            DOMAIN,
            SERVICE_RELOAD,
            partial(_async_handle_reload, hass),
        )


async def _async_import_yaml_config(
    hass: HomeAssistant, domain_config: dict
) -> None:
    """Trigger the YAML import flow and log its outcome."""
    try:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data=domain_config,
        )

        if isinstance(result, dict):
            result_type = result.get("type")
            reason = result.get("reason")
            if result_type == "abort":
                if reason == "already_configured":
                    LOGGER.debug("YAML import aborted for %s: %s", DOMAIN, reason)
                else:
                    LOGGER.warning("YAML import aborted for %s: %s", DOMAIN, reason)
            elif result_type == "create_entry":
                LOGGER.info("YAML configuration imported into a config entry")
            else:
                LOGGER.info(
                    "YAML import flow completed for %s: type=%s reason=%s",
                    DOMAIN,
                    result_type,
                    reason,
                )
        else:
            LOGGER.info("YAML import flow completed for %s: %r", DOMAIN, result)
    except Exception:
        LOGGER.exception("YAML import failed for %s", DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the component."""
    await async_setup_services(hass)

    if DOMAIN in config:
        hass.async_create_task(_async_import_yaml_config(hass, config[DOMAIN]))

    return True


def _get_shared_websession(hass: HomeAssistant):
    """Return the HTTP session shared by all entries for this hass instance."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    websession = domain_data.get(HASS_DATA_WEBSESSION)
    if websession is None or getattr(websession, "closed", False) is True:
        # The session is shared across config entry reloads and is closed only
        # when Home Assistant stops.
        # Testing showed that the response header for initial request can go up to 40KB
        websession = async_create_clientsession(
            hass,
            auto_cleanup=False,
            max_field_size=MAX_LINE_SIZE,
            max_line_size=MAX_LINE_SIZE,
        )
        domain_data[HASS_DATA_WEBSESSION] = websession

        async def _close_websession(_event) -> None:
            if getattr(websession, "closed", False) is not True:
                await websession.close()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _close_websession)
        LOGGER.debug("Created shared Yahoo Finance HTTP session")
    return websession


async def _async_shutdown_coordinators(coordinators) -> None:
    """Shut down every coordinator in the iterable."""
    for coordinator in coordinators:
        shutdown = getattr(coordinator, "async_shutdown", None)
        if shutdown is None:
            continue
        result = shutdown()
        if inspect.isawaitable(result):
            await result


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Yahoo Finance from a config entry."""
    await async_setup_services(hass)

    config = merged_entry_config(entry)

    symbols_by_scan_interval: dict[int | None, list[str]] = {}
    for symbol_config in config[CONF_SYMBOLS]:
        scan_interval = resolve_scan_interval(
            symbol_config, config[CONF_SCAN_INTERVAL]
        )
        symbols_by_scan_interval.setdefault(scan_interval, []).append(
            symbol_config[CONF_SYMBOL]
        )

    websession = _get_shared_websession(hass)

    # Using a shared instance to keep the last successful cookies.
    crumb_coordinator = CrumbCoordinator.acquire(hass, websession)
    coordinators: dict[int | None, YahooSymbolUpdateCoordinator] = {}

    try:
        try:
            crumb = await crumb_coordinator.try_get_crumb_cookies()
        except Exception as err:
            LOGGER.warning("Error while retrieving Yahoo Finance crumb: %s", err)
            raise ConfigEntryNotReady(
                "Unable to retrieve Yahoo Finance crumb"
            ) from err

        if crumb is None:
            delay = crumb_coordinator.retry_duration
            LOGGER.warning(
                "Unable to get crumb, re-trying setup in %d seconds", delay
            )
            raise ConfigEntryNotReady(
                f"Unable to get Yahoo Finance crumb, retry in {delay} seconds"
            )

        for key_scan_interval, symbols in symbols_by_scan_interval.items():
            LOGGER.info(
                "Creating coordinator with scan_interval %s for symbols %s",
                key_scan_interval,
                symbols,
            )
            update_interval: timedelta | str = (
                timedelta(seconds=key_scan_interval)
                if key_scan_interval is not None
                else MANUAL_SCAN_INTERVAL
            )
            coordinator = YahooSymbolUpdateCoordinator(
                symbols, hass, update_interval, crumb_coordinator, websession
            )
            coordinators[key_scan_interval] = coordinator

        entry.runtime_data = YahooFinanceEntryRuntimeData(
            config=config, coordinators=coordinators
        )

        for key_scan_interval, coordinator in coordinators.items():
            LOGGER.info(
                "Requesting initial data from coordinator with update interval of %s",
                key_scan_interval,
            )
            await coordinator.async_refresh()

        for coordinator in coordinators.values():
            if not coordinator.last_update_success:
                LOGGER.debug(
                    "Coordinator did not report any data, requesting async_refresh"
                )
                hass.async_create_task(coordinator.async_request_refresh())

        await hass.config_entries.async_forward_entry_setups(
            entry, [Platform.SENSOR]
        )
        return True
    except Exception:
        await _async_shutdown_coordinators(coordinators.values())
        CrumbCoordinator.release()
        entry.runtime_data = None
        raise


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Yahoo Finance config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, [Platform.SENSOR]
    )
    if not unload_ok:
        return False

    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None:
        coordinators = getattr(runtime, "coordinators", None) or {}
        await _async_shutdown_coordinators(coordinators.values())
        CrumbCoordinator.release()
        entry.runtime_data = None

    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload a Yahoo Finance config entry."""
    await hass.config_entries.async_reload(entry.entry_id)


def convert_to_float(value) -> float | None:
    """Convert specified value to float."""
    try:
        return float(value)
    except:  # noqa: E722 pylint: disable=bare-except
        return None
