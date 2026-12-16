#!/bin/bash
# Copyright 2026 Northern.tech AS
#
#    Licensed under the Apache License, Version 2.0 (the "License");
#    you may not use this file except in compliance with the License.
#    You may obtain a copy of the License at
#
#        http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS,
#    WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#    See the License for the specific language governing permissions and
#    limitations under the License.

# Runs the integration tests against a local Mender Server (docker.mender.io)
# started with the docker compose files from a mender-testkit.

set -euo pipefail

THIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

MENDER_HOST="docker.mender.io"
# Empty means use the docker compsoe files shipped in mender-testkit
MENDER_SERVER_DIR="${MENDER_SERVER_DIR:-}"
# Not a temporary directory: the containers bind mount files from it, also
# after this script exits when --keep is given
COMPOSE_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/mender-mcu-integration/mender-server"
MENDER_USERNAME="${MENDER_USERNAME:-admin@docker.mender.io}"
MENDER_PASSWORD="${MENDER_PASSWORD:-password123}"
DEVICE_DNS_SERVER="${DEVICE_DNS_SERVER:-192.0.2.2:15353}"
ENTERPRISE=false
KEEP=false
READY_TIMEOUT=300

usage() {
  cat <<EOF
Usage: $(basename "$0") [options] [-- pytest arguments]

Start a local Mender Server with docker compose, create a user and run the
integration tests against https://${MENDER_HOST}.

Options:
  -s, --server-dir DIR   mender-server checkout to start the server from
                         (default: the files in mender-testkit, or \$MENDER_SERVER_DIR)
  -e, --enterprise       Run Mender Server Enterprise (needs registry.mender.io access)
  -u, --user USER        Username to create and log in with (default: ${MENDER_USERNAME})
  -p, --password PASS    Password for the user (default: ${MENDER_PASSWORD})
  -k, --keep             Leave the server running after the tests
  -h, --help             Show this help

Everything after "--" is passed to pytest, e.g.:
  $(basename "$0") -- -k test_state_machine -s
EOF
}

log() {
  echo "==> $*" >&2
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
  -s | --server-dir)
    MENDER_SERVER_DIR="$2"
    shift 2
    ;;
  -e | --enterprise)
    ENTERPRISE=true
    shift
    ;;
  -u | --user)
    MENDER_USERNAME="$2"
    shift 2
    ;;
  -p | --password)
    MENDER_PASSWORD="$2"
    shift 2
    ;;
  -k | --keep)
    KEEP=true
    shift
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  --)
    shift
    break
    ;;
  *)
    usage >&2
    die "Unknown option: $1"
    ;;
  esac
done
PYTEST_ARGS=("$@")

# --- Phase 1: Check prerequisites ---

if [[ -z "$MENDER_SERVER_DIR" ]]; then
  python3 -c 'import sys; from mender_testkit.compose import compose_dir; compose_dir(sys.argv[1])' \
    "$COMPOSE_CACHE_DIR" ||
    die "Could not get the compose files; run 'pip install -r requirements.txt'"
  MENDER_SERVER_DIR="$COMPOSE_CACHE_DIR"
fi

[[ -f "$MENDER_SERVER_DIR/docker-compose.yml" ]] ||
  die "No docker-compose.yml in $MENDER_SERVER_DIR"
MENDER_SERVER_DIR="$(cd "$MENDER_SERVER_DIR" && pwd)"

for cmd in docker curl openssl pytest west; do
  command -v "$cmd" >/dev/null || die "'$cmd' is required but not installed"
done

# pytest talks to the server from this machine, so the name must resolve here
getent hosts "$MENDER_HOST" >/dev/null ||
  die "$MENDER_HOST does not resolve; add '127.0.0.1 $MENDER_HOST' to /etc/hosts"

# The native_sim device has its own network stack on the zeth interface, and
# needs net-setup.sh and dnsmasq to reach and resolve the server. See the
# top-level README, "Using on-premise demo Mender Server".
ip link show zeth >/dev/null 2>&1 ||
  die "Network interface zeth not found; run net-setup.sh first (see README.md)"
