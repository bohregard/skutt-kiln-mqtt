#!/usr/bin/env bash
# Run all tests in Docker.
#   scripts/test.sh          unit tests (with a temporary Mosquitto), then HA contract tests
#   scripts/test.sh unit     unit tests and broker tests only
#   scripts/test.sh ha       HA contract tests only
# Arguments after the first one go to pytest.
set -euo pipefail
cd "$(dirname "$0")/.."
which="${1:-all}"; shift || true
NET=skutt-kiln-mqtt-test-net
BROKER=skutt-kiln-mqtt-test-broker

cleanup() {
  docker rm -f "$BROKER" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}

if [[ "$which" == all || "$which" == unit ]]; then
  trap cleanup EXIT
  cleanup
  docker network create "$NET" >/dev/null
  docker run -d --name "$BROKER" --network "$NET" eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf >/dev/null
  docker build -q -t skutt-kiln-mqtt-test -f tests/Dockerfile . >/dev/null
  docker run --rm --network "$NET" -e MQTT_TEST_HOST="$BROKER" -v "$PWD":/src -w /src skutt-kiln-mqtt-test \
    python -m pytest -p no:cacheprovider -q --ignore=tests/ha "$@"
fi
if [[ "$which" == all || "$which" == ha ]]; then
  docker build -q -t skutt-kiln-mqtt-ha-test -f tests/ha/Dockerfile . >/dev/null
  docker run --rm -v "$PWD":/src -w /src skutt-kiln-mqtt-ha-test \
    python -m pytest -p no:cacheprovider -q tests/ha "$@"
fi
