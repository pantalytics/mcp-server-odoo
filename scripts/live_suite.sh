#!/usr/bin/env bash
# The live test suite against a real Odoo in Docker, from nothing.
#
#   scripts/live_suite.sh 19.0            # Odoo 19, JSON/2
#   scripts/live_suite.sh 17.0            # Odoo 17, XML-RPC
#   scripts/live_suite.sh 19.0 -k search  # extra arguments go to pytest
#
# Starts PostgreSQL and odoo:<series> in containers, makes a database with
# demo data and an API key for admin, runs the whole suite (the tests marked
# integration included) against it, and removes the containers again. Fails
# on any failure and on any skip that is not on the expected list below: a
# live test that skips is a test that proved nothing, and in a run whose only
# purpose is the live tests that must be loud.
#
# Not in CI (a CI runner minute per Odoo series costs money); run it before a
# release and after a change to a connection class. Docker is the only
# requirement. Settings, all optional:
#   LIVE_PREFIX   container name prefix      (default spmcp-live)
#   LIVE_PORT     host port for Odoo         (default 8269)
#   ODOO_IMAGE    image                      (default odoo:<series>)
#   PG_IMAGE      PostgreSQL image           (default postgres:16)
#   LIVE_KEEP=1   leave the containers running afterwards
set -euo pipefail

SERIES="${1:?usage: scripts/live_suite.sh <series, e.g. 19.0 or 17.0> [pytest args]}"
shift
MAJOR="${SERIES%%.*}"
PREFIX="${LIVE_PREFIX:-spmcp-live}"
PORT="${LIVE_PORT:-8269}"
ODOO_IMAGE="${ODOO_IMAGE:-odoo:$SERIES}"
PG_IMAGE="${PG_IMAGE:-postgres:16}"
NET="$PREFIX-net"
PG="$PREFIX-pg"
ODOO="$PREFIX-odoo$MAJOR"
DB="live$MAJOR"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PYTHON" ] || PYTHON=python3
WORK="$(mktemp -d)"

cleanup() {
  if [ "${LIVE_KEEP:-}" != "1" ]; then
    docker rm -f -v "$ODOO" "$PG" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

say() { printf '== %s\n' "$*"; }

say "Odoo $SERIES ($ODOO_IMAGE) on 127.0.0.1:$PORT"
docker rm -f -v "$ODOO" "$PG" >/dev/null 2>&1 || true
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
docker run -d --name "$PG" --network "$NET" -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo \
  -e POSTGRES_DB=postgres "$PG_IMAGE" >/dev/null
for _ in $(seq 60); do docker exec "$PG" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done

odoo_run() {
  docker run --rm -i --network "$NET" -e HOST="$PG" -e USER=odoo -e PASSWORD=odoo "$ODOO_IMAGE" "$@"
}

# Odoo 19 loads no demo data unless asked; 18 and older load it unless told not to.
DEMO=()
[ "$MAJOR" -ge 19 ] && DEMO=(--with-demo)
say "installing a database with demo data (a few minutes)"
odoo_run odoo -d "$DB" -i contacts,sale_management,crm,account "${DEMO[@]}" \
  --stop-after-init --log-level=warn >"$WORK/install.log" 2>&1 || {
  tail -40 "$WORK/install.log"; exit 1; }

# The key's scope: Odoo 14-19 accept a global key (scope NULL, what their
# Preferences screen makes) for RPC; Odoo 20 dropped that and only takes a key
# of scope 'rpc', which is what its Preferences screen makes.
SCOPE=None
[ "$MAJOR" -ge 20 ] && SCOPE='"rpc"'
cat >"$WORK/setup.py" <<PY
import datetime
admin = env.ref("base.user_admin")
admin.password = "admin"
keys = env["res.users.apikeys"].with_user(admin)
try:  # Odoo 18+ takes an expiry date
    key = keys._generate($SCOPE, "live suite", datetime.datetime.now() + datetime.timedelta(days=1))
except TypeError:  # Odoo 14-17 do not
    key = keys._generate($SCOPE, "live suite")
env.cr.commit()
print("KEY", key)
PY
KEY="$(odoo_run odoo shell -d "$DB" --no-http --log-level=error <"$WORK/setup.py" | awk '/^KEY /{print $2}')"
[ -n "$KEY" ] || { echo "no API key was made"; exit 1; }

docker run -d --name "$ODOO" --network "$NET" -p "127.0.0.1:$PORT:8069" -e HOST="$PG" \
  -e USER=odoo -e PASSWORD=odoo "$ODOO_IMAGE" odoo -d "$DB" --db-filter="^$DB\$" >/dev/null
for _ in $(seq 90); do curl -sf "http://127.0.0.1:$PORT/web/login" >/dev/null && break; sleep 2; done
curl -sf "http://127.0.0.1:$PORT/web/login" >/dev/null || { docker logs --tail 40 "$ODOO"; exit 1; }

say "pytest against Odoo $SERIES"
set +e
(
  cd "$ROOT"
  env ODOO_URL="http://127.0.0.1:$PORT" ODOO_DB="$DB" ODOO_API_KEY="$KEY" \
    ODOO_USER=admin ODOO_PASSWORD=admin ODOO_MCP_LOG_LEVEL=WARNING RUN_MCP_TESTS=1 \
    "$PYTHON" -m pytest tests -q -p no:cacheprovider -rs "$@"
) | tee "$WORK/pytest.log"
STATUS=${PIPESTATUS[0]}
set -e

# Skips that are right for this series. Anything else is a live test that
# did not run, and fails the run. tests/test_companies_live.py changes the
# companies of the database it runs on and has its own script
# (scripts/live_multi_company.sh, Odoo 18 to 20).
if [ "$MAJOR" -ge 19 ]; then
  TRANSPORT='requires XML-RPC/MCP module'
else
  TRANSPORT='requires JSON/2 API'
fi
UNEXPECTED="$(grep '^SKIPPED' "$WORK/pytest.log" \
  | grep -v -e "$TRANSPORT" -e 'run scripts/live_multi_company.sh' || true)"
if [ -n "$UNEXPECTED" ]; then
  say "unexpected skips:"
  printf '%s\n' "$UNEXPECTED"
  [ "$STATUS" -eq 0 ] && STATUS=1
fi
[ "$STATUS" -eq 0 ] && say "Odoo $SERIES: live suite green" || say "Odoo $SERIES: live suite FAILED"
exit "$STATUS"
