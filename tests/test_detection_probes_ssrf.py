"""SSRF: detection probes must not follow redirects.

The setup-time probes SSRF-check only the submitted host. If a probe followed a
redirect, a benign public host could 302 the probe to an internal/metadata
address (e.g. 169.254.169.254) that was never checked, and the response would be
bucketed back into detection evidence (an exfil channel). Every probe HTTP call
must therefore pass allow_redirects=False.
"""

from unittest.mock import MagicMock, patch

from mcp_server_odoo import detection_probes as dp

_HTTP_PROBES = (
    dp._probe_web_version,
    dp._probe_web_health,
    dp._probe_web_login,
    dp._probe_root_headers,
    dp._probe_jsonrpc_version,
    dp._probe_json2_unauth,
)


def test_probes_never_follow_redirects():
    fake = MagicMock()
    resp = MagicMock()
    resp.status_code = 500  # force the non-2xx branch; we only check the call
    fake.get.return_value = resp
    fake.post.return_value = resp
    fake.request.return_value = resp

    with patch.object(dp, "cffi_requests", fake):
        for probe in _HTTP_PROBES:
            try:
                probe("https://acme.example.com", 5)
            except Exception:
                # Parsing the fake response may raise; we only assert how the
                # outbound call was made, which already happened by then.
                pass

    calls = fake.get.call_args_list + fake.post.call_args_list + fake.request.call_args_list
    assert calls, "no probe issued an HTTP call"
    for c in calls:
        assert c.kwargs.get("allow_redirects") is False, (
            f"probe call {c} must not follow redirects (SSRF)"
        )


def _resp(status, location=None, json_data=None):
    r = MagicMock()
    r.status_code = status
    r.headers = {"location": location} if location else {}
    r.json.return_value = json_data or {}
    return r


def test_version_detect_does_not_follow_a_redirect_to_an_internal_host():
    """detect_api_version: a member's URL that 302s to the metadata address."""
    from mcp_server_odoo import version_detect as vd

    fake = MagicMock()
    fake.get.side_effect = [_resp(302, "http://169.254.169.254/latest/meta-data/")]
    with patch.object(vd, "cffi_requests", fake):
        assert vd._detect_via_web_version("https://acme.example.com", 5) is None
    assert fake.get.call_count == 1
    assert fake.get.call_args.kwargs["allow_redirects"] is False


def test_version_detect_follows_http_to_https_on_the_same_host():
    from mcp_server_odoo import version_detect as vd

    fake = MagicMock()
    fake.get.side_effect = [
        _resp(301, "https://odoo.lan/web/version"),
        _resp(200, json_data={"version": "19.0", "version_info": [19, 0]}),
    ]
    with patch.object(vd, "cffi_requests", fake):
        assert vd._detect_via_web_version("http://odoo.lan", 5) == ("json2", "19.0")
    assert [c.args[0] for c in fake.get.call_args_list] == [
        "http://odoo.lan/web/version",
        "https://odoo.lan/web/version",
    ]
