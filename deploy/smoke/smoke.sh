#!/usr/bin/env bash
# Smoke test for a deployed stack. Run it on the Docker host, from the repo root.
#
#   CHAT_URL=https://chat.example.com ./deploy/smoke/smoke.sh
#   CHAT_URL=https://chat.example.com BOT_ID=b_xxxx ALLOWED_ORIGIN=https://host.example.com \
#     COMPOSE_FILES="deploy/compose.yaml deploy/compose.build.yaml" ./deploy/smoke/smoke.sh
#
# Settings (environment, or positional: CHAT_URL DASHBOARD_URL BOT_ID):
#   CHAT_URL        public chat origin, no trailing slash (required)
#   DASHBOARD_URL   dashboard on the host         (default http://127.0.0.1:8090)
#   BOT_ID          public id of a bot; enables the embed checks (optional)
#   ALLOWED_ORIGIN  an origin in that bot's allowed list; used as the Referer
#                   for the embed check (set it together with BOT_ID)
#   COMPOSE_FILES   space separated compose files   (default deploy/compose.yaml)
#   COMPOSE_PROJECT compose project name            (default scb)
#   ENV_FILE        env file compose needs to read the stack (optional; compose
#                   refuses to run without the required variables, so point it
#                   at the file you deployed with, e.g. deploy/.env)
#
# It needs no secrets and changes nothing. Exit code is 0 only if every check passed.

set -euo pipefail

CHAT_URL="${1:-${CHAT_URL:-}}"
DASHBOARD_URL="${2:-${DASHBOARD_URL:-http://127.0.0.1:8090}}"
BOT_ID="${3:-${BOT_ID:-}}"
ALLOWED_ORIGIN="${ALLOWED_ORIGIN:-}"
COMPOSE_FILES="${COMPOSE_FILES:-deploy/compose.yaml}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-scb}"

if [[ -z "$CHAT_URL" ]]; then
  echo "CHAT_URL is required, for example https://chat.example.com" >&2
  exit 2
fi
CHAT_URL="${CHAT_URL%/}"
DASHBOARD_URL="${DASHBOARD_URL%/}"

for tool in docker curl python3; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done

COMPOSE=(docker compose -p "$COMPOSE_PROJECT")
[[ -n "${ENV_FILE:-}" ]] && COMPOSE+=(--env-file "$ENV_FILE")
for f in $COMPOSE_FILES; do COMPOSE+=(-f "$f"); done

PASSED=0
FAILED=0
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

pass() { PASSED=$((PASSED + 1)); printf 'PASS  %s\n' "$1"; }
fail() { FAILED=$((FAILED + 1)); printf 'FAIL  %s\n' "$1"; }
section() { printf '\n== %s ==\n' "$1"; }

# check "description" command...  -> PASS when the command exits 0.
check() {
  local label="$1"
  shift
  if "$@" >/dev/null 2>&1; then pass "$label"; else fail "$label"; fi
}

# fetch NAME [curl args...]: saves headers to $WORK/NAME.h, body to $WORK/NAME.b,
# and prints the status code (000 when the connection itself failed).
fetch() {
  local name="$1"
  shift
  : >"$WORK/$name.h"
  : >"$WORK/$name.b"
  curl -sS -o "$WORK/$name.b" -D "$WORK/$name.h" -w '%{http_code}' \
    --connect-timeout 5 --max-time 20 "$@" 2>/dev/null || true
}

# header NAME HEADER: value of a response header (case-insensitive), empty if absent.
header() {
  { grep -i "^$2:" "$WORK/$1.h" || true; } | tail -n1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//'
}

has_header() { [[ -n "$(header "$1" "$2")" ]]; }

# ---------------------------------------------------------------- containers
section "Containers"

SERVICES_JSON="$WORK/ps.json"
if ! "${COMPOSE[@]}" ps --all --format json >"$SERVICES_JSON" 2>"$WORK/ps.err"; then
  fail "docker compose ps ($(head -n1 "$WORK/ps.err"))"
