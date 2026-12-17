"""fields=['__all__'] reads every field but images and files.

Odoo reads a binary field as base64, and image.mixin holds five sizes of one
picture plus five avatar computes, so one res.partner went past the answer
budget the search cut is meant to keep. Those fields are left out and named.
"""

from unittest.mock import Mock

import pytest

from mcp_server_odoo.schemas import SearchResult
from mcp_server_odoo.tools import OdooToolHandler

FIELDS = {
    "id": {"type": "integer"},
    "name": {"type": "char"},
    "image_1920": {"type": "image"},
    "avatar_128": {"type": "image"},
    "datas": {"type": "binary"},
    "comment": {"type": "html"},
}


@pytest.fixture
def tool_handler():
    config = Mock(default_limit=100, max_limit=500, max_smart_fields=15)
    handler = OdooToolHandler(Mock(), Mock(), Mock(), config)
    handler.connection.is_authenticated = True
    handler.connection.fields_get.return_value = FIELDS
    handler.connection.read.return_value = [{"id": 1, "name": "A", "comment": "<p>x</p>"}]
    return handler


@pytest.mark.asyncio
async def test_search_all_leaves_images_out_and_names_them(tool_handler):
    conn = tool_handler.connection
    conn.search_count.return_value = 1
    conn.search.return_value = [1]

    result = await tool_handler._handle_search_tool("res.partner", None, ["__all__"], 10, 0, None)

    assert conn.read.call_args.args[2] == ["id", "name", "comment"]
    assert result["message"] == (
        "Images and files left out: avatar_128, datas, image_1920. Ask for one by name to get it."
    )
    SearchResult(**result)


@pytest.mark.asyncio
async def test_get_all_leaves_images_out_and_names_them(tool_handler):
    result = await tool_handler._handle_get_record_tool("res.partner", 1, ["__all__"])

    assert tool_handler.connection.read.call_args.args[2] == ["id", "name", "comment"]
    assert "image_1920" in result.metadata.note


@pytest.mark.asyncio
async def test_a_file_asked_for_by_name_is_read(tool_handler):
    await tool_handler._handle_get_record_tool("res.partner", 1, ["image_1920"])

    assert tool_handler.connection.read.call_args.args[2] == ["image_1920"]


@pytest.mark.asyncio
async def test_a_model_without_files_reads_everything(tool_handler):
    tool_handler.connection.fields_get.return_value = {"id": {"type": "integer"}}
    await tool_handler._handle_get_record_tool("res.country", 1, ["__all__"])

    assert tool_handler.connection.read.call_args.args[2] is None
