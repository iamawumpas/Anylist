"""Tests for queue-aware integration setup."""

import asyncio
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

from aioanylist import AuthenticationError, TransportError
import pytest


@pytest.fixture
def setup_module(monkeypatch):
    modules = {}
    for name in (
        "homeassistant",
        "homeassistant.components",
        "homeassistant.components.persistent_notification",
        "homeassistant.config_entries",
        "homeassistant.const",
        "homeassistant.core",
        "homeassistant.exceptions",
        "homeassistant.helpers",
        "homeassistant.helpers.aiohttp_client",
        "homeassistant.helpers.config_validation",
        "homeassistant.helpers.entity_registry",
        "homeassistant.helpers.update_coordinator",
        "setup_test.const",
        "setup_test.pending",
        "setup_test.sync",
    ):
        modules[name] = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, modules[name])

    class ConfigEntryNotReady(Exception):
        pass

    class ConfigEntryAuthFailed(Exception):
        pass

    class UpdateFailed(Exception):
        pass

    class Coordinator:
        def __init__(self, hass, logger, *, update_method, **kwargs):
            self.update_method = update_method
            self.last_update_success = True
            self.data = None
            self.async_request_refresh = AsyncMock()

        async def async_config_entry_first_refresh(self):
            try:
                self.data = await self.update_method()
            except UpdateFailed as err:
                self.last_update_success = False
                raise ConfigEntryNotReady from err

    exceptions = modules["homeassistant.exceptions"]
    exceptions.ConfigEntryNotReady = ConfigEntryNotReady
    exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed
    exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.const"].CONF_EMAIL = "email"
    modules["homeassistant.const"].Platform = SimpleNamespace(TODO="todo")
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.core"].ServiceCall = object
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda hass: None
    modules["homeassistant.helpers.config_validation"].entity_id = str
    modules["homeassistant.helpers.config_validation"].string = str
    coordinator = modules["homeassistant.helpers.update_coordinator"]
    coordinator.DataUpdateCoordinator = Coordinator
    coordinator.UpdateFailed = UpdateFailed
    const = modules["setup_test.const"]
    for name, value in {
        "CONF_ACCESS_TOKEN": "access_token",
        "CONF_CLIENT_ID": "client_id",
        "CONF_LIST_ID": "list_id",
        "CONF_REFRESH_TOKEN": "refresh_token",
        "CONF_USER_ID": "user_id",
        "CONF_USER_LOCALE": "user_locale",
        "DOMAIN": "anylist_shopping",
    }.items():
        setattr(const, name, value)
    modules["setup_test.pending"].PendingEdits = Mock()
    modules["setup_test.sync"].async_replay = AsyncMock(return_value=(0, 0))
    path = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "anylist_shopping"
        / "__init__.py"
    )
    spec = importlib.util.spec_from_file_location(
        "setup_test", path, submodule_search_locations=[str(path.parent)]
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "setup_test", module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def setup_context(setup_module, monkeypatch):
    snapshot = SimpleNamespace(shopping_lists={"list-1": object()})
    pending = SimpleNamespace(
        async_load=AsyncMock(),
        async_save_snapshot=AsyncMock(),
        async_discard=AsyncMock(),
        async_set_test_pause=AsyncMock(),
        async_remove=AsyncMock(),
        network_lock=asyncio.Lock(),
        test_paused=False,
        snapshot=Mock(return_value=snapshot),
        set_sync_request=Mock(),
        close=Mock(),
    )
    client = SimpleNamespace(
        state=SimpleNamespace(loaded_once=False),
        load=AsyncMock(side_effect=TransportError("offline")),
        refresh=AsyncMock(),
        close=AsyncMock(),
    )
    monkeypatch.setattr(setup_module, "PendingEdits", Mock(return_value=pending))
    monkeypatch.setattr(setup_module, "AnyListClient", Mock(return_value=client))
    entry = SimpleNamespace(
        entry_id="entry-1",
        data={
            "user_id": "user-1",
            "list_id": "list-1",
            "email": "test@example.test",
            "client_id": "client-1",
            "access_token": "access",
            "refresh_token": "refresh",
        },
    )
    hass = SimpleNamespace(
        data={},
        async_create_task=asyncio.create_task,
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
        ),
    )
    return SimpleNamespace(
        pending=pending, snapshot=snapshot, client=client, entry=entry, hass=hass
    )


@pytest.mark.asyncio
async def test_offline_start_uses_snapshot_and_retries_full_load(setup_module, setup_context):
    test = setup_context
    assert await setup_module.async_setup_entry(test.hass, test.entry)
    coordinator, client, pending = test.hass.data["anylist_shopping"]["entry-1"]
    assert coordinator.data is test.snapshot
    assert not coordinator.last_update_success
    assert client is test.client and pending is test.pending
    test.pending.async_save_snapshot.assert_not_awaited()

    online_state = SimpleNamespace(shopping_lists={"list-1": object()})
    test.client.load.side_effect = None
    test.client.load.return_value = online_state
    assert await coordinator.update_method() is online_state
    setup_module.async_replay.assert_awaited_once()
    test.pending.async_save_snapshot.assert_awaited_once_with(online_state)
    test.client.refresh.assert_not_awaited()
    request_sync = test.pending.set_sync_request.call_args.args[0]
    await request_sync()
    coordinator.async_request_refresh.assert_awaited_once()

    assert await setup_module.async_unload_entry(test.hass, test.entry)
    test.pending.close.assert_called_once()
    test.client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_offline_start_without_snapshot_is_not_ready(setup_module, setup_context):
    test = setup_context
    test.pending.snapshot.return_value = None
    with pytest.raises(setup_module.ConfigEntryNotReady):
        await setup_module.async_setup_entry(test.hass, test.entry)
    test.client.close.assert_awaited_once()
    assert not test.hass.data.get("anylist_shopping")


