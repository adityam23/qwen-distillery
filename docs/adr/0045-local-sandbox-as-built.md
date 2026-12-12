# ADR-0045: The local sandbox as built

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0029 (how the `local` sandbox isolates an execution, and what it needs from its node).

## Context

ADR-0029 chose Landlock, a seccomp filter, a separate user and rlimits for the `local` sandbox on Runpod, where user namespaces are unavailable. Building it settled details ADR-0029 left open, and showed that one of its consequences, that the sandbox needs no privileges, does not hold: switching a process to another user needs root.

Building it also showed that killing an execution's processes is not enough to free its user. A killed process whose parent has already exited is adopted by the container's first process. In the node images that is the supervisor, which does not reap the processes it adopts, so they stay as zombies, and a zombie still counts against its user's process limit until it is reaped.

## Decision

- **The pool runs as root, and refuses to start otherwise.** It also refuses when the kernel's Landlock ABI is below 4 or a seccomp filter cannot be built, as ADR-0029 requires. Runpod containers run as root.
- **One user per execution slot.** A pool of concurrency `n` runs its executions as the users `61000` to `61000 + n - 1`. Each execution takes a free slot, so no two executions run as the same user at once.
- **Each execution starts through a launcher, `jail.py`, run as a script by the pool's Python.** The launcher gives the scratch directory to the slot's user and sets the rlimits. It then builds a Landlock ruleset, drops to the slot's user with no supplementary groups, sets `no_new_privs`, restricts itself with Landlock, installs the seccomp filter, and executes the command with a clean environment. The environment holds only `PATH`, `LANG`, and `HOME` and `TMPDIR` pointing at the scratch directory, so none of the node's variables, which hold its credentials, reach the program.
- **The rlimits** cap CPU time, memory, processes and file size, and allow no core dumps. The stack may grow to the memory limit, as programming contest judges let programs recurse deeply. Standard output and standard error are files the program writes, so the file size limit is at least one byte past the output limit; that byte tells a cut output from a whole one.
- **The Landlock rules** handle every file-system right the kernel's ABI knows, and TCP bind and connect. On ABI 6 and later they also scope abstract Unix sockets and signals. Reading and executing are allowed in the toolchain (`/usr`, `/lib`, `/lib64`, `/bin`, `/sbin`, the Python prefixes, `/etc/ld.so.cache`, `/etc/localtime` and `/dev/urandom`). Reading and writing are allowed on `/dev/null`, and every right is allowed in the scratch directory.
- **The seccomp filter** comes from libseccomp through the `pyseccomp` binding. It fails these syscalls with `EPERM`:
  - every socket;
  - `setsid` and `setpgid`;
  - `ptrace` and cross-process memory access;
  - mounts, namespaces and keyrings;
  - BPF, perf events, `userfaultfd` and `io_uring`;
  - file handles, module and `kexec` loading;
  - reboot, swap, the kernel log, process accounting and quotas.

  Because `setsid` and `setpgid` are denied, every process of an execution stays in the session the pool starts it in, and the pool's wall-clock kill reaches all of them.
- **The pool clears a slot before using it again.** The pool's process makes itself a child subreaper, so it adopts the orphans of its executions instead of the container's first process. When an execution ends, the pool kills every process still running as the slot's user, through a pidfd so that a pid reused by another process is never signalled, and reaps those it adopted. If some outlive ten seconds, the slot is retired and the pool raises `SandboxUnavailableError`.
- **The pool and the fake share the process handling.** Running a command in a scratch directory with the wall-clock and output limits, and running requests concurrently in completion order, live in `distillery.core.api.execution`. The `local` pool adds the launcher; the core's `SubprocessPool` fake runs commands without one.
- **The escape tests run as root in a container.** The integration suite runs the `SandboxPoolContract` and the escape attempts as root. On a developer machine, where tests do not run as root, it runs them inside a throwaway container through `distillery.core.testing.services.run_in_container`.

## Consequences

- The node images need libseccomp, which Debian's base image ships as a dependency of apt.
- On Runpod's kernels (Landlock ABI 4), abstract Unix sockets and signals are not scoped by Landlock. The seccomp filter covers sockets, and the separate user keeps a program from signalling any process that is not its own.
- A program may still read anything in the toolchain directories, such as the Python packages installed in the node's environment. That is code, not credentials; the credentials live in the environment, which the program does not get.