else
  # Prints one "service|state|health|exit|published_ports|published_targets"
  # line per container (targets are the container ports behind them).
  # Handles both output styles of compose (one JSON per line, or one array).
  python3 -I - "$SERVICES_JSON" >"$WORK/services.txt" <<'PY'
import json, sys
raw = open(sys.argv[1]).read().strip()
if raw.startswith("["):
    rows = json.loads(raw)
else:
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
for r in rows:
    published = ",".join(
        str(p.get("PublishedPort"))
        for p in (r.get("Publishers") or [])
        if p.get("PublishedPort")
    )
    targets = ",".join(
        str(p.get("TargetPort"))
        for p in (r.get("Publishers") or [])
        if p.get("PublishedPort")
    )
    print("|".join([
        r.get("Service", ""), r.get("State", ""), r.get("Health", ""),
        str(r.get("ExitCode", "")), published, targets,
    ]))
PY

  # Migrations run inside api-admin, so every service is long-running.
  EXPECTED="postgres redis api-public api-admin worker dashboard cloudflared console-tunnel"
  for svc in $EXPECTED; do
    line="$(grep "^$svc|" "$WORK/services.txt" || true)"
    if [[ -z "$line" ]]; then
      fail "$svc: container not found"
      continue
    fi
    IFS='|' read -r _ state health code _ <<<"$line"
    if [[ "$svc" == "cloudflared" || "$svc" == "console-tunnel" ]]; then
      # Neither tunnel has a container healthcheck, so running is the best signal.
      # console-tunnel idles while remote access is off; its connector state is
      # on the dashboard's Access and security page.
      if [[ "$state" == "running" ]]; then pass "$svc running"; else fail "$svc: state=$state"; fi
    else
      if [[ "$state" == "running" && "$health" == "healthy" ]]; then
        pass "$svc healthy"
      else
        fail "$svc: state=$state health=${health:-none} exit=$code"
      fi
    fi
  done

  # A leftover one-shot container (like the old migrate service) makes compose
  # managers report the stack as unhealthy.
  exited="$(awk -F'|' '$2 == "exited" {print $1}' "$WORK/services.txt" | tr '\n' ' ')"
  if [[ -z "$exited" ]]; then pass "no exited containers in the stack"; else fail "exited containers: $exited"; fi

  # Only the dashboard (DASHBOARD_PORT) and api-public (PUBLIC_API_PORT) publish
  # host ports.
  for svc in postgres redis; do
    ports="$(grep "^$svc|" "$WORK/services.txt" | cut -d'|' -f5 || true)"
    if [[ -z "$ports" ]]; then pass "$svc publishes no host port"; else fail "$svc publishes host port(s): $ports"; fi
  done
  for svc in api-admin worker cloudflared console-tunnel; do
    ports="$(grep "^$svc|" "$WORK/services.txt" | cut -d'|' -f5 || true)"
    if [[ -n "$ports" ]]; then fail "$svc publishes host port(s): $ports (it should not)"; fi
  done
fi

# The console listener (8088) is for the console tunnel only, never the host.
dash_targets="$(grep "^dashboard|" "$WORK/services.txt" 2>/dev/null | cut -d'|' -f6 || true)"
if [[ ",$dash_targets," == *",8088,"* ]]; then fail "dashboard publishes the console port 8088"; else pass "dashboard does not publish the console port 8088"; fi

# Both tunnel targets must answer on the shared compose network: the chat
# tunnel's service is http://api-public:8080, the console tunnel's is
# http://dashboard:8088. Probed from console-tunnel (api image, has Python);
# any HTTP status counts, only a failed connection fails.
NET_PROBE='import sys, urllib.request, urllib.error
try:
    urllib.request.urlopen(sys.argv[1], timeout=5)
except urllib.error.HTTPError:
    pass'
check "api-public:8080 reachable on the compose network" "${COMPOSE[@]}" exec -T console-tunnel python -c "$NET_PROBE" http://api-public:8080/loader.js
check "dashboard:8088 reachable on the compose network" "${COMPOSE[@]}" exec -T console-tunnel python -c "$NET_PROBE" http://dashboard:8088/

