"""Git through the `git` command, in OmniKrux's own clone of each account's repo. The token
goes in as an HTTP header for one command at a time, never into a URL, a file or a log line."""

import asyncio
import base64
import os
from pathlib import Path

GIT_SECONDS = 120
# What git inherits from the app: never its secret key, and no system or user git config
# (a credential helper there could hand out the machine's own logins).
KEEP_ENV = ("PATH", "SYSTEMROOT", "TZ", "TMPDIR", "TMP", "TEMP", "SSL_CERT_FILE", "SSL_CERT_DIR")
NAME, EMAIL = "OmniKrux", "omnikrux@localhost"


class GitFailed(Exception):
    def __init__(self, message: str, code: str = "git_failed") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def author_of(actor: str | None) -> str:
    """A person's name for the commit author (an email is cut at the @); OmniKrux itself when
    nobody did it."""
    who = (actor or "").split("@")[0].strip()
    return NAME if who in ("", "local", "omnikrux") else who


def git_env(
    home: Path, token: str | None, protocols: str, actor: str | None = None
) -> dict[str, str]:
    env = {name: os.environ[name] for name in KEEP_ENV if name in os.environ}
    env |= {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "GIT_ALLOW_PROTOCOL": protocols,  # https only, so no ssh or ext command can run
        "GIT_AUTHOR_NAME": author_of(actor), "GIT_AUTHOR_EMAIL": EMAIL,
        "GIT_COMMITTER_NAME": NAME, "GIT_COMMITTER_EMAIL": EMAIL,
    }  # fmt: skip
    config = {"core.symlinks": "false"}  # a pushed link is a plain file here, never followed
    if token:
        # shortcut: Basic with any user name works for GitHub, GitLab and Azure DevOps tokens;
        # Bitbucket's own access tokens need a set user name, add it when someone asks
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        config["http.extraHeader"] = f"Authorization: Basic {basic}"
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config.items()):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    return env


async def git(folder: Path, env: dict[str, str], *args: str, check: bool = True) -> str:
    """stdout of one git command; GitFailed with git's words (the token is never in them)."""
    folder.mkdir(parents=True, exist_ok=True)
    process = await asyncio.create_subprocess_exec(
        "git", *args, cwd=folder, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        async with asyncio.timeout(GIT_SECONDS):
            out, err = await process.communicate()
    except TimeoutError:
        process.kill()
        raise GitFailed("Git took too long to answer.", "git_timeout") from None
    except asyncio.CancelledError:
        process.kill()
        raise
    if check and process.returncode != 0:
        words = " ".join(err.decode(errors="replace").replace("fatal:", " ").split())
        raise GitFailed(words[:600] or "Git stopped with an error.")
    return out.decode(errors="replace")
