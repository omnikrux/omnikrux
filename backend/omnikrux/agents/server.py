"""The terminal server in `agents-shell` (X155): terminals for one person's coding agents.

Runs alone in its container with the standard library only: no join key, no OmniKrux code, no
other app's network. Only the `agents` app reaches it (a network the two share). One JSON line
asks, one JSON line answers; `attach` then streams `{"out": <base64>}` lines and a last
`{"exit": code}`, and takes `{"in": <base64>}` and `{"cols", "rows"}` lines.

Sessions live here, not in the app, so they survive a closed tab and an app restart: the last
256 KB of output is kept for whoever comes back, and a session ends when its person ends it, its
program exits, or 8 hours after its last viewer left. What is typed and shown is never logged.
"""

import asyncio
import base64
import contextlib
import ctypes
import fcntl
import json
import logging
import os
import pty
import secrets
import shlex
import shutil
import signal
import struct
import sys
import termios
import time
from datetime import UTC, datetime
from pathlib import Path

try:  # the image runs this file next to home.py; tests import the package
    from home import (
        INSTRUCTION_FILES,
        RELAY_PORT,
        Refused,
        connected,
        wipe_home,
        write_instructions,
        write_mcp,
    )
except ImportError:
    from omnikrux.agents.home import (
        INSTRUCTION_FILES,
        RELAY_PORT,
        Refused,
        connected,
        wipe_home,
        write_instructions,
        write_mcp,
    )

log = logging.getLogger("agents-shell")

PORT = 7681
HOME = Path(os.environ.get("HOME", "/home/agent"))
KEEP_BYTES = 256 * 1024
MAX_SESSIONS = 10  # running ones
KEEP_ENDED = 10  # ended ones kept so a late viewer still sees their output, oldest dropped first
# shortcut: a free-space floor, not a quota on agents-home; a real quota needs xfs pquota
DISK_FLOOR = 1024**3
LEFT_FOR = 8 * 3600  # seconds a session runs on with nobody watching
QUEUE_CHUNKS = 1024  # a viewer this far behind is dropped (it reattaches and sees the buffer)
LINE_LIMIT = 1024 * 1024
HUB = (os.environ.get("AGENTS_HUB_HOST", "hub"), 8080)
HERE = (
    Path(__file__).resolve().parent
)  # /opt/agents in the image: the start file and `bin/apk` sit here
NAME_MAX = 40
BASH = [
    "bash",
    "--rcfile",
    str(HERE / "bashrc"),
    "-i",
]  # not a login shell: Alpine's /etc/profile would reset PATH

# The vendors' own installers, run visibly in the terminal into the person's own home.
AGENTS = {
    "codex": {
        "run": ["codex"],
        "version": ["codex", "--version"],
        "install": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
    },
    "opencode": {
        "run": ["opencode"],
        "version": ["opencode", "--version"],
        "install": "curl -fsSL https://opencode.ai/v2/install | bash -s -- --no-modify-path",
    },
    "shell": {"run": BASH},
}


def _env() -> dict[str, str]:
    # The person's own packages come last: they never replace a tool the image or an agent relies on.
    path = (
        f"{HERE}/bin:{HOME}/.local/bin:{HOME}/.codex/bin:{HOME}/.opencode/bin:"
        f"/usr/local/bin:/usr/bin:/bin:{HOME}/.omnikrux/pkg/wrap"
    )
    keep = {k: v for k, v in os.environ.items() if k in ("LANG", "TZ")}
    return {
        **keep,
        "HOME": str(HOME),
        "PATH": path,
        "TERM": "xterm-256color",
        "USER": "agent",
        "TMPDIR": f"{HOME}/.cache/tmp",  # /tmp does not allow running programs; this does
        "npm_config_prefix": f"{HOME}/.local",
    }


def _install_script(install: str, run: list[str], installed: bool) -> str:
    """The install in the terminal itself: when it works the same tab goes on (an update gives a prompt,
    a first install starts the program), when it fails the output stays with a prompt."""
    after = shlex.join(BASH if installed else run)
    return (
        f"set -o pipefail\n{{ {install}\n}}; code=$?\n"
        'if [ "$code" -eq 0 ]; then\n'
        f"  printf '\\nDone.{' Starting it.' if not installed else ''}\\n'; exec {after}\n"
        "else\n"
        '  printf "\\nIt did not finish (exit %s). The output is above.\\n" "$code"; '
        f"exec {shlex.join(BASH)}\n"
        "fi"
    )