@pytest.mark.asyncio
async def test_auth_failure_does_not_use_cached_snapshot(setup_module, setup_context):
    test = setup_context
    test.client.load.side_effect = AuthenticationError("failed")
    with pytest.raises(setup_module.ConfigEntryAuthFailed):
        await setup_module.async_setup_entry(test.hass, test.entry)
    test.pending.snapshot.assert_not_called()
    test.client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_discard_action_requires_admin_and_selected_entry(setup_module, setup_context):
    test = setup_context
    test.hass.data = {
        "anylist_shopping": {"entry-1": (object(), test.client, test.pending)}
    }
    test.hass.services = SimpleNamespace(async_register=Mock())
    test.hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True))
    )
    registry = SimpleNamespace(
        async_get=Mock(
            return_value=SimpleNamespace(platform="anylist_shopping", config_entry_id="entry-1")
        )
    )
    setup_module.er.async_get = lambda hass: registry
    await setup_module.async_setup(test.hass, {})
    handlers = {
        call.args[1]: call.args[2]
        for call in test.hass.services.async_register.call_args_list
    }
    handler = handlers["discard_pending_edit"]
    service_call = SimpleNamespace(
        context=SimpleNamespace(user_id="user-1"),
        data={"entity_id": "todo.test", "operation_id": "operation-1"},
    )
    await handler(service_call)
    test.pending.async_discard.assert_awaited_once_with("operation-1")

    test.hass.auth.async_get_user.return_value.is_admin = False
    with pytest.raises(setup_module.HomeAssistantError, match="administrator"):
        await handler(service_call)
    with pytest.raises(setup_module.HomeAssistantError, match="administrator"):
        await handlers["pause_test_sync"](service_call)
    with pytest.raises(setup_module.HomeAssistantError, match="administrator"):
        await handlers["resume_test_sync"](service_call)
    assert test.pending.async_discard.await_count == 1
    test.pending.async_set_test_pause.assert_not_awaited()

    test.hass.auth.async_get_user.return_value.is_admin = True
    await handlers["pause_test_sync"](service_call)
    await handlers["resume_test_sync"](service_call)
    assert test.pending.async_set_test_pause.await_args_list == [
        call(True), call(False)
    ]


@pytest.mark.asyncio
async def test_paused_restart_uses_cache_without_contacting_anylist(setup_module, setup_context):
    test = setup_context
    test.pending.test_paused = True
    assert await setup_module.async_setup_entry(test.hass, test.entry)
    coordinator, _, _ = test.hass.data["anylist_shopping"]["entry-1"]
    assert coordinator.data is test.snapshot
    assert not coordinator.last_update_success
    test.client.load.assert_not_awaited()
    setup_module.async_replay.assert_not_awaited()

    test.pending.test_paused = False
    test.client.load.side_effect = None
    test.client.load.return_value = test.snapshot
    assert await coordinator.update_method() is test.snapshot
    test.client.load.assert_awaited_once()
    setup_module.async_replay.assert_awaited_once()


@pytest.mark.asyncio
async def test_pause_waits_for_inflight_sync(setup_module, setup_context):
    test = setup_context
    assert await setup_module.async_setup_entry(test.hass, test.entry)
    coordinator, _, _ = test.hass.data["anylist_shopping"]["entry-1"]
    test.client.state.loaded_once = True
    started = asyncio.Event()
    finish = asyncio.Event()

    async def delayed_refresh():
        started.set()
        await finish.wait()
        return test.snapshot

    test.client.refresh.side_effect = delayed_refresh
    test.hass.services = SimpleNamespace(async_register=Mock())
    test.hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True))
    )
    setup_module.er.async_get = lambda hass: SimpleNamespace(
        async_get=Mock(
            return_value=SimpleNamespace(platform="anylist_shopping", config_entry_id="entry-1")
        )
    )
    await setup_module.async_setup(test.hass, {})
    handlers = {
        call.args[1]: call.args[2]
        for call in test.hass.services.async_register.call_args_list
    }
    call = SimpleNamespace(context=SimpleNamespace(user_id="user-1"), data={"entity_id": "todo.test"})
    sync_task = asyncio.create_task(coordinator.update_method())
    await started.wait()
    pause_task = asyncio.create_task(handlers["pause_test_sync"](call))
    await asyncio.sleep(0)
    test.pending.async_set_test_pause.assert_not_awaited()
    finish.set()
    await sync_task
    await pause_task
    test.pending.async_set_test_pause.assert_awaited_once_with(True)


@pytest.mark.asyncio
async def test_removing_entry_removes_its_stored_data(setup_module, setup_context):
    test = setup_context
    await setup_module.async_remove_entry(test.hass, test.entry)
    test.pending.async_remove.assert_awaited_once()
