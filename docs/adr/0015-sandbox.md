# ADR-0015: Sandbox

- **Status:** Accepted; `local` isolation on Runpod amended by [ADR-0029](0029-local-sandbox-isolation-on-runpod.md), the `SandboxPool` call amended by [ADR-0041](0041-synchronous-sandbox-interface.md)
- **Date:** 2026-12-02

## Context

The coding domain verifies teacher solutions by running tests in Python, Rust and React. Later, RL rewards (M3), UI rendering (M6) and CTF tasks need sandboxes too. Runpod pods are unprivileged containers, so gVisor, Firecracker and Docker-in-Docker are not available there. The VPS has 4 vCPU and 8 GB, and also hosts the control services.

## Decision

### Interface

All execution goes through `SandboxPool.run(requests)` (ADR-0005). An `ExecRequest` holds the language toolchain, files, a command, and limits (CPU time, wall time, memory, process count, output size). Sandboxes **never have network access**.

### Implementations

- **`local`:** runs on the stage node using unprivileged isolation (nsjail, or bubblewrap with seccomp) with resource limits. Suitable for test-case code from teachers. Whether user namespaces are available inside Runpod containers is checked in the M1 spike; if not, the pool reports reduced isolation (rlimits and a separate user) and the planner only uses it for data the user has accepted at that level.
- **`remote`:** a sandbox service reached over the tailnet, running on a host the user controls (the VPS in v1, a KVM-capable host later). It can use stronger isolation (gVisor now; Firecracker for cybersecurity later). On the VPS it may use at most **2 vCPU and 6 GB**.

### Placement

The planner chooses where sandbox jobs run by cost and time, and shows it in the plan:

1. On the stage node itself when it has a decent CPU (preferred: no network latency, no extra cost).
2. On a cheap Runpod CPU pod when the node's CPU is insufficient and the workload is large.
3. On the VPS as a **fallback only**, since it primarily hosts the control and observability services.

### Toolchains

Sandbox images (`sandbox-python`, `sandbox-rust`, `sandbox-node`) contain a **fixed, pinned allowlist** of packages: common PyPI packages, a set of common crates with a warm Rust build cache, and common npm packages including Vitest and Testing Library. Problems needing anything outside the allowlist are dropped during filtering, with the reason logged. The same toolchain layers are included in the data-stage image so the `local` pool can use them.

## Consequences

- Rust compilation is the throughput bottleneck. Filter-time estimates are measured during the pilot (ADR-0011).
- The allowlist shapes which problems survive. Allowlist changes alter stage keys, so cached datasets are not silently mixed across allowlist versions.
