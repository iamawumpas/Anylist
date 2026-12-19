"""Authorization checks for the dashboard websocket handler."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch


class Connection:
    def __init__(self, admin):
        self.admin = admin
        self.result = None

    def require_admin(self):
        if not self.admin:
            raise PermissionError("admin required")

    def send_result(self, request_id, result):
        self.result = result

    def send_error(self, request_id, code, message):
        self.result = (code, message)


vol = types.ModuleType("voluptuous")
vol.Required = vol.Optional = lambda name: name
vol.In = lambda values: values
ws = types.ModuleType("homeassistant.components.websocket_api")
ws.websocket_command = lambda schema: lambda fn: fn
ws.async_response = lambda fn: fn
components = types.ModuleType("homeassistant.components")
components.websocket_api = ws
package = types.ModuleType("test_anylist")
package.__path__ = []
const = types.ModuleType("test_anylist.const")
const.DOMAIN = "anylist"
spec = importlib.util.spec_from_file_location("test_anylist.websocket", Path(__file__).parents[1] / "custom_components/anylist/websocket.py")
module = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"voluptuous": vol, "homeassistant": types.ModuleType("homeassistant"), "homeassistant.components": components, "homeassistant.components.websocket_api": ws, "test_anylist": package, "test_anylist.const": const}):
    spec.loader.exec_module(module)


class WebsocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_admin_cannot_mutate(self):
        manager = types.SimpleNamespace(execute=AsyncMock())
        hass = types.SimpleNamespace(data={"anylist": {"entry": manager}})
        with self.assertRaises(PermissionError):
            await module.dashboard(hass, Connection(False), {"id": 1, "entry_id": "entry", "action": "item_delete"})
        manager.execute.assert_not_awaited()

    async def test_authenticated_user_can_read(self):
        manager = types.SimpleNamespace(execute=AsyncMock(return_value={"lists": []}))
        hass = types.SimpleNamespace(data={"anylist": {"entry": manager}})
        connection = Connection(False)
        await module.dashboard(hass, connection, {"id": 1, "entry_id": "entry", "action": "read"})
        self.assertEqual(connection.result, {"lists": []})

    async def test_admin_can_mutate(self):
        manager = types.SimpleNamespace(execute=AsyncMock(return_value={"lists": []}))
        hass = types.SimpleNamespace(data={"anylist": {"entry": manager}})
        await module.dashboard(hass, Connection(True), {"id": 1, "entry_id": "entry", "action": "item_delete"})
        manager.execute.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
