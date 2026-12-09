"""Runs OpenTofu in a fresh folder per run: the files `codegen.render` wrote, the state and the
provider lock file. The folder lives under the temp folder (a tmpfs in the image), so plain state
and the saved plan never reach a disk, and it is removed when the run ends."""

import asyncio
import contextlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

PLAN_SECONDS = 20 * 60
SHOW_SECONDS = 5 * 60
# shortcut: one apply has the hub's one-hour credentials, longer applies fail; refresh mid-run later
APPLY_SECONDS = 90 * 60
STOP_SECONDS = 60  # after an interrupt, OpenTofu writes its state before it ends
MAX_LINE = 2000
STATE = "terraform.tfstate"
LOCK = ".terraform.lock.hcl"
PLANFILE = "omnikrux.tfplan"
# What a run inherits from the app: never its secret key or its join key.
KEEP_ENV = ("PATH", "SYSTEMROOT", "TZ", "TMPDIR", "TMP", "TEMP", "SSL_CERT_FILE", "SSL_CERT_DIR")


class TofuFailed(Exception):
    """A run failed: `message` is plain words, `key` the definition it failed on, if known."""

    def __init__(self, message: str, key: str | None = None, code: str = "run_failed") -> None:
        super().__init__(message)
        self.message = message
        self.key = key
        self.code = code


def key_of(address: str) -> str | None:
    """`aws_db_instance.orders_db__a` (or inside a module or with an index) to `orders-db`."""
    match = re.search(r"\.([a-z0-9_]+?)(?:__[A-Za-z0-9_]*)?(?:\[[^\]]*\])?$", address)
    return match.group(1).replace("_", "-") if match else None


