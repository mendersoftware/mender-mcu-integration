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

# Host networking for native_sim devices: the zeth interface, NAT to the
# internet, and dnsmasq for DHCP and DNS. Works for both hosted Mender and a
# local docker.mender.io. Replaces net-setup.sh and a hand-written dnsmasq.conf.

set -euo pipefail

IFACE="zeth"
HOST_IP="192.0.2.2"
SUBNET="192.0.2.0/24"
# Every test uses a new random MAC, so each takes a new address. Keep the range
# large and the lease short, or a full run uses them all up.
DHCP_RANGE="192.0.2.16,192.0.2.250,10m"
DNS_PORT=15353
MENDER_HOST="docker.mender.io"

PID_FILE="/run/mender-zeth-dnsmasq.pid"
# Exists while the setup is up, so that we never remove someone else's zeth
MARKER="/run/mender-zeth.up"

usage() {
    cat <<EOF
Usage: $(basename "$0") up|down|status

  up      Create $IFACE and start dnsmasq (restarts them if already up)
  down    Remove everything "up" created
  status  Show what is running
EOF
}

die() {
    echo "ERROR: $*" >&2
    exit 1
}

# Calls "iptables <args>" for every rule, with $1 as -I (insert) or -D (delete)
rules() {
    local op="$1"
    local tag=(-m comment --comment mender-zeth)
    # DHCP and DNS from the device to dnsmasq, which a host firewall may block
    iptables -w "$op" INPUT -i "$IFACE" -p udp -m multiport --dports "67,$DNS_PORT" "${tag[@]}" -j ACCEPT
    # Zephyr uses port 53 for the DNS server it gets from DHCP
    iptables -w -t nat "$op" PREROUTING -i "$IFACE" -d "$HOST_IP" -p udp --dport 53 "${tag[@]}" -j REDIRECT --to-ports "$DNS_PORT"
    # Internet access, and access to ports published by docker
    iptables -w "$op" FORWARD -i "$IFACE" "${tag[@]}" -j ACCEPT
    iptables -w "$op" FORWARD -o "$IFACE" -m conntrack --ctstate ESTABLISHED,RELATED "${tag[@]}" -j ACCEPT
    iptables -w -t nat "$op" POSTROUTING -s "$SUBNET" ! -o "$IFACE" "${tag[@]}" -j MASQUERADE
}

dnsmasq_running() {
    [[ -f "$PID_FILE" && "$(cat "/proc/$(cat "$PID_FILE")/comm" 2>/dev/null)" == "dnsmasq" ]]
}

teardown() {
    if dnsmasq_running; then
        kill "$(cat "$PID_FILE")"
        while dnsmasq_running; do sleep 0.1; done
    fi
    # Not "set -e" here: remove what is there, also after a partial setup
    set +e
    rules -D 2>/dev/null
    ip link delete "$IFACE" 2>/dev/null
    set -e
    rm -f "$PID_FILE" "$MARKER"
}

up() {
    for cmd in ip iptables dnsmasq; do
        command -v "$cmd" >/dev/null || die "'$cmd' is required but not installed"
    done

    if [[ -e "$MARKER" ]]; then
        teardown
    elif ip link show "$IFACE" >/dev/null 2>&1; then
        die "$IFACE already exists, but was not created by this script; remove it first (net-setup.sh stop)"
    fi

    touch "$MARKER"
    trap 'echo "Setup failed, cleaning up" >&2; teardown' EXIT

    # Owned by the calling user, so that the tests do not have to run as root
    ip tuntap add "$IFACE" mode tap user "${SUDO_USER:-root}"
    if command -v nmcli >/dev/null; then
        nmcli device set "$IFACE" managed no >/dev/null 2>&1 || true
    fi
    ip address add "$HOST_IP/24" dev "$IFACE"
    ip link set dev "$IFACE" up

    [[ "$(cat /proc/sys/net/ipv4/ip_forward)" == 1 ]] || echo 1 >/proc/sys/net/ipv4/ip_forward
    rules -I

    # $MENDER_HOST is answered here, as /etc/hosts usually has it as 127.0.0.1.
    # All other names are forwarded to this machine's own DNS servers.
    dnsmasq \
        --conf-file=/dev/null \
        --pid-file="$PID_FILE" \
        --interface="$IFACE" --except-interface=lo --bind-interfaces \
        --port="$DNS_PORT" \
        --no-hosts \
        --address="/$MENDER_HOST/$HOST_IP" \
        --dhcp-range="$DHCP_RANGE" \
        --dhcp-option="option:router,$HOST_IP" \
        --dhcp-option="option:dns-server,$HOST_IP" \
        --leasefile-ro

    trap - EXIT
    echo "$IFACE is up ($HOST_IP), with dnsmasq on port $DNS_PORT"
    echo "Stop it with: $0 down"
}

down() {
    if [[ ! -e "$MARKER" ]]; then
        echo "Not running"
        return
    fi
    teardown
    echo "$IFACE and dnsmasq are stopped"
}

status() {
    local ok=0
    if ip -brief address show "$IFACE" 2>/dev/null | grep -q "$HOST_IP"; then
        echo "$IFACE:    up ($HOST_IP)"
    else
        echo "$IFACE:    not set up"; ok=1
    fi
    if dnsmasq_running; then
        echo "dnsmasq: running (pid $(cat "$PID_FILE"))"
    else
        echo "dnsmasq: not running"; ok=1
    fi
    return $ok
}

case "${1:-}" in
    up|down)
        [[ $EUID -eq 0 ]] || exec sudo -- "$(readlink -f "$0")" "$1"
        "$1"
        ;;
    status) status ;;
    -h|--help) usage ;;
    *) usage >&2; exit 1 ;;
esac
