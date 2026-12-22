"""Runs the Trivy and cosign binaries. Argument lists only, never a shell; the child gets a small
environment (never the app's own secrets), and registry logins travel only there or in a private file."""

import asyncio
import os
import re
from collections.abc import Sequence

from omnikrux.secops.rules.base import mask

# What a child may inherit: enough to find its binary, resolve names and use a proxy.
_INHERIT = (
    "PATH",
    "HOME",
    "TMPDIR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)


class ToolError(Exception):
    """`code`: missing, timeout, failed, bad_output. `message` is plain words and never holds a token."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in _INHERIT if k in os.environ}
    env.update(extra or {})
    return env


def scrub(text: str, secrets: Sequence[str] = (), limit: int = 300) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return mask(re.sub(r"\s+", " ", text).strip())[:limit]


async def run(
    argv: Sequence[str], env: dict[str, str], timeout: float, secrets: Sequence[str] = ()
) -> tuple[int, str, str]:
    """Returns (exit code, stdout, stderr). Raises ToolError when the binary is missing or too slow."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise ToolError(
            "missing", f"{os.path.basename(argv[0])} is not installed in this image"
        ) from None
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        raise ToolError(
            "timeout",
            f"The {os.path.basename(argv[0])} scanner ran for {int(timeout) // 60} minutes without finishing "
            "and was stopped. The next scan tries again.",
        ) from None
    finally:
        # Also when the caller is cancelled: no child may outlive its login.
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return (
        proc.returncode or 0,
        out.decode(errors="replace"),
        scrub(err.decode(errors="replace"), secrets, 2000),
    )
