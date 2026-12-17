"""file_get over the wire: a real 2.x client, in-process, then a real GET.

The part a unit test cannot show is the handshake: on 2026-07-28 a client
declares the files extension per request, and only then may the answer carry
a download target. This drives the real MCPServer with the real client, takes
the URL from the target, and fetches it from the route like the client would.
"""

import base64
from unittest.mock import Mock

import pytest
from mcp.client import Client, advertise
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp_server_odoo.access_control import AccessController
from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.downloads import FILES_EXTENSION, DownloadStore, download_route
from mcp_server_odoo.server import create_fastmcp_app
from mcp_server_odoo.tools import register_tools

PDF = b"%PDF-1.7\n" + b"z" * 5000
ATTACHMENT = {
    "name": "INV-2026-0042.pdf",
    "mimetype": "application/pdf",
    "file_size": len(PDF),
    "type": "binary",
    "url": False,
}


def _connection():
    conn = Mock()
    conn.is_authenticated = True
    conn._base_url = "https://acme.odoo.com"

    def read(model, ids, fields=None):
        if fields == ["datas"]:
            return [{"id": 9, "datas": base64.b64encode(PDF).decode()}]
        return [dict(ATTACHMENT, id=9)]

    conn.read.side_effect = read
    conn.fields_get.return_value = {"datas": {"type": "binary"}}
    return conn


def _app(store):
    app = create_fastmcp_app()
    config = OdooConfig(url="https://acme.odoo.com", api_key="k", database="db")
    handler = register_tools(app, _connection(), Mock(spec=AccessController), config)
    handler.downloads = store
    return app


@pytest.mark.asyncio
async def test_a_client_that_declares_downloads_gets_a_file_it_can_fetch():
    store = DownloadStore("https://mcp.example.com")
    files_client = [advertise(FILES_EXTENSION, {"download": {}})]

    async with Client(_app(store), extensions=files_client) as client:
        result = await client.call_tool("file_get", {"attachment_id": 9})

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert target["name"] == "INV-2026-0042.pdf"
    assert target["size"] == len(PDF)
    assert base64.b64encode(PDF).decode()[:40] not in result.content[0].text

    path = target["url"].removeprefix("https://mcp.example.com")
    fetched = TestClient(Starlette(routes=[download_route(store)])).get(path)
    assert fetched.status_code == 200
    assert fetched.content == PDF


@pytest.mark.asyncio
async def test_a_client_that_declares_nothing_gets_a_link_and_no_target():
    store = DownloadStore("https://mcp.example.com")

    async with Client(_app(store)) as client:
        result = await client.call_tool("file_get", {"attachment_id": 9})

    assert not (result.meta or {}).get(FILES_EXTENSION)
    assert "https://mcp.example.com/downloads/" in result.content[0].text
    assert result.structured_content["delivered"] is False
