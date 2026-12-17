"""Fetching a user-supplied URL without reaching into the server's own network.

Every outbound HTTP call the server makes to a URL a caller chose (today: the
`source` of `binary_field_set`) goes through here. The guard refuses hosts the
server should never dial on a caller's behalf: loopback, RFC1918 private
ranges, the shared 100.64.0.0/10 range, link-local (the 169.254.169.254 cloud
metadata address), multicast, reserved, anything not globally routable and
unspecified addresses, their IPv4-mapped IPv6 forms, `localhost` and `.local`
names. A name is RESOLVED and every address it resolves to is checked, so a
public name pointing at an internal IP (DNS rebinding) is refused too, and an
unresolvable name fails closed.

Redirects are never followed blindly: each hop is parsed and checked again
before it is fetched, because a benign public URL can 302 to an internal one.

Self-hosters whose file server lives on their own LAN can switch the guard
off with ODOO_MCP_ALLOW_PRIVATE_FETCH=true. There is no other fallback.

The name is resolved once, in a worker thread so a slow resolver never
stalls the event loop, and the connection goes to the address that was
checked: the request is sent to that IP with the original name in the Host
header and as the TLS server name, so the certificate is still verified
against the name. A resolver that answers differently on a second lookup
(DNS rebinding with a zero TTL) never gets one.
Behind an outbound proxy (HTTPS_PROXY) the name is checked but not pinned:
the proxy dials it, and pinning is the proxy's job then.
"""

from __future__ import annotations

import asyncio
import os
import socket
from ipaddress import ip_address
from typing import Optional, Tuple
from urllib.parse import urlparse
from urllib.request import getproxies, proxy_bypass

import httpx

from .error_handling import ValidationError

ALLOW_PRIVATE_FETCH_ENV = "ODOO_MCP_ALLOW_PRIVATE_FETCH"


def is_unreachable_host(hostname: Optional[str]) -> bool:
    """True for a host this server must not fetch from on a caller's behalf.

    Pure classification, no env lookup: callers that want the self-hosting
    opt-out go through `fetch_blocked`.
    """
    host = (hostname or "").lower().strip()
    if not host:
        return True
    if host == "localhost" or host.endswith(".local"):
        return True

    try:
        return _internal(ip_address(host))  # literal IP supplied directly
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # fail closed: unresolvable host is unreachable
    except (UnicodeError, ValueError):
        # A hostname getaddrinfo cannot even encode (an empty label, an
        # over-long one, anything IDNA rejects) resolves to nothing, so it
        # belongs with the unresolvable hosts. Answer, do not raise.
        return True
    for info in infos:
        try:
            if _internal(ip_address(info[4][0])):
                return True
        except ValueError:
            continue
    return False


def private_fetch_allowed() -> bool:
    """Whether the operator switched the guard off (self-hosting on a LAN)."""
    return os.getenv(ALLOW_PRIVATE_FETCH_ENV, "").strip().lower() in ("true", "1")


def fetch_blocked(hostname: Optional[str]) -> bool:
    """The gate every caller-supplied fetch applies, opt-out included."""
    if private_fetch_allowed():
        return False
    return is_unreachable_host(hostname)


def _internal(ip) -> bool:
    """True for an address the server must not dial (see is_unreachable_host)."""
    # Unwrap IPv4-mapped IPv6 (::ffff:169.254.169.254) before classifying.
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    # The five named flags miss the shared range 100.64.0.0/10 (Alibaba's
    # metadata at 100.100.100.200, Tailscale) and multicast; "not global"
    # alone would let NAT64 64:ff9b::/96 through, which the flags block.
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_unspecified
        or ip.is_multicast
        or not ip.is_global
    )


def _refused(what: str, host: Optional[str]) -> ValidationError:
    return ValidationError(
        f"{what} points at '{host}', a private or internal address. "
        "This server only fetches public URLs. Self-hosting on a LAN? Set "
        f"{ALLOW_PRIVATE_FETCH_ENV}=true to allow it."
    )


