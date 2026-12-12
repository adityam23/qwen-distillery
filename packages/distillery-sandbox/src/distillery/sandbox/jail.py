"""The launcher that isolates one execution of the ``local`` sandbox (ADR-0029).

The pool runs it as root, by path, in the execution's scratch directory::

    python -I jail.py UID LIMITS_JSON COMMAND...

It gives the scratch directory to ``UID``, sets the rlimits, restricts the file system and TCP
with Landlock, drops to ``UID`` with no supplementary groups, installs a seccomp filter that
denies sockets and the syscalls a test run does not need, and executes ``COMMAND`` with a clean
environment. It imports only the standard library and ``pyseccomp``, so it starts quickly and
can run as a script.
"""

import ctypes
import json
import math
import os
import resource
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pyseccomp  # pyright: ignore[reportMissingTypeStubs]

MIN_LANDLOCK_ABI: Final = 4
"""The first Landlock ABI that restricts TCP, the one Runpod's kernels offer (ADR-0029)."""

SETUP_FAILED: Final = 125
"""The exit status of a jail that could not isolate the execution."""

COMMAND_FAILED: Final = 127
"""The exit status of an execution whose command could not be executed."""

READ_PATHS: Final = (
    "/usr",
    "/lib",
    "/lib64",
    "/bin",
    "/sbin",
    "/etc/ld.so.cache",
    "/etc/localtime",
    "/dev/urandom",
    sys.base_prefix,
    sys.prefix,
)
"""What a program may read and execute besides its scratch directory: the toolchain."""

DENIED_SYSCALLS: Final = (
    "socket",
    "socketpair",
    "setsid",
    "setpgid",
    "ptrace",
    "process_vm_readv",
    "process_vm_writev",
    "mount",
    "umount2",
    "pivot_root",
    "chroot",
    "unshare",
    "setns",
    "keyctl",
    "add_key",
    "request_key",
    "bpf",
    "perf_event_open",
    "userfaultfd",
    "io_uring_setup",
    "io_uring_enter",
    "io_uring_register",
    "open_by_handle_at",
    "name_to_handle_at",
    "kexec_load",
    "kexec_file_load",
    "init_module",
    "finit_module",
    "delete_module",
    "reboot",
    "swapon",
    "swapoff",
    "syslog",
    "acct",
    "quotactl",
)
"""Syscalls that fail with ``EPERM``. Denying ``setsid`` and ``setpgid`` keeps every process of
the execution in the session the pool kills when the execution ends."""

ENVIRONMENT: Final = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
"""The program's environment besides ``HOME`` and ``TMPDIR``: nothing of the node's leaks in."""

_SYS_LANDLOCK_CREATE_RULESET: Final = 444
_SYS_LANDLOCK_ADD_RULE: Final = 445
_SYS_LANDLOCK_RESTRICT_SELF: Final = 446
_CREATE_RULESET_VERSION: Final = 1
_RULE_PATH_BENEATH: Final = 1
_PR_SET_NO_NEW_PRIVS: Final = 38

_EXECUTE: Final = 1 << 0
_WRITE_FILE: Final = 1 << 1
_READ_FILE: Final = 1 << 2
_READ_DIR: Final = 1 << 3
_TRUNCATE: Final = 1 << 14
_IOCTL_DEV: Final = 1 << 15
_FILE_RIGHTS: Final = _EXECUTE | _WRITE_FILE | _READ_FILE | _TRUNCATE | _IOCTL_DEV
_FS_RIGHT_COUNT: Final = {1: 13, 2: 14, 3: 15, 4: 15}
"""How many file-system rights each Landlock ABI knows; later ABIs know 16."""
_NET_TCP: Final = 0b11
_SCOPES: Final = 0b11
_SCOPES_ABI: Final = 6

_libc = ctypes.CDLL(None, use_errno=True)


class _RulesetAttr(ctypes.Structure):
    _fields_ = (
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    )


