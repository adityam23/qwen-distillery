# ADR-0029: Local sandbox isolation on Runpod

- **Status:** Accepted
- **Date:** 2026-12-02
- **Amends:** ADR-0015 (how the `local` sandbox isolates code when user namespaces are unavailable).

## Context

ADR-0015 planned the `local` sandbox on nsjail or bubblewrap, with a fallback of "reduced isolation (rlimits and a separate user)" if user namespaces turned out to be unavailable inside Runpod containers.

The M1 spike (ADR-0030) found that they are unavailable: Runpod runs pods with Docker's default capabilities, seccomp profile and AppArmor profile, so creating a user namespace fails and neither nsjail nor bubblewrap can start. The same spike found that the kernel offers other unprivileged tools:

- **Landlock** (ABI 4), which lets a process restrict its own file-system access and its TCP bind and connect;
- **seccomp filters**, which a process may install on itself;
- the container runs as root, so it can drop a child process to a separate, unprivileged user.

Rlimits and a separate user alone would leave the whole file system readable and the network open, which is too weak for running teacher-generated code.

## Decision

- On Runpod, the `local` sandbox isolates each execution with **all** of:
  - **Landlock** rules allowing reads only of the toolchain and the job's own files, writes only in the job's scratch directory, and no TCP bind or connect;
  - a **seccomp filter** that denies creating sockets (closing the gaps Landlock's TCP rules leave, such as UDP and Unix sockets) and other syscalls a test run does not need;
  - a **separate, unprivileged user** per execution;
  - **rlimits** for CPU time, memory, process count, file size and output size, plus a wall-clock timeout.
- The pool reports this level as **reduced isolation**, as ADR-0015 already requires, and the plan shows it.
- Reduced isolation is accepted for **coding tests and RL rewards**: code written by teachers or the student to solve ordinary problems, not code written to attack the sandbox.
- **Adversarial work** (the cybersecurity domain, CTF tasks) must use the `remote` sandbox with VM-level isolation, decided when that domain is built (ADR-0024).
- If a node's kernel lacks the Landlock ABI the sandbox needs, the `local` pool refuses to start and the planner places sandbox jobs elsewhere (ADR-0015 placement order).

## Consequences

- The `local` sandbox needs no privileges and no extra daemons, so it works on any unprivileged container with a recent kernel, not only Runpod.
- Landlock and seccomp policies are code we own and must test: the sandbox test suite includes escape attempts (reading outside the allowlist, opening TCP, UDP and Unix sockets, forking past the limit) that must all fail.
- If a future host offers user namespaces, nsjail or bubblewrap can be added as a stronger level behind the same `SandboxPool` interface.
