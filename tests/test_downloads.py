"""The download store and its route: what a client fetching a file sees.

The rules are the client's (Claude's connector docs, "Files"): 200 with the
whole file or 206 for one Range, no redirect, a strong ETag that does not
change, a link that works for about an hour and more than once.
"""

from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp_server_odoo.downloads import (
    FILES_EXTENSION,
    MAX_DOWNLOAD_BYTES,
    DownloadStore,
    client_accepts_downloads,
    download_meta,
    download_route,
    sha256_digest,
)
from mcp_server_odoo.server import create_fastmcp_app

PDF = b"%PDF-1.7\n" + bytes(range(256)) * 4


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _client(store):
    return TestClient(Starlette(routes=[download_route(store)]))


def test_target_has_exactly_the_extension_keys():
    store = DownloadStore("https://mcp.example.com/")
    download = store.put(PDF, "Invoice INV-001.pdf", "application/pdf")

    assert download.url.startswith("https://mcp.example.com/downloads/")
    assert download_meta(download) == {
        FILES_EXTENSION: {
            "downloads": [
                {
                    "name": "Invoice INV-001.pdf",
                    "mimeType": "application/pdf",
                    "size": len(PDF),
                    "digest": {"algorithm": "sha-256", "value": sha256_digest(PDF)},
                    "url": download.url,
                    "credentials": "omit",
                }
            ]
        }
    }


def test_digest_is_base64url_without_padding():
    # SHA-256 of "abc", base64url, no padding.
    assert sha256_digest(b"abc") == "ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0"


def test_the_file_is_served_whole_and_more_than_once():
    store = DownloadStore("https://mcp.example.com")
    download = store.put(PDF, "Factuur €1.pdf", "application/pdf")
    client = _client(store)
    path = f"/downloads/{download.token}"

    first = client.get(path)
    second = client.get(path)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content == PDF
    assert first.headers["content-type"] == "application/pdf"
    assert first.headers["etag"] == second.headers["etag"] == f'"{download.digest}"'
    assert first.headers["accept-ranges"] == "bytes"
    assert "filename*=UTF-8''Factuur%20%E2%82%AC1.pdf" in first.headers["content-disposition"]
    assert "content-encoding" not in first.headers
    assert first.headers["content-security-policy"] == "sandbox; default-src 'none'"


@pytest.mark.parametrize(
    "header,start,end",
    [
        ("bytes=0-9", 0, 9),
        ("bytes=100-", 100, len(PDF) - 1),
        ("bytes=-10", len(PDF) - 10, len(PDF) - 1),
    ],
)
def test_a_range_gets_206_with_those_bytes(header, start, end):
    store = DownloadStore("https://mcp.example.com")
    download = store.put(PDF, "a.pdf", "application/pdf")

    response = _client(store).get(f"/downloads/{download.token}", headers={"Range": header})

    assert response.status_code == 206
    assert response.content == PDF[start : end + 1]
    assert response.headers["content-range"] == f"bytes {start}-{end}/{len(PDF)}"


@pytest.mark.parametrize("header", ["bytes=0-1,5-6", "bytes=99999-", "items=0-1", "bytes=-0"])
def test_a_range_it_cannot_serve_gets_the_whole_file(header):
    store = DownloadStore("https://mcp.example.com")
    download = store.put(PDF, "a.pdf", "application/pdf")

    response = _client(store).get(f"/downloads/{download.token}", headers={"Range": header})

    assert response.status_code == 200
    assert response.content == PDF


def test_head_answers_without_a_body():
    store = DownloadStore("https://mcp.example.com")
    download = store.put(PDF, "a.pdf", "application/pdf")

    response = _client(store).head(f"/downloads/{download.token}")

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == str(len(PDF))


def test_an_unknown_or_expired_link_is_404():
    clock = Clock()
    store = DownloadStore("https://mcp.example.com", clock=clock)
    download = store.put(PDF, "a.pdf", "application/pdf")
    client = _client(store)

    assert client.get("/downloads/not-a-token").status_code == 404
    clock.now += 3599
    assert client.get(f"/downloads/{download.token}").status_code == 200
    clock.now += 2
    assert client.get(f"/downloads/{download.token}").status_code == 404
    assert store._held == 0


def test_the_oldest_files_make_room_for_a_new_one():
    store = DownloadStore("https://mcp.example.com", max_bytes=10)
    old = store.put(b"123456", "old", "text/plain")
    new = store.put(b"abcdef", "new", "text/plain")

    assert store.get(old.token) is None
    assert store.get(new.token).data == b"abcdef"
    assert store._held == 6


def test_a_file_over_the_cap_is_refused():
    store = DownloadStore("https://mcp.example.com")
    with pytest.raises(ValueError, match="most this server hands out"):
        store.put(b"x" * (MAX_DOWNLOAD_BYTES + 1), "big", "application/octet-stream")


def test_the_store_needs_an_address():
    with pytest.raises(ValueError):
        DownloadStore("")
    with pytest.raises(ValueError):
        DownloadStore("mcp.example.com")


def _ctx(extensions):
    return SimpleNamespace(client_capabilities=SimpleNamespace(extensions=extensions))


@pytest.mark.parametrize(
    "ctx,expected",
    [
        (None, False),
        (SimpleNamespace(client_capabilities=None), False),
        (_ctx(None), False),
        (_ctx({}), False),
        (_ctx({FILES_EXTENSION: {}}), False),
        (_ctx({FILES_EXTENSION: {"upload": {}}}), False),
        (_ctx({FILES_EXTENSION: {"download": {}}}), True),
        (_ctx({FILES_EXTENSION: {"upload": {}, "download": {}}}), True),
    ],
)
def test_only_a_declared_download_gets_a_target(ctx, expected):
    assert client_accepts_downloads(ctx) is expected


def test_a_context_without_a_request_declares_nothing():
    class NoRequest:
        @property
        def client_capabilities(self):
            raise ValueError("no request")

    assert client_accepts_downloads(NoRequest()) is False


def test_the_server_advertises_the_extension_for_downloads_only():
    app = create_fastmcp_app()
    assert app._lowlevel_server.extensions[FILES_EXTENSION] == {}


def test_the_access_log_never_holds_a_working_link(caplog):
    import logging

    store = DownloadStore("https://mcp.example.com")
    download_route(store)  # installs the redaction on uvicorn's access log
    token = store.put(PDF, "a.pdf", "application/pdf").token

    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET", f"/downloads/{token}", "1.1", 200
        )

    assert token not in caplog.text
    assert "/downloads/<token>" in caplog.text


def test_a_link_serves_its_file_a_limited_number_of_times():
    from mcp_server_odoo.downloads import MAX_DOWNLOAD_GETS

    store = DownloadStore("https://mcp.example.com")
    download = store.put(PDF, "a.pdf", "application/pdf")
    client = _client(store)
    path = f"/downloads/{download.token}"

    for _ in range(MAX_DOWNLOAD_GETS):
        assert client.get(path).status_code == 200
    assert client.head(path).status_code == 200  # a HEAD costs nothing
    assert client.get(path).status_code == 410
