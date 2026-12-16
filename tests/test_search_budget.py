"""A large search answer is cut and says how to get the rest.

The record count alone was no cap: 500 wide records came to 736 KB, which a
client drops from context with no way to continue.
"""

from unittest.mock import Mock

import pytest

from mcp_server_odoo.schemas import SearchResult
from mcp_server_odoo.tools import OdooToolHandler
from mcp_server_odoo.tools.query import SEARCH_ANSWER_BUDGET, cut_to_budget


@pytest.fixture
def tool_handler():
    config = Mock(default_limit=100, max_limit=500, max_smart_fields=15)
    handler = OdooToolHandler(Mock(), Mock(), Mock(), config)
    handler.connection.is_authenticated = True
    handler.connection.fields_get.return_value = {}
    return handler


def wide(record_id):
    return {"id": record_id, "notes": "x" * 2000}


@pytest.mark.asyncio
async def test_wide_records_are_cut_with_a_way_on(tool_handler):
    conn = tool_handler.connection
    conn.search_count.return_value = 500
    conn.search.return_value = list(range(1, 501))
    conn.read.return_value = [wide(i) for i in range(1, 501)]

    result = await tool_handler._handle_search_tool(
        "ir.model.fields", None, ["__all__"], 500, 0, None
    )

    kept = len(result["records"])
    assert 0 < kept < 500
    assert sum(len(str(r)) for r in result["records"]) <= SEARCH_ANSWER_BUDGET + 2100
    assert result["has_more"] is True
    assert result["next_offset"] == kept
    assert f"offset={kept}" in result["message"]
    SearchResult(**result)


@pytest.mark.asyncio
async def test_small_answer_is_whole_and_says_where_the_next_page_is(tool_handler):
    conn = tool_handler.connection
    conn.search_count.return_value = 30
    conn.search.return_value = list(range(1, 11))
    conn.read.return_value = [{"id": i, "name": "A"} for i in range(1, 11)]

    result = await tool_handler._handle_search_tool("res.partner", None, ["name"], 10, 0, None)

    assert len(result["records"]) == 10
    assert result["has_more"] is True and result["next_offset"] == 10
    assert "message" not in result


@pytest.mark.asyncio
async def test_last_page_has_no_more(tool_handler):
    conn = tool_handler.connection
    conn.search_count.return_value = 2
    conn.search.return_value = [1, 2]
    conn.read.return_value = [{"id": 1}, {"id": 2}]

    result = await tool_handler._handle_search_tool("res.partner", None, ["id"], 10, 0, None)

    assert result["has_more"] is False and "next_offset" not in result


def test_one_record_over_budget_is_still_returned():
    records, cut = cut_to_budget([{"id": 1, "body": "x" * 100}], budget=10)
    assert len(records) == 1 and cut is False
