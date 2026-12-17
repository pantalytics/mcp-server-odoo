"""file_get against a real Odoo: the bytes that come out are the bytes in it.

Run by `scripts/live_suite.sh <series>` (Odoo in Docker, JSON/2 on 19+,
XML-RPC below). Mocks cannot show what Odoo answers for `datas`, `mimetype`
and an image field over each transport; this does.
"""

from __future__ import annotations

import base64
import uuid
from unittest.mock import MagicMock

import pytest

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.downloads import DownloadStore
from mcp_server_odoo.tools import OdooToolHandler

from .conftest import live_connection

pytestmark = [pytest.mark.integration, pytest.mark.odoo_required]

PDF = b"%PDF-1.4\n%live file_get\n" + uuid.uuid4().hex.encode() + b"\n%%EOF\n"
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
    handler.downloads = DownloadStore("https://mcp.example.com")
    partner = conn.create("res.partner", {"name": f"file_get {uuid.uuid4().hex[:8]}"})
    yield handler, conn, partner
    conn.unlink("res.partner", [partner])
    conn.disconnect()


def _fetched(handler, result):
    token = result.structured_content["download_url"].rsplit("/", 1)[1]
    return handler.downloads.get(token)


@pytest.mark.asyncio
async def test_an_attached_pdf_comes_out_byte_for_byte(live):
    handler, conn, partner = live
    content = "datas" if "datas" in conn.fields_get("ir.attachment") else "raw"
    attachment = conn.create(
        "ir.attachment",
        {
            "name": "INV-LIVE-0001.pdf",
            content: base64.b64encode(PDF).decode(),
            "res_model": "res.partner",
            "res_id": partner,
        },
    )
    try:
        result = await handler._handle_file_get_tool(attachment, None, None, None)
    finally:
        conn.unlink("ir.attachment", [attachment])

    download = _fetched(handler, result)
    assert download.data == PDF
    assert (download.name, download.mime_type) == ("INV-LIVE-0001.pdf", "application/pdf")
    assert result.structured_content["size_bytes"] == len(PDF)


@pytest.mark.asyncio
async def test_an_image_field_comes_out_as_an_image(live):
    handler, conn, partner = live
    conn.write("res.partner", [partner], {"image_1920": base64.b64encode(PNG).decode()})

    result = await handler._handle_file_get_tool(None, "res.partner", partner, "image_1920")

    download = _fetched(handler, result)
    assert download.mime_type == "image/png"
    assert download.name.endswith(".png")
    assert download.data.startswith(b"\x89PNG")
