"""The standalone server names the setting to change; the library does not.

The connection classes are used by the hosted product too, where there are
no environment variables, so their sentences name none. OdooMCPServer adds
the ODOO_* advice where it catches a start error.
"""

from unittest.mock import Mock, patch

import pytest

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.exceptions import OdooConnectionError
from mcp_server_odoo.server import OdooMCPServer

GENERIC_AUTH = (
    "Authentication failed. Please check: (1) your API key is valid and not expired, "
    "(2) your database name is correct (if self-hosted), "
    "(3) your Odoo login email matches your sign-up email (for Odoo 14-18)."
)


def _start(config: OdooConfig, api_version: str, error: Exception) -> str:
    connection = Mock()
    connection.authenticate.side_effect = error
    target = "OdooJSON2Connection" if api_version == "json2" else "OdooConnection"
    with (
        patch("mcp_server_odoo.server.detect_api_version", return_value=(api_version, "x")),
        patch(f"mcp_server_odoo.server.{target}", return_value=connection),
    ):
        server = OdooMCPServer(config)
        with pytest.raises(OdooConnectionError) as exc_info:
            server._ensure_connection()
    return str(exc_info.value)


def _config(**kwargs) -> OdooConfig:
    return OdooConfig(url="http://localhost:8069", database="db", **kwargs)


def test_odoo_17_with_only_an_api_key_asks_for_the_login():
    message = _start(_config(api_key="k"), "xmlrpc", OdooConnectionError(GENERIC_AUTH))
    assert message == (
        "Odoo 14 to 18 also needs ODOO_USER: the login of the user who made this API key."
    )


def test_odoo_17_with_a_login_keeps_the_general_sentence():
    config = _config(api_key="k", username="admin")
    assert _start(config, "xmlrpc", OdooConnectionError(GENERIC_AUTH)) == GENERIC_AUTH


def test_wrong_database_names_odoo_db_here():
    error = OdooConnectionError("Odoo has no database named 'nope' at this address.")
    assert _start(_config(api_key="k"), "json2", error) == (
        "Odoo has no database named 'nope' at this address. "
        "Check ODOO_DB (leave it empty on Odoo.sh)."
    )


def test_no_database_asks_for_odoo_db_here():
    error = OdooConnectionError("Odoo could not tell which database to use at this address.")
    assert _start(_config(api_key="k"), "json2", error).endswith(
        "Set ODOO_DB to your database name."
    )
