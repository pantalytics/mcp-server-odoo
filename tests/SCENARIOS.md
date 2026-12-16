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
passed, 111 skipped (after iteration 1: 916 passed, 30 skipped, 81 deselected integration; iteration 2 the same; iteration 3: 945 passed, 111 skipped), ruff check and format clean, 500-line check OK. Every
skip is a test that needs a live Odoo; CI has none (`-m "not integration"`),
so in CI those 111 never run.

## Connect

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Self-host over stdio with `ODOO_URL` + `ODOO_API_KEY`, the assistant lists the tools | happy | test (test_server_foundation, test_tool_names) | ✓; API 2026-12-16: real stdio client on Odoo 19, 20 tools, a search answered |
| Same, against a real Odoo 19/20 over JSON/2 | happy, version | live (test_e2e_*, test_transport_integration) | ✓ API 2026-12-16 (Odoo 19, streamable HTTP + stdio, real MCP client); ✗ the live tests themselves: on Odoo 19 3 fail + 1 error, harness only; ✓ API iter 2 2026-12-16: streamable HTTP, real MCP client, 20 tools with hints, search/create/update/delete/bulk/export/aggregate/actions; iter 3 2026-12-16 (HTTP, real client, Odoo 19): 20 tools, search/get/create/update/delete/import/export/aggregate/actions/message/payment walked; ✗ live suite on 19: 10 fail + 1 error, one harness cause (`_create_connection` in the live tests treats api_version 'auto' as XML-RPC) |
| Same, against Odoo 14-18 over XML-RPC with user + password | happy, version | live (test_xmlrpc_operations; scripts/live_multi_company.sh covers 18 only) | ✓ API on Odoo 17 2026-12-16 (search, create, update, actions, import, errors); ✗ live tests on 17: 9 fail + 8 errors (no database passed, old /mcp/ endpoints); 14-16 never run; iter 2: not re-run; ✓ API iter 3 on 17 over HTTP with ODOO_USER + key: search, create, link field given a name or [id, name] refused, import twice one record, 77 KB answer cut at 53 of 6725 with offset hint, missing id, private method refused; ✗ key without ODOO_USER (what SETUP's 'API key is strongly preferred' leads to) stops with the generic 'Authentication failed. Please check (1)...(3)' and never says to set ODOO_USER; a wrong ODOO_DB gets the same generic sentence |
| The right protocol is picked from the Odoo version, no setting needed | version | test (test_version_detect, test_detection) | ✓ |
| Odoo.sh / odoo.com: no database name needed; self-hosted without one stops with a clear error | edge, error | test (test_database_discovery, test_config, test_classification) | ✓; iter 2: self-hosted with one database (dbfilter) starts without ODOO_DB and works, log says database 'None'; SETUP.md says auto-detected, CLAUDE.md says no auto-detection: docs disagree; iter 3: unchanged, empty ODOO_DB starts on a one-database Odoo 19; docs still disagree |
| Wrong URL or dead Odoo: the assistant hears what to fix, not a stack trace | error | test (test_error_messages, test_tool_failure_recovery) | ✓ mid-session (refused, 30 s timeout: clear); ✓ API 2026-12-16 iter 1 over stdio: `ODOO_URL=.../odoo/contacts` refused with the root address, a closed port stops with "Could not reach Odoo at ... Check ODOO_URL"; ✗ at start: wrong database prints Odoo's raw 404 HTML, and every start error still prints a traceback under the sentence; iter 2 over HTTP: a host that never answers stops start after 20 s with "Could not reach Odoo ... Check ODOO_URL"; Odoo frozen mid-session: record_update says "Outcome unknown ... read the record before retrying" after 30 s, nothing written (the timeout was on the read before the write); ✗ still: wrong ODOO_DB prints Odoo's 404 HTML, traceback under every start error; ✓ verified iter 2 on 19 (stdio): wrong ODOO_DB says "Odoo has no database named 'nope' at this address. Check ODOO_DB", bad key one Preferences > Account Security line, no traceback (evidence iter2v/wrongdb.out); ✓ iter 3 over HTTP on 19: closed port, /odoo path, wrong ODOO_DB, never-answering host (20 s) each stop with one sentence, no traceback; Odoo frozen mid-session: create says 'Outcome unknown ... Read the record to check' and the record did land; ✗ Odoo stopped mid-session: 'Connection error: Connection failed: Failed to perform, curl: (7) ... See https://curl.se/libcurl/c/libcurl-errors.html' |
| Wrong or revoked API key: "check your key", and nothing is written | error, rights | test (test_authentication, test_json2_orm, test_access_control) | ✓ at start (server refuses: "Invalid apikey"); ✓ API 2026-12-16 iter 1 on 19: key deleted mid-session, the next call on a cached and an uncached model says "Odoo refused the API key ... Make a new one in Odoo under Preferences > Account Security"; ✓ iter 2 over HTTP: bad key stops start with the Preferences > Account Security sentence (plus traceback); a key with an emoji still says "HTTP header" and "ASCII"; README and SETUP.md still send people to Settings > Users > API Keys; ✓ verified iter 2: bad key at start is one line, no traceback; iter 3: bad key one line on 19; emoji key still 'HTTP header' / 'ASCII'; README and SETUP still say Settings > Users > API Keys |
| HTTP mode on a non-local address refuses to start without `ODOO_MCP_ALLOWED_HOSTS`; other Host or Origin refused | rights | test (test_http_rebinding) | ✓ API 2026-12-16: 0.0.0.0 refused to start, Host 421, Origin 403 |
| Copy the README's Claude Desktop config, it works first time | happy | hurried | ? |

## Read

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| "Show me unpaid invoices over 5,000 from Q4": search with a domain, sensible default fields | happy | test (test_search_smart_defaults, test_smart_fields) | ✓ |
| Fetch one record by id; a missing id says so | happy, error | test (test_tools_crud) | ✓ API Odoo 17 + 19; ✓ verified iter 2 on 19: record_update and message_post on id 999999 say "Record not found" |
| Grouped totals per month or product, computed in Odoo | happy | test (test_aggregate_records) | ✓ API; ✓ API 2026-12-16 iter 1 on 19: `group_by`, `filters`, `id` refused with "Did you mean 'groupby' / 'domain' / 'ids'? Nothing was done." (the sentence sits inside Pydantic's "1 validation error for ...Arguments" wrapper); a tool without arguments still takes `random_string`; ✓ API iter 2 over HTTP (state, amount_total:sum); iter 3: refusals still inside Pydantic's '1 validation error for ...Arguments ... [type=unknown_argument, input_value=...]' wrapper |
| Export many records as CSV, with relation paths | happy, edge | test (test_record_export) | ✓ |
| A large answer is cut and says how to get the rest | edge | test (test_tools_offload, test_performance) | ✓; ✗ API iter 2: records cut at 500 with `total`, but no size cap: ir.model.fields with fields __all__ is one 736 KB answer, 37 product templates 125 KB; no next-offset hint in record_search (record_export has has_more); limit 0 or -1 silently becomes 100; ✓ verified iter 2 on 19: same call 78 KB, 54 records, has_more, next_offset 54 and a one-line message; offset 54 continues, the last page of res.country says has_more false. Small answers now carry `next_offset: null, message: null`; ✓ iter 3 on 17 (XML-RPC) too; limit 0 and -1 still give 100 silently; SETUP.md and .env.example say default 10 / max 100, the code uses 100 / 500 (limit 1000 returned 251) |
| A field name that does not exist: the error names close matches | error | test (test_tool_failure_recovery) | ✓ API (emial: did you mean email?) |
| Discover models; a user without the ir.model right hears what an admin can grant | happy, rights | test (test_error_messages, #233) | ✓ |
| A user sees only what Odoo lets them see (ACLs, record rules) | rights | live (test_access_control) | ✓ API 2026-12-16 with a plain user's key on 17 and 19 (read, create, write refused by Odoo); live test skipped on 19; ✓ iter 3 on 19 over HTTP: limited key refused read on sale.order, create on res.partner, write on res.users, model_list names what an admin grants |
| Multi-company: reads and writes land in the right company | rights, edge | live (scripts/live_multi_company.sh, Odoo 18/19/20) | ✓ by hand 4.2.0, not in CI |

## Write

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Create, update, delete one record | happy | test (test_tools_crud, test_write_operations) | ✓ API Odoo 17 + 19; ✓ API iter 2 over HTTP (unicode name, id as string accepted); ✓ iter 3 on 19 and 17; two identical creates in parallel make two records (no guard, as in Odoo); a second parallel delete gets Odoo's raw 'MissingError ... (Record: res.partner(60,), User: 2)' |
| The same for many records at once | happy | test (test_bulk_operations) | ✓; ✓ API iter 2: records_create; records_delete with one missing id refuses and deletes nothing |
| Import twice with external ids: no duplicates | edge | test (test_import_records_context, test_load_records_rollback) | ✓ API: twice, one record (17 + 19); ✓ iter 3 on 19 and 17 |
| A value Odoo would silently drop (computed read-only, unknown field) is refused, nothing written | error | test (test_ignored_values) | ✓ API (unknown and computed field refused, nothing written); ✗ API iter 2 on 19: a many2one given a name ("Netherlands") or the `[id, name]` pair record_get returns reports success and clears the field (country_id 165 became false); create stores nothing; Odoo itself does this, no check here; ✓ verified iter 2 on 19: record_update and records_update refuse a name, "165", true, [165] and a list of tag names, nothing written; ids, [6,0,ids], [4,id] and false still save; a custom field added mid-session is written (fields list asked again), an unknown one refused; ✓ iter 3: same refusals on 17 (XML-RPC) |
| A business rule refusal ("no lines on the order") reaches the assistant in Odoo's own words | error | test (test_tool_error_mapping, ADR 0003) | ✓ API (confirm twice, delete a confirmed order, delete a used contact); note: Odoo 17 and 19 both confirm an order with no lines |
| Attach a file from a URL; private and metadata addresses refused, also when the name rebinds | happy, rights | test (test_safe_fetch, test_binary_field_set, test_detection_probes_ssrf) | ✓ API (169.254.169.254, 127.0.0.1, 2130706433 refused, iter 1 on 19); ✓ test: connection pinned to the checked address; a missing record is refused before the download (fixed in verification: the existence read asked only `id`, which Odoo answers for a missing record too); ✓ iter 3 on 19 and 17 (169.254.169.254, 127.0.0.1, 10.0.0.1); a field that is not binary is refused; ✗ a name that does not resolve (example.invalid) is called 'a private or internal address' |
| Post a note or send a message on a record, with cc | happy, edge | test (test_post_message*) | ✓; iter 2: cc as a list is refused with Pydantic's raw "1 validation error" text; iter 3: note and cc as a comma string work; cc as a list still answers with Pydantic's raw text and an errors.pydantic.dev link |
| Delete and overwrite are marked destructive so the client asks first | rights | test (test_tool_annotations pins every tool's hints) | ✓ test; message_post stays destructive (it sends mail) |

## Act

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Run a standard Odoo action (confirm order, validate delivery) | happy | test (test_execute_method) | ✓ API (confirm, private method refused); ✓ API 2026-12-16 iter 1: `id` instead of `ids` is refused, nothing written (test_strict_args); ✓ API iter 2: two parallel action_confirm on one order: one succeeds, the other gets Odoo's "not in a state requiring confirmation"; posting an invoice twice gets "must be in draft"; ✓ iter 3: two parallel action_confirm, one wins, the other gets Odoo's sentence |
| An action that opens a wizard asks the follow-up question and finishes on the answer | happy, edge | test (test_wizards, test_execute_method_input_required) | ✓; ✓ API iter 2: payment_register returns the decision fields, decision amount 50 registers a partial payment; ✗ the same call twice pays twice (115 to 15), nothing warns; a bad amount answers with Pydantic's raw text; the hint names method_execute when payment_register was called; ✓ verified iter 2 on 19: each payment says what is left (740, 735, 730), 'lots' is one line, the hint says "Call this tool again"; ✗ an amount far above the open amount (99,999,999 on 730) is registered and only says "Left to pay: 0.0" (evidence iter2v/pay.out); ✗ iter 3 still: 1,000,000 on an invoice with 19,681.25 open is registered as one payment of 1,000,000, the answer only says 'Left to pay: 0.0'; two parallel payments of 10 both register (46240, then 46230), each answer shows the new open amount |
| Register a payment through the in-chat form | happy, UI | test (test_register_payment_app); Playwright | ✓ test, ? UI never seen in a real client |
| The form in dark mode, on a phone width | UI | Playwright | ? |
| Skills: "how do I set up my sync" finds the right skill | happy | test (test_skill_*) | ✓ API (connector-pro found); ✓ iter 3 over HTTP |

## Upgrade and hosted seam

| Flow | Kinds | How proven | Status |
|---|---|---|---|
| Old tool names keep working after the rename | upgrade | test (test_tool_names) | ✓ |
| The version the server reports matches the package | upgrade | test (test_version_consistency) | ✓ |
| The hosted service (admin repo) builds on this package without changes on its side | upgrade | test (test_admin_contract) + admin's own suite at its pin | ✓ test: every name admin imports (grep of admin 2026-12-16), the hooks it overrides and the logger names it quiets; ✓ iter 2 verification: admin's unit suite (6726 passed, vault and e2e left out) run against this branch via PYTHONPATH; admin's real TrackingConnection forwards `transport_owner` and `forget_fields`, two proxies share one lock |
| One JSON/2 connection shared by many threads stays one handle | edge | test (test_json2_curl_handles) | ✓ |
