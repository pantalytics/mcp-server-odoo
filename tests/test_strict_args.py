"""A misnamed tool argument is refused, never silently dropped.

Before: `id` instead of `ids` on method_execute answered "completed" and wrote
nothing; `group_by`, `filters` or `where` returned every record as the answer.
"""

import asyncio
from unittest.mock import MagicMock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.server import create_fastmcp_app
from mcp_server_odoo.tools import OdooToolHandler


@pytest.fixture(scope="module")
def app():
    app = create_fastmcp_app()
    connection = MagicMock()
    config = OdooConfig(url="http://localhost:8069", api_key="k", database="d")
    OdooToolHandler(app, connection, MagicMock(), config)
    app.connection = connection
    return app


@pytest.mark.parametrize(
    "tool,args,wrong,meant",
    [
        ("method_execute", {"model": "res.partner", "method": "write", "id": [47]}, "id", "ids"),
        ("record_aggregate", {"model": "res.partner", "group_by": ["x"]}, "group_by", "groupby"),
        ("record_search", {"model": "res.partner", "filters": "[]"}, "filters", "domain"),
        ("record_export", {"model": "res.partner", "where": "[]"}, "where", "domain"),
    ],
)
def test_misnamed_argument_is_refused(app, tool, args, wrong, meant):
    app.connection.reset_mock()
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(app.call_tool(tool, args))
    text = str(exc_info.value)
    assert f"Unknown argument '{wrong}'" in text
    assert f"Did you mean '{meant}'?" in text
    assert app.connection.method_calls == []


def test_no_guess_lists_what_the_tool_takes(app):
    with pytest.raises(ToolError, match="It takes: .*model"):
        asyncio.run(app.call_tool("record_get", {"model": "res.partner", "record_id": 1, "x": 1}))


def test_every_registered_tool_with_arguments_is_strict(app):
    """No tool can be added that drops unknown arguments again."""
    for tool in app._tool_manager.list_tools():
        model = tool.fn_metadata.arg_model
        if not model.model_fields:
            continue
        with pytest.raises(Exception, match="Unknown argument 'not_an_argument'"):
            model.model_validate({"not_an_argument": 1})


def test_advertised_schema_is_unchanged(app):
    """Clients that map every input to one type (Copilot Studio) see no change."""
    tools = {t.name: t for t in asyncio.run(app.list_tools())}
    assert "additionalProperties" not in tools["record_search"].input_schema
