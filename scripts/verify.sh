#!/usr/bin/env bash
# The gates CI enforces, run exactly as CI runs them. CI's `test` job calls this
# script, and the pre-push hook calls it with --image, so a push that passes
# locally passes remotely.
#
#   scripts/verify.sh           lint, tests, workflow audits
#   scripts/verify.sh --image   ...and build the container image and try it (CI's `image` job)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

# renovate: datasource=docker depName=rhysd/actionlint
ACTIONLINT_IMAGE="rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667"

build_image=false
case "${1:-}" in
  "") ;;
  --image) build_image=true ;;
  *) echo "usage: $0 [--image]" >&2; exit 2 ;;
esac

step() { printf '\n==> %s\n' "$*"; }

# Test on the Python that the image ships, so a PR that bumps it is tested on the new one.
python_version="$(sed -n 's#^FROM docker.io/library/python:\([0-9.]*\)-slim@.* AS build$#\1#p' Dockerfile)"

step "uv sync --locked (Python ${python_version:?not found in Dockerfile})"
uv sync --locked --python "$python_version" --quiet

step "ruff check"
uv run --locked ruff check .

step "pytest"
uv run --locked pytest -q

# CI passes a read-only GH_TOKEN, which turns on zizmor's online checks: above all, that
# each pinned SHA really belongs to the action's repo and not to a fork of it, and that no
# action has a published vulnerability (Dependabot doesn't alert on SHA-pinned actions).
# Local runs stay offline, so your own GitHub token isn't handed to a tool.
step "zizmor (workflow security)"
if [ -n "${GITHUB_ACTIONS:-}" ]; then
  uv run --locked zizmor --format=github .github/workflows
else
  uv run --locked zizmor --offline .github/workflows
fi

step "actionlint"
docker run --rm -v "$PWD:/repo:ro" -w /repo "$ACTIONLINT_IMAGE" -color=false

# With the image that the renovate workflow runs, so with the version that will read it. Not
# --strict: that also fails when Renovate would just write an option differently, and so
# could block the update of Renovate itself.
step "renovate.json is valid"
renovate_image="$(sed -n 's/^ *renovate-image: //p' .github/workflows/renovate.yaml)"
docker run --rm -v "$PWD:/repo:ro" -w /repo --entrypoint renovate-config-validator \
  "${renovate_image:?not found in renovate.yaml}"

if "$build_image"; then
  step "docker build"
  docker build --quiet --platform linux/amd64 -t icloud-mcp:verify . >/dev/null
  step "the image works"
  scripts/smoke-image.sh icloud-mcp:verify
fi

printf '\nAll checks passed.\n'