check "scb-worker healthcheck inside worker" "${COMPOSE[@]}" exec -T worker scb-worker healthcheck
check "scb-api healthcheck inside api-public (8080)" "${COMPOSE[@]}" exec -T api-public scb-api healthcheck --port 8080
check "scb-api healthcheck inside api-admin (8081)" "${COMPOSE[@]}" exec -T api-admin scb-api healthcheck --port 8081
check "api-admin ran the migrations" bash -c "$(printf '%q ' "${COMPOSE[@]}") logs api-admin | grep -q 'database is up to date'"
check "api-admin dropped root (serving process is uid 10001)" "${COMPOSE[@]}" exec -T api-admin sh -c 'grep -Eq "^Uid:[[:space:]]+10001[[:space:]]" /proc/1/status'
# shellcheck disable=SC2016  # the $(...) runs inside the container, not here
check "media folder is owned by 10001 inside api-public" "${COMPOSE[@]}" exec -T api-public sh -c 'test "$(stat -c %u:%g /data/media)" = 10001:10001'

# Belt and braces: nothing listens on the database or cache ports on a non-loopback address.
if command -v ss >/dev/null; then
  exposed="$(ss -ltnH 2>/dev/null | awk '{print $4}' | grep -E ':(5432|6379)$' | grep -vE '^(127\.0\.0\.1|\[::1\]):' || true)"
  if [[ -z "$exposed" ]]; then pass "no listener on 5432/6379 outside loopback"; else fail "listener on database/cache port: $exposed"; fi
fi

# --------------------------------------------------------------- public API
section "Public API ($CHAT_URL)"

code="$(fetch loader "$CHAT_URL/loader.js")"
if [[ "$code" == "200" ]]; then pass "/loader.js returns 200"; else fail "/loader.js returned $code"; fi
if header loader content-type | grep -qiE 'javascript'; then pass "/loader.js has a JavaScript content type"; else fail "/loader.js content type is '$(header loader content-type)'"; fi

code="$(fetch unknown "$CHAT_URL/definitely-not-a-route")"
if [[ "$code" == "404" && ! -s "$WORK/unknown.b" ]]; then pass "unknown path: 404 with empty body"; else fail "unknown path: $code, $(wc -c <"$WORK/unknown.b") body bytes"; fi

for path in /docs /openapi.json /redoc /healthz /api/v1/auth/me; do
  code="$(fetch hidden "$CHAT_URL$path")"
  if [[ "$code" == "404" ]]; then pass "$path returns 404 through the tunnel"; else fail "$path returned $code (want 404)"; fi
done

fetch sec "$CHAT_URL/loader.js" >/dev/null
for h in strict-transport-security x-content-type-options referrer-policy; do
  if has_header sec "$h"; then pass "header present: $h"; else fail "header missing: $h"; fi
done
if header sec x-content-type-options | grep -qi nosniff; then pass "X-Content-Type-Options is nosniff"; else fail "X-Content-Type-Options is not nosniff"; fi

code="$(fetch cors "$CHAT_URL/loader.js" -H "Origin: https://evil.example")"
if [[ "$code" == "000" ]]; then fail "CORS check: no response from $CHAT_URL"
elif grep -qi '^access-control-' "$WORK/cors.h"; then fail "CORS headers present on a cross-origin request"; else pass "no CORS headers on a cross-origin request"; fi
code="$(fetch preflight -X OPTIONS "$CHAT_URL/v1/chat" -H "Origin: https://evil.example" -H "Access-Control-Request-Method: POST")"
if [[ "$code" == "000" ]]; then fail "CORS preflight check: no response"
elif grep -qi '^access-control-' "$WORK/preflight.h"; then fail "CORS headers present on a preflight"; else pass "no CORS headers on a preflight ($code)"; fi

# ------------------------------------------------------------------- embed
section "Embed page"
if [[ -z "$BOT_ID" ]]; then
  echo "SKIP  BOT_ID not set, embed checks skipped"
