#!/usr/bin/env bash
# Run all tests in Docker.
#   scripts/test.sh          unit tests, then HA contract tests
#   scripts/test.sh unit     unit tests only
#   scripts/test.sh ha       HA contract tests only
# Arguments after the first one go to pytest.
set -euo pipefail
cd "$(dirname "$0")/.."
which="${1:-all}"; shift || true
if [[ "$which" == all || "$which" == unit ]]; then
  docker build -q -t skutt-kiln-mqtt-test -f tests/Dockerfile . >/dev/null
  docker run --rm -v "$PWD":/src -w /src skutt-kiln-mqtt-test \
    python -m pytest -p no:cacheprovider -q --ignore=tests/ha "$@"
fi
if [[ "$which" == all || "$which" == ha ]]; then
  docker build -q -t skutt-kiln-mqtt-ha-test -f tests/ha/Dockerfile . >/dev/null
  docker run --rm -v "$PWD":/src -w /src skutt-kiln-mqtt-ha-test \
    python -m pytest -p no:cacheprovider -q tests/ha "$@"
fi
