# SPDX-License-Identifier: MPL-2.0
# SPDX-FileCopyrightText: 2025 Andrey Ivanov <ivnv.xd@gmail.com>
# SPDX-FileCopyrightText: 2025-2026 Pantalytics B.V.
#
# Derived from mcp-server-odoo (https://github.com/ivnvxd/mcp-server-odoo).
# This file stays under the Mozilla Public License 2.0; see LICENSE.MPL-2.0.
"""Shared exceptions for Odoo MCP server."""


class OdooConnectionError(Exception):
    """Exception raised when connection to Odoo fails."""

    pass


class OdooTimeoutError(OdooConnectionError):
    """A request to the Odoo server timed out.

    Distinct from OdooConnectionError so callers that probe repeatedly
    (e.g. the per-operation permission checks) can stop after the first
    timeout instead of paying the full timeout once per probe.
    """

    pass


class OdooExecutionError(OdooConnectionError):
    """Odoo received the request and refused it.

    This is a fault the Odoo server returned *after* the request arrived --
    an invalid field in a domain, a method or model that does not exist, a
    denied permission, or a business-rule (UserError/ValidationError)
    violation. The transport worked; the request itself is the problem.

    Kept a subclass of OdooConnectionError so callers that already catch
    OdooConnectionError keep working, but named distinctly so the failure is
    no longer counted as a connection outage and so it is never retried:
    retrying a request Odoo already rejected cannot succeed, and for a write
    that partly committed it is unsafe. A bare OdooConnectionError means the
    transport failed (the request may never have reached Odoo) and is the
    only kind a caller may retry.

    The message reads like Odoo's own: ``ValidationError: <Odoo's text>``,
    with the exception class Odoo raised (``error_type``) on both transports,
    so the caller can tell a business rule (change the data) from a bad call
    (change the call).
    """

    def __init__(
        self,
        message: str = "",
        *,
        error_type: str | None = None,
        status_code: int | None = None,
    ):
        super().__init__(message)
        self.error_type = error_type
        self.status_code = status_code


# ``error_type`` of an OdooExecutionError for a request that a firewall or
# proxy in front of Odoo refused (an opaque 403); Odoo itself never saw it.
BLOCKED = "Blocked"


# What a transport error says about why Odoo did not answer, in words. The
# raw text ("Failed to perform, curl: (7) Failed to connect to 127.0.0.1 port
# 8269 after 0 ms: Couldn't connect to server. See https://curl.se/...", or
# "[Errno 111] Connection refused") stays in the log.
_UNREACHABLE_REASONS = (
    (
        ("resolve", "name or service not known", "getaddrinfo", "nodename"),
        "its address was not found",
    ),
    (
        ("refused", "couldn't connect", "failed to connect", "could not connect"),
        "the connection was refused",
    ),
    (
        (
            "reset",
            "empty reply",
            "remote end closed",
            "connection aborted",
            "broken pipe",
            "recv failure",
        ),
        "the connection was dropped",
    ),
)

UNREACHABLE_PREFIX = "Connection failed: "
"""Admin's ``TRANSPORT_MARKERS`` key on this prefix (a transport failure, not
a refused login); ``tools._common.odoo_error_as_validation`` drops it."""


def odoo_unreachable(url: str, cause: object) -> OdooConnectionError | None:
    """One sentence for an Odoo that did not answer, or None when the cause
    is not one of the known ones (the caller keeps its own message)."""
    text = str(cause).lower()
    for markers, reason in _UNREACHABLE_REASONS:
        if any(marker in text for marker in markers):
            return OdooConnectionError(
                f"{UNREACHABLE_PREFIX}Odoo at {url} did not answer ({reason}); "
                "it may be stopped or restarting."
            )
    return None
