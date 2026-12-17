"""An Odoo that stops mid-session is said in one sentence, not curl's text.

Measured on Odoo 19 over HTTP: stopping Odoo between two calls made the next
one answer "Connection error: Connection failed: Failed to perform, curl:
(7) Failed to connect to 127.0.0.1 port 8269 after 0 ms: Couldn't connect to
server. See https://curl.se/libcurl/c/libcurl-errors.html first for more
details." Odoo 17 (XML-RPC) said "Operation failed: [Errno 111] Connection
refused".
"""

from unittest.mock import Mock

import pytest
from curl_cffi.requests.errors import RequestsError

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.exceptions import OdooConnectionError, odoo_unreachable
from mcp_server_odoo.odoo_connection import OdooConnection
from mcp_server_odoo.odoo_json2_connection import OdooJSON2Connection
from mcp_server_odoo.tools._common import odoo_error_as_validation

CURL_7 = (
    "Failed to perform, curl: (7) Failed to connect to 127.0.0.1 port 8269 after 0 ms: "
    "Couldn't connect to server. See https://curl.se/libcurl/c/libcurl-errors.html "
    "first for more details."
)
REFUSED = (
    "Connection error: Odoo at http://127.0.0.1:8269 did not answer "
    "(the connection was refused); it may be stopped or restarting."
)


def _json2():
    conn = OdooJSON2Connection(OdooConfig(url="http://127.0.0.1:8269", api_key="k", database="db"))
    conn._client = Mock()
    conn._client.post.side_effect = RequestsError(CURL_7)
    return conn


def _xmlrpc():
    conn = OdooConnection(
        OdooConfig(url="http://127.0.0.1:8269", username="u", password="p", database="db")
    )
    conn._connected = True
    conn._authenticated = True
    conn._object_proxy = Mock()
    conn._object_proxy.execute_kw.side_effect = ConnectionRefusedError(111, "Connection refused")
    return conn


def _caught(call):
    with pytest.raises(OdooConnectionError) as exc:
        call()
    return exc.value


def test_json2_read_says_odoo_did_not_answer():
    error = _caught(lambda: _json2()._call("res.partner", "search_read", domain=[]))
    assert str(odoo_error_as_validation(error)) == REFUSED
    assert "curl" not in str(error)


def test_xmlrpc_read_says_odoo_did_not_answer():
    conn = _xmlrpc()
    error = _caught(lambda: conn.execute_kw("res.partner", "search_read", [[]], {}))
    assert str(odoo_error_as_validation(error)) == REFUSED


def test_a_refused_write_says_nothing_was_written():
    error = _caught(lambda: _json2()._call("res.partner", "write", ids=[1], vals={}))
    assert str(odoo_error_as_validation(error, writes=True)) == REFUSED + " Nothing was written."


def test_a_dropped_write_keeps_outcome_unknown():
    error = odoo_unreachable("http://o", "curl: (56) Recv failure: Connection reset by peer")
    message = str(odoo_error_as_validation(error, writes=True))
    assert message.startswith("Outcome unknown: Odoo at http://o did not answer (the connection")
    assert "dropped); it may be stopped or restarting. Odoo may have applied" in message


def test_admin_still_sees_a_transport_failure():
    """Admin's TRANSPORT_MARKERS key on the 'connection failed:' prefix."""
    error = _caught(lambda: _json2()._call("res.partner", "search_read", domain=[]))
    assert str(error).lower().startswith("connection failed:")


def test_an_unknown_transport_error_keeps_its_own_text():
    assert odoo_unreachable("http://o", "SSL: CERTIFICATE_VERIFY_FAILED") is None