@dataclass
class Run:
    """One run's folder. `lines` collects what the user sees live."""

    tofu: str
    cache: Path
    files: dict[str, str]
    state: bytes | None = None
    lock_file: str | None = None
    on_line: Callable[[str], None] = lambda line: None
    on_state: Callable[[bytes], Awaitable[None]] | None = None
    folder: Path = field(init=False)
    env: dict[str, str] = field(init=False)
    process: asyncio.subprocess.Process | None = field(default=None, init=False)
    state_due: bool = field(default=False, init=False)
    # every error the last command reported: {message, address, file, line}
    errors: list[dict] = field(default_factory=list, init=False)

    def __enter__(self) -> Self:
        self.folder = Path(tempfile.mkdtemp(prefix="omnikrux-run-"))
        self.env = run_env(self.folder, self.cache)
        for name, text in self.files.items():
            if "/" in name or "\\" in name or not name.endswith(".tf"):
                raise ValueError(f"unexpected file name {name!r}")
            (self.folder / name).write_text(text, encoding="utf-8")
        if self.state:
            (self.folder / STATE).write_bytes(self.state)
        if self.lock_file:
            (self.folder / LOCK).write_text(self.lock_file, encoding="utf-8")
        return self

    def __exit__(self, *_exc) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def write(self, name: str, data: bytes) -> None:
        (self.folder / name).write_bytes(data)

    def read(self, name: str) -> bytes | None:
        path = self.folder / name
        return path.read_bytes() if path.exists() else None

    def stop(self) -> None:
        if self.process is not None and self.process.returncode is None:
            self.process.terminate()

    async def init(self) -> None:
        await self._run(["init", "-input=false", "-no-color"], PLAN_SECONDS, plain=True)
        lock = self.read(LOCK)
        self.lock_file = lock.decode() if lock else self.lock_file

    async def plan(self, *more: str) -> tuple[dict, bytes]:
        """The plan as `tofu show -json` reads it, and the saved plan file."""
        await self._run(["plan", "-json", "-input=false", f"-out={PLANFILE}", *more], PLAN_SECONDS)
        shown = await self._capture(["show", "-json", PLANFILE])
        return json.loads(shown), self.read(PLANFILE) or b""

    async def fmt(self) -> None:
        """Lines the files up the way OpenTofu writes them."""
        await self._run(["fmt", "-no-color"], SHOW_SECONDS, plain=True)

    async def schema(self) -> dict:
        """The providers' schemas, as `tofu providers schema -json` gives them."""
        return json.loads(await self._capture(["providers", "schema", "-json"]))

    async def apply(self, planfile: bytes) -> None:
        self.write(PLANFILE, planfile)
        try:
            await self._run(["apply", "-json", "-input=false", PLANFILE], APPLY_SECONDS)
        finally:
            await self._state_changed()

    async def _state_changed(self) -> None:
        state = self.read(STATE)
        try:
            json.loads(state or b"null")
        except ValueError:
            return  # caught mid-write; the next save, at the latest after exit, has it whole
        if state and state != self.state:
            self.state = state
            if self.on_state is not None:
                await self.on_state(state)

    async def _capture(self, args: list[str]) -> bytes:
        process = await asyncio.create_subprocess_exec(
            self.tofu, *args, cwd=self.folder, env=self.env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        try:
            async with asyncio.timeout(SHOW_SECONDS):
                out, err = await process.communicate()
        except TimeoutError:
            process.kill()
            raise TofuFailed("OpenTofu took too long to read its plan.") from None
        except asyncio.CancelledError:
            process.kill()
            raise
        if process.returncode != 0:
            raise TofuFailed(
                _plain(err.decode(errors="replace")) or "OpenTofu could not read its plan."
            )
        return out

    async def _run(self, args: list[str], seconds: float, *, plain: bool = False) -> None:
        self.errors = []
        try:
            self.process = await asyncio.create_subprocess_exec(
                self.tofu, *args, cwd=self.folder, env=self.env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )  # fmt: skip
        except OSError:
            raise TofuFailed(
                "OpenTofu isn't installed where OmniKrux looks for it.", code="no_tofu"
            ) from None
        failure: TofuFailed | None = None
        try:
            async with asyncio.timeout(seconds):
                assert self.process.stdout is not None
                async for raw in self.process.stdout:
                    failure = self._line(raw.decode(errors="replace").rstrip(), plain) or failure
                    if self.state_due:
                        self.state_due = False
                        with contextlib.suppress(PermissionError):  # Windows: tofu holds a lock
                            await self._state_changed()  # the save after exit catches up
                await self.process.wait()
        except TimeoutError:
            self.stop()
            await self._ended()
            raise TofuFailed(
                f"OpenTofu took longer than {seconds // 60:.0f} minutes and was stopped."
            )
        except asyncio.CancelledError:
            self.stop()
            await asyncio.shield(self._ended())
            raise
        if self.process.returncode != 0:
            raise failure or TofuFailed("OpenTofu stopped with an error. The output says why.")

    async def _ended(self) -> None:
        try:
            async with asyncio.timeout(STOP_SECONDS):
                await self.process.wait()
        except TimeoutError:
            self.process.kill()
            await self.process.wait()

    def _line(self, text: str, plain: bool) -> TofuFailed | None:
        """Show one line; answer the failure it reports, if it is an error."""
        if plain:
            if text:
                self.on_line(text[:MAX_LINE])
            return None
        try:
            entry = json.loads(text)
        except ValueError:
            entry = {"@message": text}
        if not isinstance(entry, dict):
            return None
        message = str(entry.get("@message") or "")
        if message:
            self.on_line(message[:MAX_LINE])
        if entry.get("type") in ("apply_complete", "apply_errored"):
            self.state_due = True  # an app that stops mid-apply keeps what was already done
        diagnostic = entry.get("diagnostic")
        if entry.get("@level") == "error" and isinstance(diagnostic, dict):
            words = " ".join(
                str(diagnostic.get(part) or "").strip() for part in ("summary", "detail")
            )
            address = str(diagnostic.get("address") or "")
            start = (diagnostic.get("range") or {}).get("start") or {}
            self.errors.append({
                "message": _plain(words), "address": address or None,
                "file": (diagnostic.get("range") or {}).get("filename"), "line": start.get("line"),
            })  # fmt: skip
            return TofuFailed(_plain(words), key_of(address) if address else None)
        return None


_SDK_IDS = re.compile(
    r"https response error StatusCode: \d+, RequestID: [^,]*,(?: HostID: [^,]*,)? ?"
)


def _plain(text: str) -> str:
    """The cloud's own words, short, on one line."""
    words = " ".join(text.replace("Error:", " ").split())
    words = _SDK_IDS.sub("", words)  # the full text, ids and all, stays in the output
    return words[:600] + ("..." if len(words) > 600 else "")


def run_env(folder: Path, cache: Path) -> dict[str, str]:
    """A clean environment: HOME is the run folder, so no cloud login on this machine is used."""
    env = {name: os.environ[name] for name in KEEP_ENV if name in os.environ}
    return env | {
        "HOME": str(folder),
        "APPDATA": str(folder),
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "TF_PLUGIN_CACHE_DIR": str(cache),
    }