def _controlling_tty() -> None:  # in the child, after setsid: the pty is its terminal
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def _last(queue: asyncio.Queue) -> None:
    """Tell a viewer it is over, even when its queue is full."""
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(None)


class Session:
    def __init__(self, agent: str, command: list[str], number: int = 1, position: int = 0) -> None:
        self.id = secrets.token_hex(8)
        self.agent = agent
        self.name: str | None = None  # the person's own name for the tab; None: "Terminal 2"
        self.number = number
        self.position = position
        self.command = command
        self.started_at = datetime.now(UTC).isoformat()
        self.buffer = bytearray()
        self.viewers: set[asyncio.Queue] = set()
        self.left_at = time.monotonic()
        self.code: int | None = None
        self.ended_at = 0.0
        self.done = asyncio.Event()
        self.proc: asyncio.subprocess.Process | None = None
        self.fd = -1

    async def start(self) -> None:
        main, child = pty.openpty()
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=child,
                stdout=child,
                stderr=child,
                cwd=HOME,
                env=_env(),
                start_new_session=True,
                preexec_fn=_controlling_tty,
            )
        except BaseException:
            os.close(main)
            raise
        finally:
            os.close(child)
        self.fd = main
        os.set_blocking(main, False)
        asyncio.get_running_loop().add_reader(main, self._readable)
        asyncio.create_task(self._wait())

    def _readable(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:  # EIO: every process holding the terminal has gone
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(self.fd)
            return
        self._push(data)

    def _push(self, data: bytes) -> None:
        self.buffer += data
        del self.buffer[:-KEEP_BYTES]
        for queue in list(self.viewers):
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:  # too slow: dropped, it reattaches and sees the buffer
                self.viewers.discard(queue)
                self.left_at = time.monotonic()  # it was watching until now
                _last(queue)

    async def _wait(self) -> None:
        assert self.proc is not None
        code = await self.proc.wait()
        await asyncio.sleep(0.2)  # the last output still in the terminal
        with contextlib.suppress(OSError, ValueError):
            asyncio.get_running_loop().remove_reader(self.fd)
        self._readable_rest()
        with contextlib.suppress(OSError):
            os.close(self.fd)
        self.code = code
        self.ended_at = time.monotonic()
        self.done.set()
        for queue in list(self.viewers):
            _last(queue)

    def _readable_rest(self) -> None:
        with contextlib.suppress(OSError):
            while data := os.read(self.fd, 65536):
                self._push(data)

    async def write(self, data: bytes) -> None:
        while data and not self.done.is_set():
            try:
                data = data[os.write(self.fd, data) :]
            except BlockingIOError:
                await asyncio.sleep(0.01)

    def resize(self, cols: int, rows: int) -> None:
        if self.done.is_set():  # the descriptor is closed and its number may be someone else's
            return
        with contextlib.suppress(OSError):
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    async def end(self) -> None:
        if self.proc is None or self.done.is_set():
            return
        for sig in (signal.SIGHUP, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.proc.pid, sig)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(3):
                    await self.done.wait()
                    return

    def out(self) -> dict:
        return {
            "id": self.id,
            "agent": self.agent,
            "name": self.name,
            "number": self.number,
            "position": self.position,
            "started_at": self.started_at,
            "attached": bool(self.viewers),
            "ended": self.done.is_set(),
        }


class Server:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self._versions: tuple[float, dict] | None = None

    def _spec(self, agent: str, program: dict | None) -> dict:
        if program is not None:  # the owner's own program: kept by the app, started as `bash -c`
            return {"run": ["bash", "-c", program["command"]], "install": program.get("install")}
        if agent not in AGENTS:
            raise Refused("unknown_agent")
        return AGENTS[agent]

    async def start(self, agent: str, install: bool, program: dict | None = None) -> Session:
        spec = self._spec(agent, program)
        if install and not spec.get("install"):
            raise Refused("unknown_agent")
        if sum(not s.done.is_set() for s in self.sessions.values()) >= MAX_SESSIONS:
            raise Refused("too_many")
        if shutil.disk_usage(HOME).free < DISK_FLOOR:
            raise Refused("disk_full")
        command = list(spec["run"])
        if not install and shutil.which(command[0], path=_env()["PATH"]) is None:
            raise Refused("not_installed")
        if install:
            there = shutil.which(command[0], path=_env()["PATH"]) is not None
            command = ["bash", "-c", _install_script(spec["install"], command, there)]
        elif agent in INSTRUCTION_FILES:
            write_instructions(HOME, agent)
        (HOME / ".cache" / "tmp").mkdir(parents=True, exist_ok=True)
        mine = [s for s in self.sessions.values() if s.agent == agent]
        number = next(n for n in range(1, len(mine) + 2) if n not in {s.number for s in mine})
        position = max((s.position for s in self.sessions.values()), default=-1) + 1
        session = Session(agent, command, number, position)
        self.sessions[session.id] = session
        try:
            await session.start()
        except BaseException:
            del self.sessions[session.id]
            raise
        asyncio.create_task(self._forget(session))
        return session

    async def _forget(self, session: Session) -> None:
        await session.done.wait()
        self._versions = None  # an install may have changed them
        ended = sorted(
            (s for s in self.sessions.values() if s.done.is_set()), key=lambda s: s.ended_at
        )
        for old in ended[: max(0, len(ended) - KEEP_ENDED)]:
            self.sessions.pop(old.id, None)

    async def reap(self) -> None:
        """Ends the sessions nobody has watched for `LEFT_FOR`."""
        while True:
            await asyncio.sleep(60)
            now = time.monotonic()
            for session in list(self.sessions.values()):
                if (
                    not session.done.is_set()
                    and not session.viewers
                    and now - session.left_at > LEFT_FOR
                ):
                    await session.end()

    async def agents(self) -> dict:
        """Each program: installed, its version and whether OmniKrux is in its settings."""
        cached = self._versions
        # An install carries on in the same session, so nothing ends: look at what is installed now.
        if (
            cached
            and time.monotonic() - cached[0] < 60
            and all(
                (shutil.which(AGENTS[a]["run"][0], path=_env()["PATH"]) is not None)
                == f["installed"]
                for a, f in cached[1].items()
            )
        ):
            return cached[1]
        found = {}
        for agent in ("codex", "opencode"):
            version = await _version(AGENTS[agent]["version"])
            installed = shutil.which(AGENTS[agent]["run"][0], path=_env()["PATH"]) is not None
            found[agent] = {
                "installed": installed,
                "version": version,
                "connected": connected(HOME, agent),
            }
        self._versions = (time.monotonic(), found)
        return found

    def patch(self, sid: str, name: object, position: object) -> dict:
        session = self.sessions.get(sid)
        if session is None:
            raise Refused("not_found")
        if name is not None:
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= NAME_MAX
                or not name.isprintable()
            ):
                raise Refused("bad_name")
            session.name = name
        if position is not None:
            if type(position) is not int or position < 0:
                raise Refused("bad_request")
            # The page counts running tabs only: ended ones keep their place after them.
            by_place = sorted(self.sessions.values(), key=lambda s: s.position)
            order = [s for s in by_place if not s.done.is_set()]
            if session in order:
                order.remove(session)
                order.insert(min(position, len(order)), session)
            for index, item in enumerate(order + [s for s in by_place if s.done.is_set()]):
                item.position = index
        return {"ok": True}

    async def wipe(self) -> None:
        """Take-over: every process of the old owner gone, then their whole home."""
        for session in list(self.sessions.values()):
            await session.end()
        self.sessions.clear()
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(-1, signal.SIGKILL)  # anything they left running (never this process)
        wipe_home(HOME)
        self._versions = None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            ask = json.loads(await reader.readline())
            if not isinstance(ask, dict):
                raise TypeError
            op = ask.get("op")
            if op == "attach":
                await self._attach(ask.get("id"), reader, writer)
                return
            answer = await self._answer(op, ask)
        except Refused as exc:
            answer = {"error": str(exc)}
        except (ValueError, TypeError):
            answer = {"error": "bad_request"}
        except Exception as exc:  # noqa: BLE001 (said by type only: never what was typed)
            log.warning("request failed (%s)", type(exc).__name__)
            answer = {"error": "failed"}
        with contextlib.suppress(ConnectionError):
            writer.write(json.dumps(answer).encode() + b"\n")
            await writer.drain()
            writer.close()
        if answer.get("wiped"):
            os._exit(0)  # the container restarts empty: no process of the old owner survives

    async def _answer(self, op: object, ask: dict) -> dict:
        if op == "status":
            sessions = [s.out() for s in sorted(self.sessions.values(), key=lambda s: s.position)]
            return {"sessions": sessions, "agents": await self.agents()}
        if op == "start":
            program = ask.get("program")
            if program is not None and not (
                isinstance(program, dict) and isinstance(program.get("command"), str)
            ):
                raise Refused("bad_request")
            session = await self.start(str(ask.get("agent")), ask.get("install") is True, program)
            return {"id": session.id}
        if op == "patch":
            return self.patch(str(ask.get("id")), ask.get("name"), ask.get("position"))
        if op == "end":
            session = self.sessions.get(str(ask.get("id")))
            if session is None:
                raise Refused("not_found")
            await session.end()
            self.sessions.pop(session.id, None)  # its tab is closed: now it goes
            return {"ok": True}
        if op == "connect":
            write_mcp(HOME, str(ask.get("agent")), str(ask.get("token")))
            self._versions = None
            return {"ok": True}
        if op == "wipe":
            await self.wipe()
            return {"ok": True, "wiped": True}
        raise Refused("bad_request")

    async def _attach(self, sid: object, reader, writer) -> None:
        session = self.sessions.get(str(sid))
        if session is None:
            writer.write(b'{"error": "not_found"}\n')
            await writer.drain()
            writer.close()
            return
        queue: asyncio.Queue = asyncio.Queue(QUEUE_CHUNKS)
        queue.put_nowait(bytes(session.buffer))  # what came before, shown again
        if session.done.is_set():
            queue.put_nowait(None)  # an ended one: the output, then the end
        session.viewers.add(queue)
        writer.write(b'{"ok": true}\n')

        async def keys() -> None:
            while line := await reader.readline():
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    continue
                if isinstance(msg.get("in"), str):
                    await session.write(base64.b64decode(msg["in"]))
                elif isinstance(msg.get("cols"), int) and isinstance(msg.get("rows"), int):
                    session.resize(msg["cols"], msg["rows"])

        typing = asyncio.create_task(keys())
        try:
            while not typing.done():
                getting = asyncio.create_task(queue.get())
                await asyncio.wait((getting, typing), return_when=asyncio.FIRST_COMPLETED)
                if not getting.done():
                    getting.cancel()
                    break
                data = getting.result()
                if data is None:
                    break
                if data:
                    writer.write(json.dumps({"out": base64.b64encode(data).decode()}).encode())
                    writer.write(b"\n")
                    await writer.drain()
            if session.done.is_set():
                writer.write(json.dumps({"exit": session.code}).encode() + b"\n")
                await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            typing.cancel()
            session.viewers.discard(queue)
            if not session.viewers:
                session.left_at = time.monotonic()
            with contextlib.suppress(ConnectionError):
                writer.close()