class _PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = (("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32))


def landlock_abi() -> int:
    """The Landlock ABI of the running kernel, or 0 if it has none."""
    abi = _libc.syscall(_SYS_LANDLOCK_CREATE_RULESET, None, 0, _CREATE_RULESET_VERSION)
    return max(abi, 0)


def seccomp_filter() -> pyseccomp.SyscallFilter:
    """The filter every execution runs under."""
    rules = pyseccomp.SyscallFilter(pyseccomp.ALLOW)
    for syscall in DENIED_SYSCALLS:
        rules.add_rule(pyseccomp.ERRNO(1), syscall)
    return rules


def _check(result: int, call: str) -> int:
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, f"{call}: {os.strerror(error)}")
    return result


def _landlock(scratch: Path, abi: int) -> int:
    fs_rights = (1 << _FS_RIGHT_COUNT.get(abi, 16)) - 1
    attr = _RulesetAttr(
        handled_access_fs=fs_rights,
        handled_access_net=_NET_TCP,
        scoped=_SCOPES if abi >= _SCOPES_ABI else 0,
    )
    size = ctypes.sizeof(attr) if abi >= _SCOPES_ABI else 16
    ruleset = _check(
        _libc.syscall(_SYS_LANDLOCK_CREATE_RULESET, ctypes.byref(attr), size, 0),
        "landlock_create_ruleset",
    )
    reading = _EXECUTE | _READ_FILE | _READ_DIR
    allowed = [(Path(path), reading) for path in READ_PATHS]
    allowed += [(Path(os.devnull), _READ_FILE | _WRITE_FILE), (scratch, fs_rights)]
    for path, rights in allowed:
        _allow(ruleset, path, rights & fs_rights)
    return ruleset


def _allow(ruleset: int, path: Path, rights: int) -> None:
    try:
        descriptor = os.open(path, os.O_PATH | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    try:
        if not path.is_dir():
            rights &= _FILE_RIGHTS
        rule = _PathBeneathAttr(allowed_access=rights, parent_fd=descriptor)
        _check(
            _libc.syscall(
                _SYS_LANDLOCK_ADD_RULE, ruleset, _RULE_PATH_BENEATH, ctypes.byref(rule), 0
            ),
            f"landlock_add_rule {path}",
        )
    finally:
        os.close(descriptor)


def _give(scratch: Path, uid: int) -> None:
    os.chown(scratch, uid, uid)
    for directory, names, files in os.walk(scratch):
        for name in (*names, *files):
            os.chown(Path(directory, name), uid, uid, follow_symlinks=False)


def _limit(limits: dict[str, float]) -> None:
    """Apply ``limits`` to this process. The stack may grow to the memory limit, as judges allow
    deep recursion. Standard output and standard error are files too, so the file size limit
    leaves them room for one byte past ``output_bytes``, the byte that tells a cut output from a
    whole one."""
    cpu = math.ceil(limits["cpu_seconds"])
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    _hard_limit(resource.RLIMIT_AS, int(limits["memory_bytes"]))
    _hard_limit(resource.RLIMIT_STACK, int(limits["memory_bytes"]))
    _hard_limit(resource.RLIMIT_NPROC, int(limits["processes"]))
    file_bytes = max(limits["file_bytes"], limits["output_bytes"] + 1)
    _hard_limit(resource.RLIMIT_FSIZE, int(file_bytes))
    _hard_limit(resource.RLIMIT_CORE, 0)


def _hard_limit(kind: int, value: int) -> None:
    resource.setrlimit(kind, (value, value))


def _isolate(uid: int, limits: dict[str, float]) -> None:
    scratch = Path.cwd()
    abi = landlock_abi()
    if abi < MIN_LANDLOCK_ABI:
        raise OSError(f"Landlock ABI {abi} is below {MIN_LANDLOCK_ABI}")
    rules = seccomp_filter()
    _give(scratch, uid)
    _limit(limits)
    ruleset = _landlock(scratch, abi)
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)
    _check(_libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "prctl")
    _check(_libc.syscall(_SYS_LANDLOCK_RESTRICT_SELF, ruleset, 0), "landlock_restrict_self")
    os.close(ruleset)
    rules.load()


def main(argv: Sequence[str]) -> None:
    """Isolate this process as ``argv`` asks, then execute the command in its place."""
    uid, limits, *command = argv[1:]
    try:
        _isolate(int(uid), json.loads(limits))
    except Exception as error:
        print(f"sandbox: {error}", file=sys.stderr)
        os._exit(SETUP_FAILED)
    scratch = str(Path.cwd())
    try:
        os.execvpe(command[0], command, {**ENVIRONMENT, "HOME": scratch, "TMPDIR": scratch})
    except OSError as error:
        print(f"sandbox: {command[0]}: {error.strerror}", file=sys.stderr)
        os._exit(COMMAND_FAILED)


if __name__ == "__main__":
    main(sys.argv)
