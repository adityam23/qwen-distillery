#!/bin/sh
# Joins the tailnet when TS_AUTHKEY is set, then runs the node command.
#
# Containers on Runpod have no TUN device, so tailscaled runs in userspace mode. Processes reach
# tailnet services only through its HTTP proxy, which it serves where DISTILLERY_MESH_PROXY
# says; distillery's plugins send their requests through it and nothing else is proxied
# (ADR-0030). The core sets both variables when the user config has a node.mesh section.
set -eu

if [ -n "${TS_AUTHKEY:-}" ]; then
    socket=/tmp/tailscaled.sock
    tailscaled --tun=userspace-networking --state=mem: --socket="$socket" \
        --outbound-http-proxy-listen="${DISTILLERY_MESH_PROXY#http://}" \
        >/tmp/tailscaled.log 2>&1 &
    tailscale --socket="$socket" up --auth-key="$TS_AUTHKEY" \
        --hostname="distillery-${RUNPOD_POD_ID:-node}" --timeout=2m
    unset TS_AUTHKEY
fi

exec "$@"