async def _version(command: list[str]) -> str | None:
    if shutil.which(command[0], path=_env()["PATH"]) is None:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_env(),
            cwd=HOME,
        )
    except OSError:
        return None
    try:
        async with asyncio.timeout(15):
            out, _ = await proc.communicate()
    except TimeoutError:
        proc.kill()
        return None
    text = out.decode(errors="replace").strip().splitlines()
    return text[0][:100] if proc.returncode == 0 and text else None


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """localhost:8080 to the hub's public port, bytes as they are."""
    try:
        up_reader, up_writer = await asyncio.open_connection(*HUB)
    except OSError:
        writer.close()
        return

    async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError):
            while data := await src.read(65536):
                dst.write(data)
                await dst.drain()
        with contextlib.suppress(OSError):
            dst.close()

    await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # Not dumpable: the sessions run as this same user, and must not ptrace this server (a faked
    # wipe). Their own programs get it back on exec, so they are unaffected.
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE, 0
    shutil.rmtree(HOME / ".cache" / "tmp", ignore_errors=True)  # emptied when the container starts
    server = Server()
    terminals = await asyncio.start_server(server.handle, "0.0.0.0", PORT, limit=LINE_LIMIT)
    relay = await asyncio.start_server(_relay, "127.0.0.1", RELAY_PORT)
    log.info("agents-shell listening on %d", PORT)
    async with terminals, relay:
        await asyncio.gather(terminals.serve_forever(), relay.serve_forever(), server.reap())


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
