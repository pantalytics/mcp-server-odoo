# Scenarios: what odoo-mcp-pro promises, and how each promise is proven

Derived from what the product promises (README, SETUP.md, docs/adr), not from
the code. One line per flow. Cross-repository flows (hosted connect, billing,
apps) live in odoo-mcp-pro-admin `docs/plans/platform-scenarios.md`.

Kinds: happy, edge, error, rights, version, upgrade, UI.
How: **test** (pytest, mocked Odoo), **live** (pytest or script against a real
Odoo in Docker), **API** (an MCP client over stdio or HTTP), **Playwright**,
**hurried** (someone who does not know the product tries it).
Status: ✓ proven, ✗ known gap, ? unproven.

Baseline 2026-12-16 (branch claude/sweet-gates-fdzkqg, Python 3.12): 856
passed, 111 skipped, ruff check and format clean, 500-line check OK. Every
skip is a test that needs a live Odoo; CI has none (`-m "not integration"`),
so in CI those 111 never run.

## Connect

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Self-host over stdio with `ODOO_URL` + `ODOO_API_KEY`, the assistant lists the tools | happy | test (test_server_foundation, test_tool_names) | ✓; API 2026-12-16: real stdio client on Odoo 19, 20 tools, a search answered |
| Same, against a real Odoo 19/20 over JSON/2 | happy, version | live (test_e2e_*, test_transport_integration) | ✓ API 2026-12-16 (Odoo 19, streamable HTTP + stdio, real MCP client); ✗ the live tests themselves: on Odoo 19 3 fail + 1 error, harness only |
| Same, against Odoo 14-18 over XML-RPC with user + password | happy, version | live (test_xmlrpc_operations; scripts/live_multi_company.sh covers 18 only) | ✓ API on Odoo 17 2026-12-16 (search, create, update, actions, import, errors); ✗ live tests on 17: 9 fail + 8 errors (no database passed, old /mcp/ endpoints); 14-16 never run |
| The right protocol is picked from the Odoo version, no setting needed | version | test (test_version_detect, test_detection) | ✓ |
| Odoo.sh / odoo.com: no database name needed; self-hosted without one stops with a clear error | edge, error | test (test_database_discovery, test_config, test_classification) | ✓ |
| Wrong URL or dead Odoo: the assistant hears what to fix, not a stack trace | error | test (test_error_messages, test_tool_failure_recovery) | ✓ mid-session (refused, 30 s timeout: clear); ✓ test: a browser URL ending in /odoo or /web is refused with the address to use, and an Odoo that cannot be reached stops with one sentence instead of guessing XML-RPC (test_server_foundation); ✗ at start: wrong database prints Odoo's raw 404 HTML |
| Wrong or revoked API key: "check your key", and nothing is written | error, rights | test (test_authentication; live part skipped) | ✓ at start (server refuses: "Invalid apikey"); ✗ live mid-session on 19: a revoked or expired key answers "Operation 'read' not allowed" |
| HTTP mode on a non-local address refuses to start without `ODOO_MCP_ALLOWED_HOSTS`; other Host or Origin refused | rights | test (test_http_rebinding) | ✓ API 2026-12-16: 0.0.0.0 refused to start, Host 421, Origin 403 |
| Copy the README's Claude Desktop config, it works first time | happy | hurried | ? |

## Read

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| "Show me unpaid invoices over 5,000 from Q4": search with a domain, sensible default fields | happy | test (test_search_smart_defaults, test_smart_fields) | ✓ |
| Fetch one record by id; a missing id says so | happy, error | test (test_tools_crud) | ✓ API Odoo 17 + 19 |
| Grouped totals per month or product, computed in Odoo | happy | test (test_aggregate_records) | ✓ API; ✓ test: a misnamed argument (group_by, filters, id) is refused with the name it meant (test_strict_args) |
| Export many records as CSV, with relation paths | happy, edge | test (test_record_export) | ✓ |
| A large answer is cut and says how to get the rest | edge | test (test_tools_offload, test_performance) | ✓ |
| A field name that does not exist: the error names close matches | error | test (test_tool_failure_recovery) | ✓ API (emial: did you mean email?) |
| Discover models; a user without the ir.model right hears what an admin can grant | happy, rights | test (test_error_messages, #233) | ✓ |
| A user sees only what Odoo lets them see (ACLs, record rules) | rights | live (test_access_control) | ✓ API 2026-12-16 with a plain user's key on 17 and 19 (read, create, write refused by Odoo); live test skipped on 19 |
| Multi-company: reads and writes land in the right company | rights, edge | live (scripts/live_multi_company.sh, Odoo 18/19/20) | ✓ by hand 4.2.0, not in CI |

## Write

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Create, update, delete one record | happy | test (test_tools_crud, test_write_operations) | ✓ API Odoo 17 + 19 |
| The same for many records at once | happy | test (test_bulk_operations) | ✓ |
| Import twice with external ids: no duplicates | edge | test (test_import_records_context, test_load_records_rollback) | ✓ API: twice, one record (17 + 19) |
| A value Odoo would silently drop (computed read-only, unknown field) is refused, nothing written | error | test (test_ignored_values) | ✓ API (unknown and computed field refused, nothing written) |
| A business rule refusal ("no lines on the order") reaches the assistant in Odoo's own words | error | test (test_tool_error_mapping, ADR 0003) | ✓ API (confirm twice, delete a confirmed order, delete a used contact); note: Odoo 17 and 19 both confirm an order with no lines |
| Attach a file from a URL; private and metadata addresses refused, also when the name rebinds | happy, rights | test (test_safe_fetch, test_binary_field_set, test_detection_probes_ssrf) | ✓ API (169.254.169.254 and 127.0.0.1 refused); ✓ test: connection pinned to the checked address |
| Post a note or send a message on a record, with cc | happy, edge | test (test_post_message*) | ✓ |
| Delete and overwrite are marked destructive so the client asks first | rights | test (test_tool_annotations pins every tool's hints) | ✓ test; message_post stays destructive (it sends mail) |

## Act

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Run a standard Odoo action (confirm order, validate delivery) | happy | test (test_execute_method) | ✓ API (confirm, private method refused); ✗ `id` instead of `ids` is dropped: write runs on nothing and says completed |
| An action that opens a wizard asks the follow-up question and finishes on the answer | happy, edge | test (test_wizards, test_execute_method_input_required) | ✓ |
| Register a payment through the in-chat form | happy, UI | test (test_register_payment_app); Playwright | ✓ test, ? UI never seen in a real client |
| The form in dark mode, on a phone width | UI | Playwright | ? |
| Skills: "how do I set up my sync" finds the right skill | happy | test (test_skill_*) | ✓ API (connector-pro found) |

## Upgrade and hosted seam

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Old tool names keep working after the rename | upgrade | test (test_tool_names) | ✓ |
| The version the server reports matches the package | upgrade | test (test_version_consistency) | ✓ |
| The hosted service (admin repo) builds on this package without changes on its side | upgrade | admin's own suite at its pin | ✗ no test here pins the symbols admin imports |
| One JSON/2 connection shared by many threads stays one handle | edge | test (test_json2_curl_handles) | ✓ |
