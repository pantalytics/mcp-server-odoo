"""Pytest configuration and fixtures for Odoo MCP Server tests."""

import os
import socket
import xmlrpc.client

import pytest
from dotenv import load_dotenv

from mcp_server_odoo.config import OdooConfig

# Load .env file for tests
load_dotenv()


def is_odoo_server_available(host: str = "localhost", port: int = 8069) -> bool:
    """Check if Odoo server is available at the given host and port."""
    try:
        # TCP socket probe (transport-agnostic)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)
        result = sock.connect_ex((host, port))
        sock.close()

        if result != 0:
            return False

        base_url = f"http://{host}:{port}"

        # XML-RPC version probe works on all Odoo versions
        try:
            proxy = xmlrpc.client.ServerProxy(f"{base_url}/xmlrpc/2/common")
            proxy.version()
            return True
        except Exception:
            return False

    except Exception:
        return False


# Global flag for Odoo server availability — derive host/port from ODOO_URL
def _parse_odoo_host_port() -> tuple[str, int]:
    from urllib.parse import urlparse

    url = os.getenv("ODOO_URL", "http://localhost:8069")
    parsed = urlparse(url)
    return parsed.hostname or "localhost", parsed.port or 8069


_host, _port = _parse_odoo_host_port()
ODOO_SERVER_AVAILABLE = is_odoo_server_available(_host, _port)


def pytest_configure(config):
    """Configure pytest with custom markers."""
    config.addinivalue_line(
        "markers", "odoo_required: mark test as requiring a running Odoo server"
    )
    config.addinivalue_line(
        "markers", "e2e: mark test as end-to-end requiring a running Odoo server"
    )
    config.addinivalue_line(
        "markers", "xmlrpc_only: mark test as requiring XML-RPC / MCP module (skip in json2 mode)"
    )
    config.addinivalue_line(
        "markers", "json2_only: mark test as requiring JSON/2 API (skip in xmlrpc mode)"
    )


def pytest_collection_modifyitems(config, items):
    """Modify test collection to skip tests based on server availability and API version."""
    if not ODOO_SERVER_AVAILABLE:
        skip_odoo = pytest.mark.skip(reason=f"Odoo server not available at {_host}:{_port}")

        for item in items:
            # Skip tests marked with 'integration' or 'e2e' when server is not available
            if "integration" in item.keywords or "e2e" in item.keywords:
                item.add_marker(skip_odoo)

            # Skip tests marked with 'odoo_required' when server is not available
            if "odoo_required" in item.keywords:
                item.add_marker(skip_odoo)

            # Also check for specific test names that indicate they need a real server
            test_name = item.name.lower()
            if any(keyword in test_name for keyword in ["real_server", "integration"]):
                item.add_marker(skip_odoo)

    # xmlrpc_only and json2_only markers: skip based on auto-detected API version
    # at test collection time. Since we always auto-detect, these markers are
    # only meaningful when a live Odoo server is available.
    if ODOO_SERVER_AVAILABLE:
        from mcp_server_odoo.version_detect import detect_api_version

        detected, _ = detect_api_version(f"http://{_host}:{_port}")
        if detected == "json2":
            skip_xmlrpc = pytest.mark.skip(
                reason="Test requires XML-RPC/MCP module, skipping for Odoo 19+ (json2)"
            )
            for item in items:
                if "xmlrpc_only" in item.keywords:
                    item.add_marker(skip_xmlrpc)
        else:
            skip_json2 = pytest.mark.skip(reason="Test requires JSON/2 API (Odoo 19+)")
            for item in items:
                if "json2_only" in item.keywords:
                    item.add_marker(skip_json2)


@pytest.fixture(autouse=True)
def rate_limit_delay(request):
    """Add a delay between tests to avoid rate limiting (only when needed)."""
    # Add delay BEFORE integration tests that hit the real server
    test_name = request.node.name.lower() if hasattr(request.node, "name") else ""
    class_name = request.cls.__name__ if request.cls else ""

    # Check if this is an integration test that needs rate limit protection
    if (
        "integration" in request.keywords
        or "e2e" in request.keywords
        or "Integration" in class_name
        or "E2E" in class_name
        or "integration" in test_name
        or "real_" in test_name
    ):
        import time

        time.sleep(0.5)  # Brief delay before integration tests to avoid rate limiting

    yield


def live_connection(config: OdooConfig, **kwargs):
    """The connection class the server itself would pick for this Odoo.

    load_config() and OdooConfig.from_env() leave api_version at 'auto'; the
    server resolves it by asking the Odoo. A live test that read 'auto' as
    XML-RPC tested Odoo 19 over the transport no customer on 19 uses.
    """
    if config.api_version == "auto":
        from mcp_server_odoo.version_detect import detect_api_version

        config.api_version = detect_api_version(config.url)[0]
    if config.api_version == "json2":
        from mcp_server_odoo.odoo_json2_connection import OdooJSON2Connection

        return OdooJSON2Connection(config, **kwargs)
    from mcp_server_odoo.odoo_connection import OdooConnection

    return OdooConnection(config, **kwargs)


@pytest.fixture
def odoo_server_required():
    """Fixture that skips test if Odoo server is not available."""
    if not ODOO_SERVER_AVAILABLE:
        pytest.skip(f"Odoo server not available at {_host}:{_port}")


@pytest.fixture
def handle_rate_limit():
    """Fixture that handles rate limiting errors gracefully."""
    import urllib.error

    try:
        yield
    except Exception as e:
        # Check if this is a rate limit error
        if isinstance(e, urllib.error.HTTPError) and e.code == 429:
            pytest.skip("Skipping due to rate limiting")
        elif "429" in str(e) or "TOO MANY REQUESTS" in str(e):
            pytest.skip("Skipping due to rate limiting")
        else:
            raise


@pytest.fixture
def test_config_with_server_check(odoo_server_required) -> OdooConfig:
    """Create test configuration, but skip if server not available."""
    # Require environment variables to be set
    if not os.getenv("ODOO_URL"):
        pytest.skip("ODOO_URL environment variable not set. Please configure .env file.")

    if not os.getenv("ODOO_API_KEY"):
        pytest.skip("ODOO_API_KEY environment variable not set. Please configure .env file.")

    from mcp_server_odoo.version_detect import detect_api_version

    odoo_url = os.getenv("ODOO_URL")
    detected, _ = detect_api_version(odoo_url)

    return OdooConfig(
        url=odoo_url,
        api_key=os.getenv("ODOO_API_KEY"),
        username=os.getenv("ODOO_USER") or None,  # Odoo 14-18 needs the login with a key
        database=os.getenv("ODOO_DB"),
        log_level=os.getenv("ODOO_MCP_LOG_LEVEL", "INFO"),
        default_limit=int(os.getenv("ODOO_MCP_DEFAULT_LIMIT", "10")),
        max_limit=int(os.getenv("ODOO_MCP_MAX_LIMIT", "100")),
        api_version=detected,
    )


@pytest.fixture
def odoo_connection(test_config_with_server_check):
    """Create a connection using the appropriate backend for the current API version.

    Factory fixture: creates OdooJSON2Connection or OdooConnection based on
    ODOO_API_VERSION env var. Connects and authenticates before yielding.
    """
    conn = live_connection(test_config_with_server_check)
    conn.connect()
    conn.authenticate()
    yield conn
    conn.disconnect()
