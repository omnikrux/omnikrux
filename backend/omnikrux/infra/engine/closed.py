"""Closes an OpenTofu run in with Linux's Landlock, so code in a repository can't read the
server's key, database or environment, whatever function it calls. No rights are needed.

Runs by itself, standard library only:
    python -I -S closed.py rw=<path> ... ro=<path> ... -- <command>
It locks itself, then becomes the command: same process, so signals and the exit code are
OpenTofu's. It never starts the command unlocked."""

import ctypes
import errno
import functools
import logging
import os
import struct
import sys

_CREATE, _ADD, _RESTRICT = 444, 445, 446  # the same numbers on every processor we build for
_READ = 1 | 4 | 8  # execute, read a file, list a folder
_FILE = 1 | 2 | 4 | 1 << 14 | 1 << 15  # the rights a single file takes (with truncate, ioctl)
_RIGHTS = {1: 13, 2: 14, 3: 15, 4: 15}  # how many each version knows; 16 from version 5


def _syscall(number: int, *args) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    result = libc.syscall(ctypes.c_long(number), *args)
    if result < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return result


def version() -> int:
    """The Landlock version this kernel answers; 0 where there is none."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        return _syscall(_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint(1))
    except OSError as exc:
        if exc.errno in (errno.ENOSYS, errno.EOPNOTSUPP):  # too old, or turned off
            return 0
        raise


@functools.cache
def lockable() -> bool:
    """Asked once, when Cloud starts: whether runs are closed in here."""
    try:
        if version():
            return True
    except OSError:
        return True  # an unexpected answer: the launcher tries, and a run fails rather than not
    logging.getLogger(__name__).warning(
        "This system has no Landlock, so OpenTofu can't be closed in to its run folder: "
        "only the checks on the code protect the server's files."
    )
    return False


def command(write: list[str], read: list[str], run: list[str]) -> list[str]:
    """`run`, started through this file."""
    paths = [f"rw={path}" for path in write] + [f"ro={path}" for path in read]
    return [sys.executable, "-I", "-S", __file__, *paths, "--", *run]


def lock(paths: list[str]) -> None:
    """From now on this process and its children open only `paths` ("rw=..." or "ro=...")."""
    found = version()
    if not found:
        raise OSError("no Landlock")
    every = (1 << _RIGHTS.get(found, 16)) - 1
    rules = _syscall(
        _CREATE,
        ctypes.create_string_buffer(struct.pack("Q", every)),
        ctypes.c_size_t(8),
        ctypes.c_uint(0),
    )
    for item in paths:
        mode, path = item.split("=", 1)
        rights = every if mode == "rw" else _READ
        try:
            opened = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        if not os.path.isdir(path):
            rights &= _FILE
        rule = ctypes.create_string_buffer(struct.pack("=Qi", rights & every, opened))
        _syscall(_ADD, ctypes.c_int(rules), ctypes.c_int(1), rule, ctypes.c_uint(0))
        os.close(opened)
    if ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0):  # no new privileges
        raise OSError(ctypes.get_errno(), "no_new_privs was refused")
    _syscall(_RESTRICT, ctypes.c_int(rules), ctypes.c_uint(0))
    os.close(rules)


def main(argv: list[str]) -> None:
    split = argv.index("--")
    run = argv[split + 1 :]
    try:
        lock(argv[:split])
        os.execvp(run[0], run)
    except OSError as exc:
        sys.exit(f"OmniKrux could not close this OpenTofu run in, so it was not started: {exc}")


if __name__ == "__main__":
    main(sys.argv[1:])
