"""Shared configuration model for the Yahoo Finance integration."""

from __future__ import annotations

from datetime import timedelta
import math
from typing import Any

from .const import (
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
    MINIMUM_SCAN_INTERVAL_SECONDS,
)

BOOLEAN_OPTIONS: tuple[str, ...] = (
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

_TRUE_VALUES = {"true", "yes", "on", "1"}
_FALSE_VALUES = {"false", "no", "off", "0", ""}


def _to_bool(value: Any) -> bool:
    """Convert a configuration value to boolean."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        if value in (0, 1):
            return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_VALUES:
            return True
        if text in _FALSE_VALUES:
            return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def _normalize_target_currency(value: Any) -> str:
    """Normalize a target currency code."""
    if value is None:
        return ""
    return str(value).strip().upper()


def _normalize_scan_interval(value: Any, default: int | str | None = None) -> int | str | None:
    """Normalize scan_interval to seconds (>= 30), 'manual' or default."""
    if value is None or value == "":
        return default

    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    elif isinstance(value, bool):
        raise ValueError(f"Invalid scan interval: {value!r}")
    elif isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        text = value.strip().lower()
        if text == MANUAL_SCAN_INTERVAL:
            return MANUAL_SCAN_INTERVAL
        try:
            seconds = float(text)
        except ValueError as err:
            raise ValueError(f"Invalid scan interval: {value!r}") from err
    else:
        raise ValueError(f"Invalid scan interval: {value!r}")

    if not math.isfinite(seconds):
        raise ValueError(f"Invalid scan interval: {value!r}")

    if seconds != int(seconds) or int(seconds) < MINIMUM_SCAN_INTERVAL_SECONDS:
        raise ValueError(
            f"Scan interval must be at least {MINIMUM_SCAN_INTERVAL_SECONDS} seconds: {value!r}"
        )
    return int(seconds)


def _normalize_decimal_places(value: Any) -> int:
    """Normalize decimal_places to an integer."""
    if value is None or value == "":
        return DEFAULT_CONF_DECIMAL_PLACES
    if isinstance(value, bool):
        raise ValueError(f"Invalid decimal places: {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"Invalid decimal places: {value!r}") from err


def normalize_config(raw: dict) -> dict:
    """Normalize a YAML/flow config into the canonical dictionary form."""
    raw = raw or {}

    symbols: list[dict] = []
    seen: set[str] = set()

    for value in raw.get(CONF_SYMBOLS, []) or []:
        if isinstance(value, str):
            symbol = value.strip().upper()
            if not symbol:
                raise ValueError("Symbol cannot be empty")
            entry: dict = {CONF_SYMBOL: symbol}
        elif isinstance(value, dict):
            raw_symbol = value.get(CONF_SYMBOL)
            if not isinstance(raw_symbol, str) or not raw_symbol.strip():
                raise ValueError(f"Invalid symbol definition: {value!r}")
            symbol = raw_symbol.strip().upper()
            entry = {CONF_SYMBOL: symbol}

            target_currency = _normalize_target_currency(
                value.get(CONF_TARGET_CURRENCY)
            )
            if target_currency:
                entry[CONF_TARGET_CURRENCY] = target_currency

            scan_interval = value.get(CONF_SCAN_INTERVAL)
            if scan_interval is not None and scan_interval != "":
                entry[CONF_SCAN_INTERVAL] = _normalize_scan_interval(scan_interval)

            if CONF_NO_UNIT in value and _to_bool(value[CONF_NO_UNIT]):
                entry[CONF_NO_UNIT] = True
        else:
            raise ValueError(f"Invalid symbol definition: {value!r}")

        if symbol in seen:
            continue
        seen.add(symbol)
        symbols.append(entry)

    normalized: dict = {
        CONF_SYMBOLS: symbols,
        CONF_SCAN_INTERVAL: _normalize_scan_interval(
            raw.get(CONF_SCAN_INTERVAL), DEFAULT_SCAN_INTERVAL_SECONDS
        ),
        CONF_TARGET_CURRENCY: _normalize_target_currency(
            raw.get(CONF_TARGET_CURRENCY)
        ),
        CONF_DECIMAL_PLACES: _normalize_decimal_places(
            raw.get(CONF_DECIMAL_PLACES, DEFAULT_CONF_DECIMAL_PLACES)
        ),
    }
    for option in BOOLEAN_OPTIONS:
        normalized[option] = _to_bool(raw.get(option, False))

    return normalized


def parse_symbols_text(text: str) -> list[dict]:
    """Parse the UI symbols textarea into symbol dictionaries."""
    symbols: list[dict] = []
    if not text:
        return symbols

    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue

        parts = [part.strip() for part in line.split(";")]
        if len(parts) > 4:
            raise ValueError(
                f"Line {line_number}: expected at most 4 fields, got {len(parts)}"
            )

        symbol = parts[0].upper()
        if not symbol:
            raise ValueError(f"Line {line_number}: missing symbol")
        entry: dict = {CONF_SYMBOL: symbol}

        if len(parts) > 1:
            target_currency = parts[1].upper()
            if target_currency:
                entry[CONF_TARGET_CURRENCY] = target_currency

        if len(parts) > 2 and parts[2]:
            entry[CONF_SCAN_INTERVAL] = _normalize_scan_interval(parts[2])

        if len(parts) > 3 and parts[3]:
            value = parts[3].lower()
            if value == "no_unit" or _to_bool(parts[3]):
                entry[CONF_NO_UNIT] = True

        symbols.append(entry)

    return symbols


def format_symbols_text(symbols: list[dict]) -> str:
    """Format symbols dictionaries for the UI textarea."""
    lines: list[str] = []
    for entry in symbols or []:
        symbol = str(entry[CONF_SYMBOL]).strip()
        target_currency = _normalize_target_currency(entry.get(CONF_TARGET_CURRENCY))
        scan_interval = entry.get(CONF_SCAN_INTERVAL)
        no_unit = _to_bool(entry.get(CONF_NO_UNIT, False))

        scan_text = ""
        if scan_interval is not None and scan_interval != "":
            if isinstance(scan_interval, timedelta):
                scan_text = str(int(scan_interval.total_seconds()))
            else:
                scan_text = str(scan_interval).strip()

        if no_unit:
            lines.append(f"{symbol};{target_currency};{scan_text};true")
        elif scan_text:
            lines.append(f"{symbol};{target_currency};{scan_text}")
        elif target_currency:
            lines.append(f"{symbol};{target_currency}")
        else:
            lines.append(symbol)

    return "\n".join(lines)


def merged_entry_config(entry: Any) -> dict:
    """Merge entry data and options (options win) and normalize the result."""
    data = getattr(entry, "data", None) or {}
    options = getattr(entry, "options", None) or {}
    return normalize_config({**data, **options})


def resolve_scan_interval(symbol: dict, global_interval: int | str) -> int | None:
    """Resolve effective scan interval: symbol override, global, or None for manual."""
    override = symbol.get(CONF_SCAN_INTERVAL) if isinstance(symbol, dict) else None
    value = override if override is not None and override != "" else global_interval
    if value is None or value == "":
        return None
    normalized = _normalize_scan_interval(value)
    if normalized == MANUAL_SCAN_INTERVAL:
        return None
    return int(normalized)