def _pinned_target(url: str, *, what: str) -> Tuple[str, Optional[str]]:
    """Check one URL (initial or redirect) and pin it to a checked address.

    Returns the URL to request and the name to send as Host / TLS server
    name, or None when the URL is used as is (an IP literal, or the guard
    switched off). Blocking: resolves the name, so call it off the loop.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValidationError(f"{what} must be an http(s) URL, got scheme '{parsed.scheme}'")
    if not parsed.netloc:
        raise ValidationError(f"{what} is missing a host")
    if private_fetch_allowed():
        return url, None
    host = (parsed.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        raise _refused(what, parsed.hostname)
    try:
        if _internal(ip_address(host)):
            raise _refused(what, parsed.hostname)
        return url, None  # a literal IP needs no lookup, so nothing to rebind
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, ValueError):
        raise _refused(what, parsed.hostname) from None  # fail closed
    addresses = []
    for info in infos:
        try:
            addresses.append(ip_address(info[4][0]))
        except ValueError:
            continue
    if not addresses or any(_internal(ip) for ip in addresses):
        raise _refused(what, parsed.hostname)
    if _proxied(parsed.scheme, host):
        # An outbound proxy dials the name itself; an IP literal would only
        # break its own allow-list. The check above still ran.
        return url, None
    pinned = addresses[0]
    netloc = f"[{pinned}]" if pinned.version == 6 else str(pinned)
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    if "@" in parsed.netloc:
        netloc = parsed.netloc.rsplit("@", 1)[0] + "@" + netloc
    return parsed._replace(netloc=netloc).geturl(), host


def _proxied(scheme: str, host: str) -> bool:
    """Whether httpx sends this request through a proxy from the environment."""
    proxies = getproxies()
    return bool(proxies.get(scheme) or proxies.get("all")) and not proxy_bypass(host)


def _host_header(url: str) -> str:
    parsed = urlparse(url)
    return parsed.netloc.rsplit("@", 1)[-1]


async def fetch_bytes(
    source: str,
    *,
    max_bytes: int,
    timeout: float = 30.0,
    deadline: float = 120.0,
    max_redirects: int = 5,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> bytes:
    """GET a caller-supplied URL and return its body, checking every hop.

    `timeout` bounds each read; `deadline` bounds the whole fetch, so a source
    that drips one byte at a time cannot hold the caller forever.

    Raises ValidationError for a refused host, a bad scheme, too many
    redirects, a non-2xx answer, a transport error, a body over max_bytes or
    a fetch past the deadline. `transport` exists for tests
    (httpx.MockTransport).
    """
    try:
        return await asyncio.wait_for(
            _fetch(source, max_bytes, timeout, max_redirects, transport), deadline
        )
    except asyncio.TimeoutError:
        raise ValidationError(
            f"The file took longer than {int(deadline)} seconds to download"
        ) from None


async def _fetch(source, max_bytes, timeout, max_redirects, transport) -> bytes:
    url = source
    what = "source"
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, transport=transport
    ) as client:
        try:
            for _hop in range(max_redirects + 1):
                target, name = await asyncio.to_thread(_pinned_target, url, what=what)
                headers = {}
                extensions = {}
                if name is not None:
                    headers["Host"] = _host_header(url)
                    if urlparse(url).scheme == "https":
                        extensions["sni_hostname"] = name
                async with client.stream(
                    "GET", target, headers=headers, extensions=extensions
                ) as resp:
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location:
                            raise ValidationError("source redirected without a Location header")
                        # Join against the name, not the pinned address, so a
                        # relative Location keeps its Host and is checked again.
                        url = str(httpx.URL(url).join(location))
                        what = "source redirect"
                        continue
                    resp.raise_for_status()
                    chunks = []
                    total = 0
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValidationError(
                                f"Source exceeds max size of {max_bytes // (1024 * 1024)} MB"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks)
        except httpx.HTTPError as e:
            raise ValidationError(f"Failed to fetch source URL: {e}") from e
    raise ValidationError(f"source redirected more than {max_redirects} times")
