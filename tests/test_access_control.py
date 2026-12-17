"""Tests for access control via Odoo's check_access_rights.

Tests the AccessController class which uses Odoo's native check_access_rights
for both JSON/2 and XML-RPC connections.
"""

import os
import threading
from unittest.mock import MagicMock

import pytest

from mcp_server_odoo.access_control import (
    AccessControlError,
    AccessController,
)
from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.exceptions import OdooConnectionError, OdooExecutionError, OdooTimeoutError
from mcp_server_odoo.odoo_connection.orm import OdooConnectionOrmMixin
from mcp_server_odoo.odoo_json2_orm import Json2OrmMixin
from mcp_server_odoo.tools._common import validate_access

from .conftest import live_connection


class TestAccessControl:
    """Test core access control functionality."""

    @pytest.fixture
    def config(self):
        """Create test configuration."""
        return OdooConfig(
            url=os.getenv("ODOO_URL", "http://localhost:8069"),
            api_key="test_api_key",
            database=os.getenv("ODOO_DB"),
        )

    @pytest.fixture
    def controller(self, config):
        """Create AccessController instance."""
        return AccessController(config, cache_ttl=60)

    def test_init_without_connection_allows_all(self):
        """Test initialization without connection delegates to Odoo."""
        config = OdooConfig(
            url=os.getenv("ODOO_URL", "http://localhost:8069"),
            username=os.getenv("ODOO_USER", "admin"),
            password=os.getenv("ODOO_PASSWORD", "admin"),
            database=os.getenv("ODOO_DB"),
        )

        ctrl = AccessController(config)
        # Without connection, all operations are allowed (Odoo handles ACLs)
        perms = ctrl.get_model_permissions("res.partner")
        assert perms.can_read is True

    def test_cache_operations(self, controller):
        """Test cache get/set operations."""
        # Test cache miss
        assert controller._get_from_cache("test_key") is None

        # Test cache set and hit
        controller._set_cache("test_key", {"data": "value"})
        assert controller._get_from_cache("test_key") == {"data": "value"}

        # Test cache clear
        controller.clear_cache()
        assert controller._get_from_cache("test_key") is None

    def test_cache_expiration(self, controller):
        """Test cache expiration."""
        # Set cache with short TTL
        controller.cache_ttl = 0  # Immediate expiration
        controller._set_cache("test_key", "value")

        # Should be expired
        assert controller._get_from_cache("test_key") is None

    def test_get_enabled_models_returns_empty(self, controller):
        """All models are accessible — Odoo handles ACLs."""
        assert controller.get_enabled_models() == []


@pytest.mark.integration
class TestAccessControlLive:
    """Odoo's own ACLs, asked over the transport the server picks.

    Replaces tests of the removed MCP module's model allowlist (an
    "enabled models" list and "disabled" models), which no Odoo has any more:
    they skipped on every run.
    """

    @pytest.fixture
    def connection(self):
        conn = live_connection(OdooConfig.from_env())
        conn.connect()
        conn.authenticate()
        yield conn
        conn.disconnect()

    def test_admin_may_do_everything_on_contacts(self, connection):
        controller = AccessController(connection.config, connection=connection)
        perms = controller.get_model_permissions("res.partner")
        assert (perms.can_read, perms.can_write, perms.can_create, perms.can_unlink) == (
            True,
            True,
            True,
            True,
        )
        controller.validate_model_access("res.partner", "read")

    def test_permissions_are_asked_once_then_cached(self, connection):
        calls = []
        real = connection.check_access_rights

        def counting(model, operation):
            calls.append((model, operation))
            return real(model, operation)

        connection.check_access_rights = counting
        controller = AccessController(connection.config, connection=connection)
        first = controller.get_model_permissions("res.country")
        asked = len(calls)
        second = controller.get_model_permissions("res.country")
        assert asked == 4 and len(calls) == asked
        assert first.can_read and second.can_read


