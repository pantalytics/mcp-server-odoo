"""file_get: a file from Odoo reaches the client, never the model.

Mocked connection, no network. What matters is the answer's shape: a client
that declared the files extension gets a download target in `_meta`; one that
did not gets a link as text; a server without a public address points to the
file in Odoo. In no case does the base64 appear in what the model reads.
"""

import base64
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mcp_server_odoo.config import OdooConfig
from mcp_server_odoo.downloads import FILES_EXTENSION, MAX_DOWNLOAD_BYTES, DownloadStore
from mcp_server_odoo.error_handling import ValidationError
from mcp_server_odoo.odoo_connection import OdooConnection
from mcp_server_odoo.server import create_fastmcp_app
from mcp_server_odoo.tools import OdooToolHandler
from mcp_server_odoo.tools.files import sniff_mime_type
from tests.test_tools_offload import _make_handler

PDF = b"%PDF-1.7\n" + b"x" * 2000
PNG = b"\x89PNG\r\n\x1a\n" + b"y" * 50
DECLARED = SimpleNamespace(
    client_capabilities=SimpleNamespace(extensions={FILES_EXTENSION: {"download": {}}})
)


ATTACHMENT_FIELDS = {"datas": {"type": "binary"}, "raw": {"type": "binary"}}
ODOO_20_FIELDS = {"raw": {"type": "binary"}}


def _connection(
    attachments=None, records=None, fields=None, field_attachments=None, attachment_fields=None
):
    attachments = attachments or {}
    field_attachments = field_attachments or {}
    records = records or {}
    conn = MagicMock(spec=OdooConnection)
    conn.is_authenticated = True
    conn._base_url = "https://acme.odoo.com"
    conn.reads = []

    def read(model, ids, fields=None):
        conn.reads.append((model, tuple(fields or ())))
        table = attachments if model == "ir.attachment" else records
        return [
            {k: v for k, v in table[i].items() if k in (fields or table[i])}
            for i in ids
            if i in table
        ]

    def search(model, domain, **kwargs):
        conn.reads.append((model, "search"))
        key = tuple(value for _, _, value in domain)
        return [field_attachments[key]] if key in field_attachments else []

    conn.read.side_effect = read
    conn.search.side_effect = search
    conn.fields_get.side_effect = lambda model: (
        (attachment_fields or ATTACHMENT_FIELDS) if model == "ir.attachment" else fields or {}
    )
    return conn


def _attachment(data=PDF, **extra):
    row = {
        "name": "INV-2026-0001.pdf",
        "mimetype": "application/pdf",
        "file_size": len(data),
        "type": "binary",
        "url": False,
        "datas": base64.b64encode(data).decode(),
    }
    row.update(extra)
    return row


def _handler(conn, store=True):
    handler, app = _make_handler(conn)
    handler.downloads = DownloadStore("https://mcp.example.com") if store else None
    return handler, app


def _text(result):
    return " ".join(block.text for block in result.content)


@pytest.mark.asyncio
async def test_a_declaring_client_gets_a_download_target():
    handler, _ = _handler(_connection({7: _attachment()}))

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=DECLARED)

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert target["name"] == "INV-2026-0001.pdf"
    assert target["mimeType"] == "application/pdf"
    assert target["size"] == len(PDF)
    assert target["credentials"] == "omit"
    download = handler.downloads.get(target["url"].rsplit("/", 1)[1])
    assert download.data == PDF
    assert _text(result).startswith(f"Offering INV-2026-0001.pdf ({len(PDF)} bytes) for download.")
    # A client that strips the target still leaves the user the link.
    assert target["url"] in _text(result)
    assert result.structured_content["delivered"] is True
    assert result.structured_content["odoo_url"] == (
        "https://acme.odoo.com/web/content/7?download=true"
    )


@pytest.mark.asyncio
async def test_the_bytes_never_reach_the_model():
    handler, _ = _handler(_connection({7: _attachment()}))

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=DECLARED)

    seen = _text(result) + json.dumps(result.structured_content)
    assert _attachment()["datas"][:40] not in seen


@pytest.mark.asyncio
async def test_a_client_without_the_extension_gets_the_link_as_text():
    handler, _ = _handler(_connection({7: _attachment()}))

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=None)

    assert result.meta is None
    url = result.structured_content["download_url"]
    assert url.startswith("https://mcp.example.com/downloads/")
    assert url in _text(result)
    assert "No file was delivered in the chat" in _text(result)
    assert result.structured_content["delivered"] is False
    assert result.structured_content["expires_at"]