else
  UNAVAILABLE_TEXT="Chat is unavailable right now."

  code="$(fetch embed_top "$CHAT_URL/embed/$BOT_ID")"
  if [[ "$code" == "200" ]] && grep -q "$UNAVAILABLE_TEXT" "$WORK/embed_top.b"; then
    pass "embed opened as a top-level page shows the unavailable page"
  else
    fail "embed without Sec-Fetch-Dest: iframe gave $code and not the unavailable page"
  fi

  if [[ -z "$ALLOWED_ORIGIN" ]]; then
    fail "ALLOWED_ORIGIN not set, cannot test the allowed-parent embed (set it to one of the bot's allowed origins)"
  else
    ALLOWED_ORIGIN="${ALLOWED_ORIGIN%/}"
    code="$(fetch embed_ok "$CHAT_URL/embed/$BOT_ID" -H "Sec-Fetch-Dest: iframe" -H "Referer: $ALLOWED_ORIGIN/")"
    csp="$(header embed_ok content-security-policy)"
    if [[ "$code" == "200" ]] && grep -q 'scb-config' "$WORK/embed_ok.b"; then
      pass "embed with iframe + allowed Referer returns 200 with the widget config"
    else
      fail "embed with iframe + allowed Referer gave $code (is $ALLOWED_ORIGIN in the bot's allowed origins?)"
    fi
    if grep -q 'frame-ancestors' <<<"$csp" && ! grep -q 'frame-ancestors \*' <<<"$csp"; then
      pass "embed CSP carries a restricted frame-ancestors"
    else
      fail "embed CSP frame-ancestors missing or open: $csp"
    fi
  fi

  code="$(fetch embed_bad "$CHAT_URL/embed/$BOT_ID" -H "Sec-Fetch-Dest: iframe" -H "Referer: https://not-allowed.invalid/")"
  if [[ "$code" == "200" ]] && grep -q "$UNAVAILABLE_TEXT" "$WORK/embed_bad.b"; then
    pass "embed with a foreign Referer shows the unavailable page"
  else
    fail "embed with a foreign Referer gave $code and not the unavailable page"
  fi
fi

# --------------------------------------------------------------- dashboard
section "Dashboard ($DASHBOARD_URL)"

code="$(fetch dash_health "$DASHBOARD_URL/healthz")"
if [[ "$code" == "200" ]]; then pass "dashboard /healthz returns 200"; else fail "dashboard /healthz returned $code"; fi

code="$(fetch dash_api "$DASHBOARD_URL/api/v1/auth/me")"
if [[ "$code" == "401" ]]; then pass "admin API without a session returns 401"; else fail "admin API without a session returned $code (want 401)"; fi
code="$(fetch dash_bots "$DASHBOARD_URL/api/v1/bots")"
if [[ "$code" == "401" ]]; then pass "/api/v1/bots without a session returns 401"; else fail "/api/v1/bots without a session returned $code (want 401)"; fi

# The dashboard port must not answer on the tunnel hostname, and the chat
# hostname must not serve dashboard or admin paths.
chat_host="${CHAT_URL#*://}"
chat_host="${chat_host%%/*}"
chat_host="${chat_host%%:*}"
dash_port="${DASHBOARD_URL##*:}"
dash_port="${dash_port%%/*}"
if [[ "$dash_port" =~ ^[0-9]+$ ]]; then
  code="$(fetch tunnel_port "http://$chat_host:$dash_port/healthz" --max-time 8)"
  if [[ "$code" == "000" || "$code" == "404" || "$code" == "403" ]]; then
    pass "dashboard port $dash_port is not reachable on $chat_host"
  else
    fail "dashboard port answered on $chat_host:$dash_port with $code"
  fi
fi
code="$(fetch tunnel_dash "$CHAT_URL/api/v1/bots")"
if [[ "$code" == "404" ]]; then pass "admin API paths are not served on the chat hostname"; else fail "chat hostname answered /api/v1/bots with $code (want 404)"; fi

# ------------------------------------------------------------------ result
section "Result"
printf '%d passed, %d failed\n' "$PASSED" "$FAILED"
if (( FAILED > 0 )); then
  echo "SMOKE TEST FAILED"
  exit 1
fi
echo "SMOKE TEST PASSED"