class TestAccessControlJSON2:
    """Tests for AccessController in JSON/2 mode using Odoo's check_access_rights."""

    @pytest.fixture
    def json2_config(self):
        return OdooConfig(
            url="http://localhost:8069",
            api_key="test_key",
            database="testdb",
            api_version="json2",
        )

    def _connection(self, access_rights):
        """Mock connection with check_access_rights based on a dict."""
        conn = MagicMock()
        conn.check_access_rights.side_effect = lambda model, op: access_rights.get(
            (model, op), False
        )
        return conn

    def test_refused_key_is_not_cached_as_no_access(self, json2_config):
        """A 401 from the probe surfaces as a key problem and is never cached."""
        from mcp_server_odoo.exceptions import OdooExecutionError

        conn = MagicMock()
        conn.check_access_rights.side_effect = OdooExecutionError(
            "Authentication failed: Invalid apikey", status_code=401
        )
        ctrl = AccessController(json2_config, connection=conn)

        with pytest.raises(OdooExecutionError, match="Authentication failed"):
            ctrl.validate_model_access("res.partner", "read")
        assert ctrl._cache == {}

    def test_server_error_is_not_cached_as_no_access(self, json2_config):
        """A 500 while Odoo upgrades a module is raised, never cached as 'not allowed'."""
        from mcp_server_odoo.exceptions import OdooExecutionError

        conn = MagicMock()
        conn.check_access_rights.side_effect = OdooExecutionError(
            "ProgrammingError: column x does not exist",
            error_type="ProgrammingError",
            status_code=500,
        )
        ctrl = AccessController(json2_config, connection=conn)

        with pytest.raises(OdooExecutionError, match="column x does not exist"):
            ctrl.validate_model_access("res.partner", "read")
        assert ctrl._cache == {}

    def test_init_with_connection(self, json2_config):
        conn = MagicMock()
        ctrl = AccessController(json2_config, connection=conn)
        assert ctrl.connection is conn

    def test_init_without_connection(self, json2_config):
        ctrl = AccessController(json2_config)
        assert ctrl.connection is None

    def test_get_model_permissions_uses_check_access_rights(self, json2_config):
        conn = self._connection(
            {
                ("res.partner", "read"): True,
                ("res.partner", "write"): True,
                ("res.partner", "create"): True,
                ("res.partner", "unlink"): False,
            }
        )
        ctrl = AccessController(json2_config, connection=conn)

        perms = ctrl.get_model_permissions("res.partner")

        assert perms.can_read is True
        assert perms.can_write is True
        assert perms.can_create is True
        assert perms.can_unlink is False
        assert conn.check_access_rights.call_count == 4

    def test_get_model_permissions_no_access(self, json2_config):
        conn = self._connection({})  # all False by default
        ctrl = AccessController(json2_config, connection=conn)

        perms = ctrl.get_model_permissions("sale.order")

        assert perms.can_read is False
        assert perms.enabled is False

    def test_get_model_permissions_no_connection_allows_all(self, json2_config):
        ctrl = AccessController(json2_config)  # no connection

        perms = ctrl.get_model_permissions("res.partner")

        assert perms.can_read is True
        assert perms.can_write is True
        assert perms.can_create is True
        assert perms.can_unlink is True

    def test_is_model_enabled_with_read(self, json2_config):
        conn = self._connection({("res.partner", "read"): True})
        ctrl = AccessController(json2_config, connection=conn)
        assert ctrl.is_model_enabled("res.partner") is True

    def test_is_model_enabled_without_read(self, json2_config):
        conn = self._connection({})
        ctrl = AccessController(json2_config, connection=conn)
        assert ctrl.is_model_enabled("res.partner") is False

    def test_check_operation_allowed(self, json2_config):
        conn = self._connection(
            {
                ("res.partner", "read"): True,
                ("res.partner", "write"): True,
                ("res.partner", "create"): False,
                ("res.partner", "unlink"): False,
            }
        )
        ctrl = AccessController(json2_config, connection=conn)

        allowed, msg = ctrl.check_operation_allowed("res.partner", "write")
        assert allowed is True
        assert msg is None

        allowed, msg = ctrl.check_operation_allowed("res.partner", "unlink")
        assert allowed is False
        assert "unlink" in msg

    def test_filter_enabled_models(self, json2_config):
        conn = self._connection(
            {
                ("res.partner", "read"): True,
                ("res.users", "read"): False,
            }
        )
        ctrl = AccessController(json2_config, connection=conn)

        result = ctrl.filter_enabled_models(["res.partner", "res.users", "sale.order"])

        assert "res.partner" in result
        assert "res.users" not in result
        assert "sale.order" not in result

    def test_permissions_cached_per_model(self, json2_config):
        conn = self._connection(
            {
                ("res.partner", "read"): True,
                ("res.partner", "write"): True,
                ("res.partner", "create"): True,
                ("res.partner", "unlink"): False,
            }
        )
        ctrl = AccessController(json2_config, connection=conn)

        ctrl.get_model_permissions("res.partner")
        ctrl.get_model_permissions("res.partner")  # cached

        # check_access_rights called exactly 4 times (not 8)
        assert conn.check_access_rights.call_count == 4

    def test_no_connection_filter_returns_all(self, json2_config):
        ctrl = AccessController(json2_config)

        result = ctrl.filter_enabled_models(["res.partner", "res.users", "sale.order"])

        assert result == ["res.partner", "res.users", "sale.order"]


