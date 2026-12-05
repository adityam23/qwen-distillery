#!/bin/sh
# Joins the tailnet when TS_AUTHKEY is set, then runs the node command.
#
# Containers on Runpod have no TUN device, so tailscaled runs in userspace mode. Processes reach
# tailnet services only through its HTTP proxy on localhost:1055, which the store uses through
# its proxy_url setting; nothing else is proxied (ADR-0030).
set -eu

if [ -n "${TS_AUTHKEY:-}" ]; then
    socket=/tmp/tailscaled.sock
    tailscaled --tun=userspace-networking --state=mem: --socket="$socket" \
        --outbound-http-proxy-listen=localhost:1055 >/tmp/tailscaled.log 2>&1 &
    tailscale --socket="$socket" up --auth-key="$TS_AUTHKEY" \
        --hostname="distillery-${RUNPOD_POD_ID:-node}" --timeout=2m
    unset TS_AUTHKEY
fi

exec "$@"
