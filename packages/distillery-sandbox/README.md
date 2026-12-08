# distillery-sandbox

Sandbox pools for executing untrusted code. Part of [qwen-distillery](../../README.md).

The `local` pool (entry point `local` in the `distillery.sandboxes` group) runs each execution on the stage's own node with reduced isolation: Landlock, a seccomp filter, a separate user per execution slot, rlimits and a wall-clock timeout (ADR-0029, ADR-0045). It must run as root on a kernel with Landlock ABI 4 or later, and refuses to start otherwise.

Its one setting, `concurrency`, is how many executions run at once; it defaults to the node's CPU count.

Its escape tests need root. `make test-integration` runs them directly as root, or otherwise as root inside a throwaway container.
