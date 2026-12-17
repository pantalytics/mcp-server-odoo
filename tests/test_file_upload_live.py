"""file_upload against a real Odoo: what goes in is what Odoo then holds.

Run by `scripts/live_suite.sh <series>`. Drives the two calls the way a
client does (ask, PUT, retry) and reads the result back from Odoo itself.
"""

from __future__ import annotations

import base64
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.downloads import FILES_EXTENSION, sha256_digest
from mcp_server_odoo.tools import OdooToolHandler
from mcp_server_odoo.tools.files import _decode
from mcp_server_odoo.uploads import UploadStore, upload_route

from .conftest import live_connection

pytestmark = [pytest.mark.integration, pytest.mark.odoo_required]

PDF = b"%PDF-1.4\n%live file_upload\n" + uuid.uuid4().hex.encode() + b"\n%%EOF\n"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(scope="module")
def live():
    config = OdooConfig.from_env()
    conn = live_connection(config)
    conn.connect()
    conn.authenticate()
    handler = OdooToolHandler(MagicMock(), conn, MagicMock(), config)
    handler.uploads = UploadStore("https://mcp.example.com")
    partner = conn.create("res.partner", {"name": f"file_upload {uuid.uuid4().hex[:8]}"})
    yield handler, conn, partner
    conn.unlink("res.partner", [partner])
    conn.disconnect()


def _ctx(state=None):
    return SimpleNamespace(
        client_capabilities=SimpleNamespace(extensions={FILES_EXTENSION: {"upload": {}}}),
        request_state=state,
    )


async def _upload(handler, model, record_id, data, mime, name, field_name=None):
    file = {
        "id": "f1",
        "name": name,
        "mimeType": mime,
        "size": len(data),
        "digest": {"algorithm": "sha-256", "value": sha256_digest(data)},
    }
    asked = await handler._handle_file_upload_tool(model, record_id, file, field_name, ctx=_ctx())
    url = asked.meta[FILES_EXTENSION]["uploads"][0]["url"]
    put = TestClient(Starlette(routes=[upload_route(handler.uploads)])).put(
        url.removeprefix("https://mcp.example.com"), content=data
    )
    assert put.status_code == 204
    return await handler._handle_file_upload_tool(
        model, record_id, file, field_name, ctx=_ctx(asked.request_state)
    )


@pytest.mark.asyncio
async def test_a_pdf_becomes_an_attachment_on_the_record(live):
    handler, conn, partner = live

    done = await _upload(handler, "res.partner", partner, PDF, "application/pdf", "bon.pdf")

    assert not done.is_error, done.content
    attachment = done.structured_content["attachment_id"]
    try:
        content = "datas" if "datas" in conn.fields_get("ir.attachment") else "raw"
        row = conn.read(
            "ir.attachment", [attachment], ["name", "res_model", "res_id", "mimetype", content]
        )[0]
        assert (row["name"], row["res_model"], row["res_id"]) == ("bon.pdf", "res.partner", partner)
        assert row["mimetype"] == "application/pdf"
        assert _decode(row[content]) == PDF
    finally:
        conn.unlink("ir.attachment", [attachment])


@pytest.mark.asyncio
async def test_an_image_goes_into_the_field(live):
    handler, conn, partner = live

    done = await _upload(
        handler, "res.partner", partner, PNG, "image/png", "logo.png", field_name="image_1920"
    )

    assert not done.is_error, done.content
    stored = conn.read("res.partner", [partner], ["image_1920"])[0]["image_1920"]
    assert _decode(stored).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_the_link_route_for_a_client_without_the_extension(live):
    """Claude Code, Codex, Cursor: a link and an upload_id instead of requestState."""
    handler, conn, partner = live
    file = {"id": "f1", "name": "link.pdf", "mimeType": "application/pdf", "size": len(PDF)}

    asked = await handler._handle_file_upload_tool("res.partner", partner, file, None, ctx=None)
    link = asked.structured_content
    put = TestClient(Starlette(routes=[upload_route(handler.uploads)])).put(
        link["upload_url"].removeprefix("https://mcp.example.com"), content=PDF
    )
    assert put.status_code == 204
    done = await handler._handle_file_upload_tool(
        "res.partner", partner, file, None, ctx=None, upload_id=link["upload_id"]
    )

    assert not done.is_error, done.content
    attachment = done.structured_content["attachment_id"]
    try:
        content = "datas" if "datas" in conn.fields_get("ir.attachment") else "raw"
        row = conn.read("ir.attachment", [attachment], [content])[0]
        assert _decode(row[content]) == PDF
    finally:
        conn.unlink("ir.attachment", [attachment])