@pytest.mark.asyncio
async def test_without_a_download_address_it_says_where_the_file_is_in_odoo():
    handler, _ = _handler(_connection({7: _attachment()}), store=False)

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=DECLARED)

    assert result.meta is None
    assert result.structured_content["download_url"] is None
    assert "https://acme.odoo.com/web/content/7?download=true" in _text(result)


@pytest.mark.asyncio
async def test_a_file_over_the_cap_is_refused_before_its_bytes_are_read():
    conn = _connection({7: _attachment(file_size=MAX_DOWNLOAD_BYTES + 1)})
    handler, _ = _handler(conn)

    with pytest.raises(ValidationError, match="Open it in Odoo"):
        await handler._handle_file_get_tool(7, None, None, None)
    assert all("datas" not in fields for _, fields in conn.reads)


@pytest.mark.asyncio
async def test_a_link_attachment_is_named_not_fetched():
    conn = _connection({7: _attachment(type="url", url="https://drive.example.com/x")})
    handler, _ = _handler(conn)

    with pytest.raises(ValidationError, match="https://drive.example.com/x"):
        await handler._handle_file_get_tool(7, None, None, None)


@pytest.mark.asyncio
async def test_a_missing_or_empty_attachment_says_so():
    handler, _ = _handler(_connection({8: _attachment(datas=False)}))

    with pytest.raises(ValidationError, match="not found"):
        await handler._handle_file_get_tool(7, None, None, None)
    with pytest.raises(ValidationError, match="empty"):
        await handler._handle_file_get_tool(8, None, None, None)


@pytest.mark.asyncio
async def test_a_binary_field_with_its_file_name_field():
    conn = _connection(
        records={
            3: {
                "display_name": "Acme",
                "certificate": base64.b64encode(PDF).decode(),
                "certificate_filename": "kvk.pdf",
            }
        },
        fields={
            "certificate": {"type": "binary"},
            "certificate_filename": {"type": "char"},
        },
    )
    handler, _ = _handler(conn)

    result = await handler._handle_file_get_tool(
        None, "res.partner", 3, "certificate", ctx=DECLARED
    )

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert (target["name"], target["mimeType"]) == ("kvk.pdf", "application/pdf")
    assert result.structured_content["odoo_url"] == (
        "https://acme.odoo.com/web/content/res.partner/3/certificate?download=true"
    )


@pytest.mark.asyncio
async def test_an_image_field_is_named_after_its_record():
    conn = _connection(
        records={3: {"display_name": "Chair/Blue", "image_1920": base64.b64encode(PNG).decode()}},
        fields={"image_1920": {"type": "image"}},
    )
    handler, _ = _handler(conn)

    result = await handler._handle_file_get_tool(
        None, "product.template", 3, "image_1920", ctx=DECLARED
    )

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert (target["name"], target["mimeType"]) == ("Chair-Blue image_1920.png", "image/png")


@pytest.mark.asyncio
async def test_a_field_that_is_not_binary_is_refused():
    conn = _connection(records={3: {"name": "Acme"}}, fields={"name": {"type": "char"}})
    handler, _ = _handler(conn)

    with pytest.raises(ValidationError, match="not binary/image"):
        await handler._handle_file_get_tool(None, "res.partner", 3, "name")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args",
    [
        (None, None, None, None),
        (7, "res.partner", 3, "image_1920"),
        (None, "res.partner", None, "image_1920"),
        (None, "res.partner", 3, None),
    ],
)
async def test_the_arguments_name_one_file(args):
    handler, _ = _handler(_connection())

    with pytest.raises(ValidationError, match="attachment_id"):
        await handler._handle_file_get_tool(*args)


@pytest.mark.asyncio
async def test_through_the_sdk_the_answer_keeps_its_shape():
    app = create_fastmcp_app()
    config = OdooConfig(url="https://acme.odoo.com", api_key="k", database="d")
    handler = OdooToolHandler(app, _connection({7: _attachment()}), MagicMock(), config)
    handler.downloads = DownloadStore("https://mcp.example.com")

    result = await app.call_tool("file_get", {"attachment_id": 7})

    assert result.structured_content["name"] == "INV-2026-0001.pdf"
    assert result.structured_content["delivered"] is False
    assert "/downloads/" in result.content[0].text