pgrep -x dnsmasq >/dev/null ||
  die "dnsmasq is not running; the device needs it to resolve $MENDER_HOST (see README.md)"

# --- Phase 2: Start the server ---

compose() {
  (cd "$MENDER_SERVER_DIR" && docker compose "$@")
}

if $ENTERPRISE; then
  export COMPOSE_FILE="docker-compose.yml:compose/docker-compose.enterprise.yml"
fi

WORK_DIR="$(mktemp -d)"
STARTED_SERVER=false

cleanup() {
  rm -rf "$WORK_DIR"
  if $STARTED_SERVER && ! $KEEP; then
    log "Stopping Mender Server"
    compose down -v || true
  fi
}
trap cleanup EXIT

if [[ -n "$(compose ps -q useradm 2>/dev/null)" ]]; then
  # Never tear down a server we did not start ourselves
  log "Mender Server is already running, reusing it"
else
  log "Starting Mender Server in $MENDER_SERVER_DIR"
  STARTED_SERVER=true
  compose up -d
fi

# --- Phase 3: Wait until the server is ready ---

LOGIN_URL="https://${MENDER_HOST}/api/management/v1/useradm/auth/login"

login_status() {
  curl -sk -o /dev/null -w '%{http_code}' -X POST "$@" "$LOGIN_URL" || true
}

log "Waiting for $MENDER_HOST to be ready"
deadline=$((SECONDS + READY_TIMEOUT))
# Login without credentials returns 401 once useradm is up behind the gateway
until [[ "$(login_status)" == "401" ]]; do
  ((SECONDS < deadline)) || die "$MENDER_HOST was not ready after ${READY_TIMEOUT}s"
  sleep 5
done

# --- Phase 4: Create the user ---

if [[ "$(login_status -u "$MENDER_USERNAME:$MENDER_PASSWORD")" == "200" ]]; then
  log "User $MENDER_USERNAME already exists"
elif $ENTERPRISE; then
  log "Creating organization and user $MENDER_USERNAME"
  # mender-mcu devices are of the "micro" tier, which is limited to 0 by default
  compose exec -T tenantadm tenantadm create-org \
    --name "integration-tests" \
    --micro-device-limit 100 \
    --username "$MENDER_USERNAME" \
    --password "$MENDER_PASSWORD" >/dev/null
else
  log "Creating user $MENDER_USERNAME"
  compose exec -T useradm useradm create-user \
    --username "$MENDER_USERNAME" \
    --password "$MENDER_PASSWORD" >/dev/null
fi

# --- Phase 5: Convert the server certificate for the device ---

CERT_DER="$WORK_DIR/mender.der"
openssl x509 -in "$MENDER_SERVER_DIR/compose/certs/mender.crt" -outform der -out "$CERT_DER"

# --- Phase 6: Run the tests ---

TENANT_ARGS=()
$ENTERPRISE || TENANT_ARGS=(--no-tenants)

log "Running integration tests"
cd "$THIS_DIR"
# Not exec, so that the cleanup trap still runs afterwards.
# Use --opt=value: pytest picks its rootdir from arguments that look like
# existing paths, and a separate "/tmp/.../mender.der" argument would make it
# skip this directory's pytest.ini and conftest.py.
# Unset TEST_AUTH_TOKEN, as a token for hosted Mender would be used instead of
# the user and password.
env -u TEST_AUTH_TOKEN pytest \
  --rootdir="$THIS_DIR" \
  --host="$MENDER_HOST" \
  --user="$MENDER_USERNAME" \
  --password="$MENDER_PASSWORD" \
  --ca-cert="$CERT_DER" \
  --dns-server="$DEVICE_DNS_SERVER" \
  "${TENANT_ARGS[@]}" \
  "${PYTEST_ARGS[@]}"
