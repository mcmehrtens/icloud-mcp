#!/usr/bin/env bash
# Start a built image the way the NAS does (read-only, no capabilities) and check that it
# works: its own health check passes, a request without the token is refused, and one with
# the token lists the tools. No iCloud account is needed. The tests alone can't show this,
# because they run outside the image.
#
#   scripts/smoke-image.sh <image>
set -euo pipefail

image="${1:?usage: $0 <image>}"
token="smoke-test-token-that-is-long-enough"

name="$(docker run -d --platform linux/amd64 --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges:true --user 3004:3004 -e MCP_AUTH_TOKEN="$token" "$image")"
trap 'docker rm -f "$name" >/dev/null' EXIT

fail() { echo "FAIL: $*" >&2; docker logs "$name" >&2 || true; exit 1; }

health=starting
for _ in $(seq 60); do
  health="$(docker inspect -f '{{if .State.Running}}{{.State.Health.Status}}{{else}}exited{{end}}' "$name")"
  [ "$health" = starting ] || break
  sleep 2
done
[ "$health" = healthy ] || fail "container is $health"

docker exec -i -e TOKEN="$token" "$name" python - <<'PY' || fail "the MCP endpoint doesn't work"
import json
import os
import urllib.error
import urllib.request


def list_tools(headers):
    request = urllib.request.Request(
        "http://127.0.0.1:8000/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"} | headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


status, body = list_tools({})
if status != 401:
    raise SystemExit(f"no token: HTTP {status}, want 401: {body[:300]}")
status, body = list_tools({"Authorization": f"Bearer {os.environ['TOKEN']}"})
if status != 200 or "calendar_list_events" not in body:
    raise SystemExit(f"tools/list: HTTP {status}: {body[:300]}")
print("image works: healthy, token required, tools listed")
PY