@pytest.mark.parametrize(
    "data,expected",
    [
        (PDF, "application/pdf"),
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"GIF89a", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8", "image/webp"),
        (b'<?xml version="1.0"?><svg xmlns="x"/>', "image/svg+xml"),
        (b"PK\x03\x04", "application/zip"),
        (b"plain", "application/octet-stream"),
    ],
)
def test_sniff_mime_type(data, expected):
    assert sniff_mime_type(data) == expected


@pytest.mark.asyncio
async def test_a_field_kept_as_an_attachment_is_size_checked_before_its_bytes():
    big = _attachment(file_size=MAX_DOWNLOAD_BYTES + 1)
    conn = _connection(
        attachments={40: big},
        records={3: {"display_name": "Acme", "datas_field": "x"}},
        fields={"datas_field": {"type": "binary"}},
        field_attachments={("res.partner", 3, "datas_field"): 40},
    )
    handler, _ = _handler(conn)

    with pytest.raises(ValidationError, match="Open it in Odoo"):
        await handler._handle_file_get_tool(None, "res.partner", 3, "datas_field")
    assert ("res.partner", ("datas_field",)) not in conn.reads
    assert all("datas" not in fields for _, fields in conn.reads)


@pytest.mark.asyncio
async def test_a_field_kept_as_an_attachment_keeps_the_record_name():
    conn = _connection(
        attachments={40: _attachment(data=PNG, mimetype="image/png", name="image_1920")},
        records={3: {"display_name": "Chair"}},
        fields={"image_1920": {"type": "image"}},
        field_attachments={("product.template", 3, "image_1920"): 40},
    )
    handler, _ = _handler(conn)

    result = await handler._handle_file_get_tool(
        None, "product.template", 3, "image_1920", ctx=DECLARED
    )

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert (target["name"], target["mimeType"]) == ("Chair image_1920.png", "image/png")
    assert handler.downloads.get(target["url"].rsplit("/", 1)[1]).data == PNG


@pytest.mark.asyncio
async def test_an_attachment_name_is_a_file_name_not_a_path():
    handler, _ = _handler(_connection({7: _attachment(name="INV/2026/../0001\\x.pdf")}))

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=DECLARED)

    name = result.meta[FILES_EXTENSION]["downloads"][0]["name"]
    assert "/" not in name and "\\" not in name
    assert name == "INV-2026-..-0001-x.pdf"


@pytest.mark.asyncio
async def test_the_shared_slot_is_free_during_the_checks(monkeypatch):
    from mcp_server_odoo.tools import _common

    seen = []
    conn = _connection({7: _attachment()})
    original = conn.read.side_effect

    def read(model, ids, fields=None):
        seen.append((tuple(fields or ()), _common._BINARY_UPLOAD_SEMAPHORE._value))
        return original(model, ids, fields)

    conn.read.side_effect = read
    handler, _ = _handler(conn)
    full = _common.MAX_CONCURRENT_BINARY_UPLOADS

    await handler._handle_file_get_tool(7, None, None, None)

    assert seen[0][1] == full  # the metadata read
    assert seen[-1] == (("datas",), full - 1)  # only the bytes hold the slot


@pytest.mark.asyncio
async def test_on_odoo_20_the_bytes_come_from_raw_as_an_object():
    """saas-19.3 and Odoo 20 dropped `datas`; a binary reads as {content, size}."""
    row = _attachment()
    row["raw"] = {"content": row.pop("datas"), "size": len(PDF)}
    conn = _connection({7: row}, attachment_fields=ODOO_20_FIELDS)
    handler, _ = _handler(conn)

    result = await handler._handle_file_get_tool(7, None, None, None, ctx=DECLARED)

    target = result.meta[FILES_EXTENSION]["downloads"][0]
    assert handler.downloads.get(target["url"].rsplit("/", 1)[1]).data == PDF
    assert ("ir.attachment", ("raw",)) in conn.reads
    assert all("datas" not in fields for _, fields in conn.reads)


@pytest.mark.asyncio
async def test_on_odoo_20_an_image_field_reads_as_an_object():
    conn = _connection(
        records={
            3: {
                "display_name": "Chair",
                "image_1920": {"content": base64.b64encode(PNG).decode(), "size": len(PNG)},
            }
        },
        fields={"image_1920": {"type": "image"}},
        attachment_fields=ODOO_20_FIELDS,
    )
    handler, _ = _handler(conn)

    result = await handler._handle_file_get_tool(
        None, "product.template", 3, "image_1920", ctx=DECLARED
    )

    assert result.meta[FILES_EXTENSION]["downloads"][0]["mimeType"] == "image/png"