if __name__ == "__main__":
    # Run integration tests when executed directly
    pytest.main([__file__, "-v", "-k", "Integration"])


class TestAccessCheckTimeouts:
    """Fail-fast when the customer's Odoo stops answering (2026-08-10 incident).

    A hanging Odoo used to cost 4x the RPC timeout per permissions fetch (one
    per CRUD probe) and the checks ran on the event loop, freezing the whole
    server. These tests pin the new behavior: stop after the first timeout,
    surface OdooTimeoutError, and run checks off the loop via validate_access.
    """

    @pytest.fixture
    def config(self):
        return OdooConfig(
            url="http://localhost:8069",
            api_key="test_key",
            database="testdb",
            api_version="json2",
        )

    def test_permissions_fetch_stops_after_first_timeout(self, config):
        conn = MagicMock()
        conn.check_access_rights.side_effect = OdooTimeoutError(
            "Operation timeout after 30 seconds"
        )
        ctrl = AccessController(config, connection=conn)

        with pytest.raises(OdooTimeoutError):
            ctrl.validate_model_access("res.partner", "read")

        # One probe, not one per CRUD operation
        assert conn.check_access_rights.call_count == 1

    def test_timeout_is_not_cached_as_denial(self, config):
        conn = MagicMock()
        conn.check_access_rights.side_effect = OdooTimeoutError("timeout")
        ctrl = AccessController(config, connection=conn)

        with pytest.raises(OdooTimeoutError):
            ctrl.validate_model_access("res.partner", "read")

        # Once the server answers again, permissions are fetched fresh
        conn.check_access_rights.side_effect = None
        conn.check_access_rights.return_value = True
        perms = ctrl.get_model_permissions("res.partner")
        assert perms.can_read is True

    def test_xmlrpc_check_access_rights_propagates_timeout(self):
        conn = MagicMock()
        conn.execute_kw.side_effect = OdooTimeoutError("Operation timeout after 30 seconds")

        with pytest.raises(OdooTimeoutError):
            OdooConnectionOrmMixin.check_access_rights(conn, "res.partner", "read")

    def test_xmlrpc_check_access_rights_other_errors_still_allow(self):
        # Non-timeout network errors keep the old behavior: assume allowed,
        # let the real operation fail with a clear error.
        conn = MagicMock()
        conn.execute_kw.side_effect = OdooConnectionError("Operation failed: boom")
        assert OdooConnectionOrmMixin.check_access_rights(conn, "res.partner", "read") is True

        # A missing model is named as such, not reported as "Access denied"
        conn.execute_kw.side_effect = OdooConnectionError("Model doesn't exist")
        with pytest.raises(OdooExecutionError, match="'sale.ordr' does not exist.*model_list"):
            OdooConnectionOrmMixin.check_access_rights(conn, "sale.ordr", "read")

    def test_json2_check_access_rights_transport_error_is_not_a_denial(self):
        # A 502 from a proxy says nothing about rights; it must not be cached
        # as "Access denied" for five minutes.
        conn = MagicMock()
        conn._call.side_effect = OdooConnectionError("Server error (502): Bad Gateway")
        with pytest.raises(OdooConnectionError):
            Json2OrmMixin.check_access_rights(conn, "res.partner", "read")

        conn._call.side_effect = OdooExecutionError("Invalid request: nope")
        with pytest.raises(OdooExecutionError):
            Json2OrmMixin.check_access_rights(conn, "res.partner", "read")

        conn._call.side_effect = OdooExecutionError(
            "AccessError: no", error_type="AccessError", status_code=403
        )
        assert Json2OrmMixin.check_access_rights(conn, "res.partner", "read") is False

    def test_json2_check_access_rights_propagates_timeout(self):
        conn = MagicMock()
        conn._call.side_effect = OdooTimeoutError("Request timeout after 30s")

        with pytest.raises(OdooTimeoutError):
            Json2OrmMixin.check_access_rights(conn, "res.partner", "read")

    async def test_validate_access_runs_off_the_event_loop(self, config):
        calls = []

        def record_thread(model, operation):
            calls.append(threading.current_thread())

        ctrl = MagicMock()
        ctrl.validate_model_access.side_effect = record_thread
        conn = MagicMock()

        await validate_access(conn, ctrl, "res.partner", "read")

        ctrl.validate_model_access.assert_called_once_with("res.partner", "read")
        assert calls[0] is not threading.main_thread()

    async def test_validate_access_propagates_denial(self, config):
        ctrl = MagicMock()
        ctrl.validate_model_access.side_effect = AccessControlError("denied")
        conn = MagicMock()

        with pytest.raises(AccessControlError):
            await validate_access(conn, ctrl, "res.partner", "write")
