"""A large record_export page is cut in records and says where to go on.

The search budget (370d4e1) did not reach export, whose default page is the
server's maximum: 500 rows with a text column is more than a client keeps.
"""

# ruff: noqa: F811 -- fixture parameters intentionally shadow imported fixtures

import pytest

from mcp_server_odoo.tools.query import SEARCH_ANSWER_BUDGET
from tests.helpers.tool_fixtures import (  # noqa: F401
    handler,
    mock_access_controller,
    mock_app,
    mock_connection,
    valid_config,
)


def _export(ids, fields_to_export, **kwargs):
    return {"datas": [[i, "x" * 2000] for i in ids]}


@pytest.mark.asyncio
async def test_wide_export_is_cut_with_the_offset_to_go_on(handler, mock_connection, mock_app):
    mock_connection.search.return_value = list(range(1, 101))
    mock_connection.call_method.side_effect = lambda model, method, ids, **kw: _export(ids, **kw)

    result = await mock_app._tools["record_export"](
        model="res.partner", fields=["id", "comment"], limit=100
    )

    kept = result.records
    assert 0 < kept < 100
    assert len(result.csv) <= SEARCH_ANSWER_BUDGET
    assert result.csv.count("\n") == kept + 1
    assert result.has_more is True
    assert f"offset={kept}" in result.message


@pytest.mark.asyncio
async def test_small_export_is_whole(handler, mock_connection, mock_app):
    mock_connection.search.return_value = [1, 2]
    mock_connection.call_method.return_value = {"datas": [[1, "a"], [2, "b"]]}

    result = await mock_app._tools["record_export"](model="res.partner", fields=["id", "name"])

    assert result.records == 2 and result.message is None
    assert mock_connection.call_method.call_count == 1
