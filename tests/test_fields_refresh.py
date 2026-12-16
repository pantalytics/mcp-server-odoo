"""A field added by an app install after fields_get was cached is not refused.

fields_get is cached per model on the connection, and the hosted product keeps
a connection while it is used. When something the cache does not know is about
to be refused, the answer is asked again once first.
"""

# ruff: noqa: F811 -- fixture parameters intentionally shadow imported fixtures

from unittest.mock import MagicMock

import pytest

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.odoo_connection import OdooConnection
from mcp_server_odoo.tools.field_hints import ignored_values_error
from tests.helpers.json2_fixtures import (  # noqa: F401
    _ok_response,
    connected_json2,
    json2_config,
)

BEFORE = {"name": {"type": "char", "readonly": False, "store": True}}
AFTER = {**BEFORE, "x_new": {"type": "char", "readonly": False, "store": True}}


def test_json2_refetches_once_before_refusing(connected_json2):
    conn, mock_client = connected_json2
    mock_client.post.return_value = _ok_response(BEFORE)
    assert "x_new" not in conn.fields_get("res.partner")

    # An app install adds x_new; the cached answer does not know it yet.
    mock_client.post.return_value = _ok_response(AFTER)
    assert ignored_values_error(conn, "res.partner", ["x_new"]) is None
    assert "x_new" in conn.fields_get("res.partner")


def test_json2_still_refuses_a_field_odoo_does_not_have(connected_json2):
    conn, mock_client = connected_json2
    mock_client.post.return_value = _ok_response(BEFORE)
    error = ignored_values_error(conn, "res.partner", ["x_typo"])
    assert "Unknown field 'x_typo'" in str(error)


def test_known_fields_do_not_ask_again(connected_json2):
    conn, mock_client = connected_json2
    mock_client.post.return_value = _ok_response(BEFORE)
    conn.fields_get("res.partner")
    calls = mock_client.post.call_count
    assert ignored_values_error(conn, "res.partner", ["name"]) is None
    assert mock_client.post.call_count == calls


def test_xmlrpc_forget_fields_drops_the_cache():
    config = OdooConfig(
        url="http://localhost:8069", api_key="k", database="db", api_version="xmlrpc"
    )
    conn = OdooConnection(config)
    conn.execute_kw = MagicMock(side_effect=[BEFORE, AFTER])
    assert "x_new" not in conn.fields_get("res.partner")
    assert ignored_values_error(conn, "res.partner", ["x_new"]) is None
    assert conn.execute_kw.call_count == 2


@pytest.mark.parametrize("answer", [BEFORE])
def test_mock_without_forget_is_untouched(answer):
    conn = MagicMock(spec=["fields_get"])
    conn.fields_get.return_value = answer
    assert "Unknown field 'x_new'" in str(ignored_values_error(conn, "res.partner", ["x_new"]))
