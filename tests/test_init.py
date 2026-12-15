"""Tests for Yahoo Finance component."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.yahoofinance import (
    CONFIG_SCHEMA,
    _get_shared_websession,
    async_reload_entry,
    async_setup,
    async_setup_entry,
    async_unload_entry,
    convert_to_float,
)
from custom_components.yahoofinance.config_model import merged_entry_config
from custom_components.yahoofinance.const import (
    CONF_DECIMAL_PLACES,
    CONF_SCAN_INTERVAL,
    CONF_SHOW_TRENDING_ICON,
    CONF_SYMBOLS,
    CONF_TARGET_CURRENCY,
    DOMAIN,
    HASS_DATA_WEBSESSION,
    MANUAL_SCAN_INTERVAL,
    MAX_LINE_SIZE,
    MINIMUM_SCAN_INTERVAL,
    SERVICE_REFRESH,
)
from custom_components.yahoofinance.coordinator import CrumbCoordinator
from custom_components.yahoofinance.dataclasses import (
    SymbolDefinition,
    YahooFinanceEntryRuntimeData,
)
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, SERVICE_RELOAD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.setup import async_setup_component

from . import TEST_CRUMB

YSUC = "custom_components.yahoofinance.YahooSymbolUpdateCoordinator"
YCC = "custom_components.yahoofinance.CrumbCoordinator"
YACS = "custom_components.yahoofinance.async_create_clientsession"


def build_mock_coordinator():
    """Build a mock YahooSymbolUpdateCoordinator."""
    coordinator = MagicMock()
    coordinator.async_refresh = AsyncMock(return_value=None)
    coordinator.async_request_refresh = AsyncMock(return_value=None)
    coordinator.async_shutdown = AsyncMock(return_value=None)
    coordinator.last_update_success = False
    coordinator.data = None
    return coordinator


def build_mock_websession():
    """Build a mock aiohttp session whose close() is awaitable."""
    session = MagicMock()
    session.closed = False
    session.close = AsyncMock()
    return session


def build_entry(data, options=None, entry_id="test-entry"):
    """Build a minimal config entry stand-in."""
    return SimpleNamespace(
        entry_id=entry_id,
        data=data,
        options=options or {},
        runtime_data=None,
    )


@pytest.mark.parametrize(
    "domain_config",
    [
        # a is invalid interval
        {CONF_SYMBOLS: ["xyz"], CONF_SCAN_INTERVAL: "a"},
        # less than MINIMUM_SCAN_INTERVAL
        {
            CONF_SYMBOLS: ["xyz"],
            CONF_SCAN_INTERVAL: MINIMUM_SCAN_INTERVAL + timedelta(seconds=-1),
        },
        {CONF_SYMBOLS: ["xyz"], CONF_SCAN_INTERVAL: None},
    ],
)
async def test_invalid_global_scan_interval(
    hass: HomeAssistant, domain_config, enable_custom_integrations: None
) -> None:
    """Check for invalid scan_interval."""
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: domain_config}) is False


async def test_setup_registers_services_without_yaml_import(
    hass: HomeAssistant,
) -> None:
    """Services are registered and no import flow is scheduled without YAML."""
    with patch.object(
        hass.config_entries.flow, "async_init", AsyncMock()
    ) as mock_flow:
        assert await async_setup(hass, {}) is True
        await hass.async_block_till_done()

    assert hass.services.has_service(DOMAIN, SERVICE_REFRESH)
    assert hass.services.has_service(DOMAIN, SERVICE_RELOAD)
    assert mock_flow.call_count == 0


async def test_setup_triggers_yaml_import_flow(hass: HomeAssistant) -> None:
    """YAML configuration schedules the import flow with the domain data."""
    import_data = {CONF_SYMBOLS: ["xyz"], CONF_SCAN_INTERVAL: 3600}
    with patch.object(
        hass.config_entries.flow,
        "async_init",
        AsyncMock(return_value={"type": "create_entry"}),
    ) as mock_flow:
        assert await async_setup(hass, {DOMAIN: import_data}) is True
        await hass.async_block_till_done()

    mock_flow.assert_awaited_once_with(
        DOMAIN,
        context={"source": SOURCE_IMPORT},
        data=import_data,
    )
    assert hass.services.has_service(DOMAIN, SERVICE_REFRESH)
    assert hass.services.has_service(DOMAIN, SERVICE_RELOAD)


async def test_setup_yaml_import_failure_is_logged_not_raised(
    hass: HomeAssistant,
) -> None:
    """A failing YAML import task is logged and does not raise."""
    import_data = {CONF_SYMBOLS: ["xyz"]}
    with (
        patch.object(
            hass.config_entries.flow,
            "async_init",
            AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch("custom_components.yahoofinance.LOGGER") as mock_logger,
    ):
        assert await async_setup(hass, {DOMAIN: import_data}) is True
        await hass.async_block_till_done()

    mock_logger.exception.assert_called_once_with(
        "YAML import failed for %s", DOMAIN
    )


async def test_services_registration_is_idempotent(hass: HomeAssistant) -> None:
    """Repeated setup or setup entry does not duplicate service handlers."""
    assert await async_setup(hass, {}) is True
    with patch.object(
        hass.config_entries.flow, "async_init", AsyncMock()
    ) as mock_flow:
        assert await async_setup(hass, {DOMAIN: {CONF_SYMBOLS: ["xyz"]}}) is True
        await hass.async_block_till_done()
    assert mock_flow.call_count == 1

    entry = build_entry({CONF_SYMBOLS: ["xyz"]})
    with (
        patch(YSUC, side_effect=lambda *args, **kwargs: build_mock_coordinator()),
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        await hass.async_block_till_done()

    assert hass.services.has_service(DOMAIN, SERVICE_REFRESH)
    assert hass.services.has_service(DOMAIN, SERVICE_RELOAD)


async def test_setup_entry_normalizes_config_and_groups_coordinators(
    hass: HomeAssistant,
) -> None:
    """Setup entry normalizes config and creates one coordinator per interval."""
    entry = build_entry(
        {
            CONF_SYMBOLS: [
                "aapl",
                {"symbol": "msft", CONF_SCAN_INTERVAL: 300},
                {"symbol": "tsla", CONF_TARGET_CURRENCY: "eur", "no_unit": True},
            ],
            CONF_SCAN_INTERVAL: 600,
            CONF_SHOW_TRENDING_ICON: False,
        },
        options={
            CONF_SCAN_INTERVAL: 600,
            CONF_DECIMAL_PLACES: 3,
            CONF_SHOW_TRENDING_ICON: True,
        },
    )
    coordinators = []

    def build_coordinator(*args, **kwargs):
        coordinator = build_mock_coordinator()
        coordinators.append(coordinator)
        return coordinator

    with (
        patch(YSUC, side_effect=build_coordinator) as mock_class,
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)
        ) as mock_forward,
    ):
        assert await async_setup_entry(hass, entry) is True
        await hass.async_block_till_done()

    assert entry.runtime_data.config == merged_entry_config(entry)
    config = entry.runtime_data.config
    assert config[CONF_DECIMAL_PLACES] == 3
    assert config[CONF_SHOW_TRENDING_ICON] is True
    assert config[CONF_TARGET_CURRENCY] == ""
    assert config[CONF_SYMBOLS][0] == {"symbol": "AAPL"}
    assert config[CONF_SYMBOLS][1] == {"symbol": "MSFT", CONF_SCAN_INTERVAL: 300}
    assert config[CONF_SYMBOLS][2] == {
        "symbol": "TSLA",
        CONF_TARGET_CURRENCY: "EUR",
        "no_unit": True,
    }

    assert set(entry.runtime_data.coordinators) == {600, 300}
    assert mock_class.call_count == 2
    calls_by_interval = {}
    for call in mock_class.call_args_list:
        symbols, _hass, update_interval, crumb, _session = call.args
        calls_by_interval[update_interval] = symbols
        assert crumb is not None
    assert calls_by_interval[timedelta(seconds=600)] == ["AAPL", "TSLA"]
    assert calls_by_interval[timedelta(seconds=300)] == ["MSFT"]

    for coordinator in coordinators:
        assert coordinator.async_refresh.await_count == 1
        assert coordinator.async_request_refresh.await_count == 1

    mock_forward.assert_awaited_once_with(entry, ["sensor"])


async def test_setup_entry_manual_scan_interval(hass: HomeAssistant) -> None:
    """Manual symbol override resolves to a None coordinator key."""
    entry = build_entry(
        {
            CONF_SYMBOLS: [
                {"symbol": "aapl", CONF_SCAN_INTERVAL: MANUAL_SCAN_INTERVAL}
            ],
            CONF_SCAN_INTERVAL: 3600,
        }
    )
    with (
        patch(YSUC, side_effect=lambda *args, **kwargs: build_mock_coordinator()) as mock_class,
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        await hass.async_block_till_done()

    assert list(entry.runtime_data.coordinators) == [None]
    _symbols, _hass, update_interval, _crumb, _session = mock_class.call_args.args
    assert update_interval == MANUAL_SCAN_INTERVAL


async def test_setup_optionally_requests_coordinator_refresh(
    hass: HomeAssistant,
) -> None:
    """Setup requests another refresh when the initial refresh failed."""
    entry = build_entry({CONF_SYMBOLS: ["xyz"]})
    mock_instance = build_mock_coordinator()

    with (
        patch(YSUC, return_value=mock_instance),
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        await hass.async_block_till_done()

    assert mock_instance.async_refresh.await_count == 1
    assert mock_instance.async_request_refresh.await_count == 1


async def test_unload_entry_shuts_down_coordinators_and_releases_crumb(
    hass: HomeAssistant,
) -> None:
    """Unload stops entry coordinators and releases the shared crumb."""
    entry = build_entry(
        {
            CONF_SYMBOLS: [
                "aapl",
                {"symbol": "msft", CONF_SCAN_INTERVAL: 300},
            ],
            CONF_SCAN_INTERVAL: 600,
        }
    )
    coordinators = []

    def build_coordinator(*args, **kwargs):
        coordinator = build_mock_coordinator()
        coordinators.append(coordinator)
        return coordinator

    with (
        patch(YSUC, side_effect=build_coordinator),
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        await hass.async_block_till_done()

    assert CrumbCoordinator._reference_count == 1

    with patch.object(
        hass.config_entries, "async_unload_platforms", AsyncMock(return_value=True)
    ) as mock_unload:
        assert await async_unload_entry(hass, entry) is True
        await hass.async_block_till_done()

    mock_unload.assert_awaited_once_with(entry, ["sensor"])
    for coordinator in coordinators:
        assert coordinator.async_shutdown.await_count == 1
    assert entry.runtime_data is None
    assert CrumbCoordinator._reference_count == 0


def test_yaml_schema_default_scan_interval_is_21600() -> None:
    """YAML schema defaults scan_interval to 21600 seconds (6 hours)."""
    validated = CONFIG_SCHEMA({DOMAIN: {CONF_SYMBOLS: ["xyz"]}})
    assert validated[DOMAIN][CONF_SCAN_INTERVAL] == timedelta(seconds=21600)


async def test_crumb_reference_counting_preserves_singleton() -> None:
    """Shared crumb singleton and valid crumb survive the last release."""
    hass = MagicMock()
    websession = build_mock_websession()

    first = CrumbCoordinator.acquire(hass, websession)
    first.crumb = TEST_CRUMB
    second = CrumbCoordinator.acquire(hass, websession)
    assert first is second
    assert CrumbCoordinator._reference_count == 2

    CrumbCoordinator.release()
    assert CrumbCoordinator._reference_count == 1
    assert CrumbCoordinator._instance is first

    CrumbCoordinator.release()
    assert CrumbCoordinator._reference_count == 0
    assert CrumbCoordinator._instance is first
    assert first.crumb == TEST_CRUMB

    with patch.object(
        first, "initial_navigation", AsyncMock()
    ) as mock_initial_navigation:
        assert await first.try_get_crumb_cookies() == TEST_CRUMB
    mock_initial_navigation.assert_not_awaited()


async def test_crumb_error_is_converted_to_config_entry_not_ready(
    hass: HomeAssistant,
) -> None:
    """Crumb retrieval errors raise ConfigEntryNotReady and release resources."""
    entry = build_entry(
        {CONF_SYMBOLS: ["aapl"], CONF_SCAN_INTERVAL: 3600}
    )
    session = build_mock_websession()

    with (
        patch(YSUC) as mock_class,
        patch(
            f"{YCC}.try_get_crumb_cookies",
            AsyncMock(side_effect=TimeoutError("timeout")),
        ),
        patch(YACS, MagicMock(return_value=session)),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
    ):
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    assert mock_class.call_count == 0
    assert entry.runtime_data is None
    assert CrumbCoordinator._reference_count == 0
    session.close.assert_not_called()


async def test_setup_entry_failure_shuts_down_created_coordinators(
    hass: HomeAssistant,
) -> None:
    """A setup failure shuts down coordinators already created."""
    entry = build_entry(
        {
            CONF_SYMBOLS: [
                "aapl",
                {"symbol": "msft", CONF_SCAN_INTERVAL: 300},
            ],
            CONF_SCAN_INTERVAL: 600,
        }
    )
    first = build_mock_coordinator()
    first.async_refresh = AsyncMock(side_effect=RuntimeError("boom"))

    with (
        patch(YSUC, side_effect=[first, build_mock_coordinator()]),
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=build_mock_websession())),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
    ):
        with pytest.raises(RuntimeError, match="boom"):
            await async_setup_entry(hass, entry)

    assert first.async_shutdown.await_count == 1
    assert entry.runtime_data is None
    assert CrumbCoordinator._reference_count == 0


async def test_shared_websession_reused_and_not_closed_on_unload(
    hass: HomeAssistant,
) -> None:
    """Entries share one HTTP session and unloading one does not close it."""
    entry1 = build_entry({CONF_SYMBOLS: ["aapl"]}, entry_id="entry-1")
    entry2 = build_entry({CONF_SYMBOLS: ["msft"]}, entry_id="entry-2")
    session = build_mock_websession()
    coordinators = []

    def build_coordinator(*args, **kwargs):
        coordinator = build_mock_coordinator()
        coordinator.websession = args[4]
        coordinators.append(coordinator)
        return coordinator

    with (
        patch(YSUC, side_effect=build_coordinator),
        patch(f"{YCC}.try_get_crumb_cookies", AsyncMock(return_value=TEST_CRUMB)),
        patch(YACS, MagicMock(return_value=session)) as mock_session,
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
    ):
        assert await async_setup_entry(hass, entry1) is True
        assert await async_setup_entry(hass, entry2) is True

    assert mock_session.call_count == 1
    assert all(coordinator.websession is session for coordinator in coordinators)
    assert CrumbCoordinator._reference_count == 2

    with patch.object(
        hass.config_entries, "async_unload_platforms", AsyncMock(return_value=True)
    ):
        assert await async_unload_entry(hass, entry1) is True

    assert CrumbCoordinator._reference_count == 1
    session.close.assert_not_called()
    assert entry2.runtime_data is not None


def test_shared_websession_recreated_when_closed(hass: HomeAssistant) -> None:
    """A closed shared session is replaced and stored in hass.data."""
    old_session = build_mock_websession()
    old_session.closed = True
    hass.data.setdefault(DOMAIN, {})[HASS_DATA_WEBSESSION] = old_session
    new_session = build_mock_websession()

    with patch(YACS, MagicMock(return_value=new_session)) as mock_session:
        assert _get_shared_websession(hass) is new_session

    mock_session.assert_called_once_with(
        hass,
        auto_cleanup=False,
        max_field_size=MAX_LINE_SIZE,
        max_line_size=MAX_LINE_SIZE,
    )
    assert hass.data[DOMAIN][HASS_DATA_WEBSESSION] is new_session


async def test_shared_websession_closed_on_home_assistant_stop() -> None:
    """The shared session is closed only when Home Assistant stops."""
    session = build_mock_websession()
    listener = None

    def capture_listener(event, callback):
        nonlocal listener
        assert event == EVENT_HOMEASSISTANT_STOP
        listener = callback

    fake_hass = SimpleNamespace(
        data={}, bus=SimpleNamespace(async_listen_once=MagicMock())
    )
    fake_hass.bus.async_listen_once.side_effect = capture_listener

    with patch(YACS, MagicMock(return_value=session)):
        assert _get_shared_websession(fake_hass) is session

    assert fake_hass.data[DOMAIN][HASS_DATA_WEBSESSION] is session
    assert listener is not None
    await listener(None)
    session.close.assert_awaited_once()


async def test_refresh_symbols_service_refreshes_all_entries(
    hass: HomeAssistant,
) -> None:
    """refresh_symbols refreshes every coordinator of every loaded entry."""
    coord1 = build_mock_coordinator()
    coord2 = build_mock_coordinator()
    coord3 = build_mock_coordinator()
    entry1 = SimpleNamespace(
        entry_id="entry-1",
        runtime_data=YahooFinanceEntryRuntimeData(
            config={}, coordinators={3600: coord1}
        ),
    )
    entry2 = SimpleNamespace(
        entry_id="entry-2",
        runtime_data=YahooFinanceEntryRuntimeData(
            config={}, coordinators={300: coord2, None: coord3}
        ),
    )
    unloaded_entry = SimpleNamespace(entry_id="entry-3", runtime_data=None)

    assert await async_setup(hass, {}) is True
    with patch.object(
        hass.config_entries,
        "async_entries",
        return_value=[entry1, entry2, unloaded_entry],
    ):
        await hass.services.async_call(DOMAIN, SERVICE_REFRESH, {}, blocking=True)
        await hass.async_block_till_done()

    assert coord1.async_refresh.await_count == 1
    assert coord2.async_refresh.await_count == 1
    assert coord3.async_refresh.await_count == 1


async def test_reload_service_reloads_all_entries(hass: HomeAssistant) -> None:
    """reload reloads every Yahoo Finance config entry."""
    entry1 = SimpleNamespace(entry_id="entry-1")
    entry2 = SimpleNamespace(entry_id="entry-2")

    assert await async_setup(hass, {}) is True
    with (
        patch.object(
            hass.config_entries, "async_entries", return_value=[entry1, entry2]
        ),
        patch.object(
            hass.config_entries,
            "async_reload",
            AsyncMock(return_value=True),
        ) as mock_reload,
    ):
        await hass.services.async_call(DOMAIN, SERVICE_RELOAD, {}, blocking=True)
        await hass.async_block_till_done()

    mock_reload.assert_has_awaits([call("entry-1"), call("entry-2")])


async def test_async_reload_entry(hass: HomeAssistant) -> None:
    """async_reload_entry delegates to the config entries manager."""
    entry = SimpleNamespace(entry_id="entry-1")
    with patch.object(
        hass.config_entries,
        "async_reload",
        AsyncMock(return_value=True),
    ) as mock_reload:
        await async_reload_entry(hass, entry)

    mock_reload.assert_awaited_once_with("entry-1")


@pytest.mark.parametrize(
    ("sym1", "sym2", "expected"),
    [
        (SymbolDefinition("ABC"), SymbolDefinition("ABC"), True),  # Same symbol
        (SymbolDefinition("ABC"), SymbolDefinition("DEF"), False),  # Different symbol
        # Same target_currency
        (
            SymbolDefinition("ABC", target_currency="USD"),
            SymbolDefinition("ABC", target_currency="USD"),
            True,
        ),
        # Different target_currency
        (
            SymbolDefinition("ABC", target_currency="USD"),
            SymbolDefinition("ABC", target_currency="EUR"),
            False,
        ),
        # Same scan_interval
        (
            SymbolDefinition("ABC", scan_interval=timedelta(seconds=20)),
            SymbolDefinition("ABC", scan_interval=timedelta(seconds=20)),
            True,
        ),
        # Different scan_interval
        (
            SymbolDefinition("ABC", scan_interval=timedelta(seconds=20)),
            SymbolDefinition("ABC", scan_interval=timedelta(seconds=10)),
            False,
        ),
    ],
)
def test_symbol_definition_comparison(
    sym1: SymbolDefinition, sym2: SymbolDefinition, expected: bool
) -> None:
    """Test SymbolDefinition instance comparison."""

    if expected:
        assert sym1 == sym2
        assert hash(sym1) == hash(sym2)
        assert str(sym1) == str(sym2)
    else:
        assert sym1 != sym2
        assert hash(sym1) != hash(sym2)
        assert str(sym1) != str(sym2)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (1642118400, 1642118400),
        ("1646870400", 1646870400),
        ("164687040 0", None),
    ],
)
def test_convert_to_float(value, expected) -> None:
    """Tests float conversion."""
    assert convert_to_float(value) == expected
