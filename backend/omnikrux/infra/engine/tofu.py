"""Runs OpenTofu in a fresh folder per run: the files `codegen.render` wrote, the state and the
provider lock file. The folder lives under the temp folder (a tmpfs in the image), so plain state
and the saved plan never reach a disk, and it is removed when the run ends."""

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen import (
    aws,
    azure,
    cloudflare,
    digitalocean,
    gcp,
    hetzner,
    oci,
    proxmox,
    vsphere,
)
from omnikrux.infra.engine import closed

PLAN_SECONDS = 20 * 60
SHOW_SECONDS = 5 * 60
# shortcut: one apply has the hub's one-hour credentials, longer applies fail; refresh mid-run later
APPLY_SECONDS = 90 * 60
STOP_SECONDS = 60  # after an interrupt, OpenTofu writes its state before it ends
MAX_LINE = 2000
STATE = "terraform.tfstate"
LOCK = ".terraform.lock.hcl"
PLANFILE = "omnikrux.tfplan"
BACKEND = "backend.tf"  # where a state in a bucket lives; OmniKrux writes it, never the user
PUSHED = "omnikrux-push.tfstate"
# OpenTofu only takes a provider from the cache when the lock file names its checksum, so each
# one a run verified is kept beside the cache and handed to the next run that has no lock.
LOCKS = ".omnikrux-locks"
NO_PROVIDER = (
    "Could not download the {name} provider. Check that this server has internet access, "
    "then retry."
)
NAMES = {"aws": "AWS", "azurerm": "Azure", "google": "Google Cloud", "oci": "Oracle Cloud",
         "hcloud": "Hetzner", "digitalocean": "DigitalOcean", "cloudflare": "Cloudflare",
         "proxmox": "Proxmox", "vsphere": "vSphere"}  # fmt: skip
# generated files quote the keys ("source" = ...), hand-written ones do not
_WANTED = re.compile(r'source"?\s*=\s*"([\w-]+/[\w-]+)"\s*,?\s*"?version"?\s*=\s*"([\w.-]+)"')
_BLOCK = re.compile(r'^provider "[^"]*?([\w-]+/[\w-]+)" \{\n.*?^\}\n', re.MULTILINE | re.DOTALL)
_VERSION = re.compile(r'^\s*version\s*=\s*"([\w.-]+)"', re.MULTILINE)
_UNREACHABLE = (
    "Failed to query available provider packages",
    "Failed to install provider",
    "could not query provider registry",
)
# the same headlines also report a wrong version or checksum: only these mean the network
_NETWORK = ("client.timeout", "dial tcp", "no such host", "connection refused", "tls handshake",
            "deadline exceeded", "i/o timeout", "unreachable")  # fmt: skip
# What a run inherits from the app: never its secret key or its join key.
KEEP_ENV = ("PATH", "SYSTEMROOT", "TZ", "TMPDIR", "TMP", "TEMP", "SSL_CERT_FILE", "SSL_CERT_DIR")


class TofuFailed(Exception):
    """A run failed: `message` is plain words, `key` the definition it failed on, if known."""

    def __init__(self, message: str, key: str | None = None, code: str = "run_failed") -> None:
        super().__init__(message)
        self.message = message
        self.key = key
        self.code = code


log = logging.getLogger(__name__)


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
    # plain output lines of the last init, fmt or state push
    plain: list[str] = field(default_factory=list, init=False)

    def __enter__(self) -> Self:
        self.folder = Path(tempfile.mkdtemp(prefix="omnikrux-run-"))
        self.env = run_env(self.folder, self.cache)
        for name, text in self.files.items():
            if "/" in name or "\\" in name or not name.endswith(".tf"):
                raise ValueError(f"unexpected file name {name!r}")
            # bytes, not text mode: on Windows that adds a CR per save, which OpenTofu rejects
            (self.folder / name).write_bytes(text.encode())
        if self.state:
            (self.folder / STATE).write_bytes(self.state)
        if self.lock_file:
            (self.folder / LOCK).write_bytes(self.lock_file.encode())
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
        seeded = [] if self.lock_file else [p for p in self._saved() if p.is_file()]
        if seeded:
            self.write(LOCK, "\n".join(p.read_text() for p in seeded).encode())
        self.plain = []
        try:
            await self._run(["init", "-input=false", "-no-color"], PLAN_SECONDS, plain=True)
        except TofuFailed:
            said = " ".join(" ".join(self.plain).split())
            if not any(words in said for words in _UNREACHABLE):
                raise
            for path in seeded:  # a saved entry that is wrong must not fail every later run
                path.unlink(missing_ok=True)
            if not any(words in said.lower() for words in _NETWORK):
                raise
            raise TofuFailed(
                NO_PROVIDER.format(name=self._provider_names()), code="no_provider"
            ) from None
        lock = self.read(LOCK)
        self.lock_file = lock.decode() if lock else self.lock_file
        self._remember()

    def _saved(self) -> list[Path]:
        """Where the lock entry of each provider these files ask for is kept."""
        wanted = sorted({pair for text in self.files.values() for pair in _WANTED.findall(text)})
        return [self.cache / LOCKS / f"{s.replace('/', '-')}-{v}.hcl" for s, v in wanted]

    def _remember(self) -> None:
        saved = {path.name: path for path in self._saved()}
        for block in _BLOCK.finditer(self.lock_file or ""):
            version = _VERSION.search(block.group(0))
            name = f"{block.group(1).replace('/', '-')}-{version.group(1)}.hcl" if version else ""
            if name not in saved or saved[name].exists():
                continue
            with contextlib.suppress(OSError):  # the next run then downloads again, no worse
                saved[name].parent.mkdir(parents=True, exist_ok=True)
                # own name per writer: two first runs must not fill one file together
                part = saved[name].with_name(f"{name}.{os.getpid()}.{id(self)}.part")
                part.write_text(block.group(0))
                part.replace(saved[name])

    def _provider_names(self) -> str:
        found = sorted(
            {s.split("/")[1] for t in self.files.values() for s, _ in _WANTED.findall(t)}
        )
        return " and ".join(NAMES.get(name, name) for name in found) or "cloud"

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

    async def pull(self) -> bytes:
        """The state as the backend holds it, decrypted."""
        return await self._capture(["state", "pull"])

    async def push(self, state: bytes) -> None:
        """Writes `state` to an empty backend; OpenTofu refuses to overwrite another lineage."""
        self.write(PUSHED, state)
        await self._run(["state", "push", PUSHED], PLAN_SECONDS, plain=True)

    async def apply(self, planfile: bytes) -> None:
        self.write(PLANFILE, planfile)
        try:
            await self._run(["apply", "-json", "-input=false", PLANFILE], APPLY_SECONDS)
        finally:  # the folder goes next: this save is the last chance
            # shortcut: a shutdown during the wait between tries loses a state that could not be
            # saved; keep the folder on disk if that is ever seen
            for _ in range(4):
                try:
                    await self._state_changed(last=True)
                    break
                except Exception:
                    log.exception("Saving the state failed, trying again")
                    await asyncio.sleep(2)
            else:
                await self._state_changed(last=True)

    async def _state_changed(self, last: bool = False) -> None:
        state = self.read(STATE)
        try:
            json.loads(state or b"null")
        except ValueError:
            return  # caught mid-write; the next save, at the latest after exit, has it whole
        if state and state != self.state:
            if self.on_state is not None:
                try:
                    await self.on_state(state)
                except Exception:
                    if last:
                        raise
                    log.warning("Saving the state failed, the next look tries again", exc_info=True)
                    return
            self.state = state  # only once saved

    def _env(self, args: list[str]) -> dict[str, str]:
        """After `init` (which needs the registry), a run whose logins all bring their own CA
        trusts nothing but those."""
        if args[0] == "init" or "OMNIKRUX_ONLY_CA" not in self.env:
            return self.env
        only = {"SSL_CERT_FILE": self.env["OMNIKRUX_ONLY_CA"]}
        return self.env | only | {"SSL_CERT_DIR": str(self.folder / "no-certificates")}

    def _start(self, args: list[str]) -> tuple[list[str], dict[str, str]]:
        """The command and environment OpenTofu starts with: closed in to this run's folder
        and the provider cache where Linux can (closed.py)."""
        env = self._env(args)
        if not closed.lockable():
            return [self.tofu, *args], env
        tofu = shutil.which(self.tofu, path=env.get("PATH"))
        if tofu is None:
            raise FileNotFoundError(self.tofu)
        self.cache.mkdir(parents=True, exist_ok=True)  # only what exists can be opened
        read = ["/usr", "/lib", "/bin", "/sbin", "/etc", "/app", "/dev/urandom", "/dev/random"]
        read.append(os.path.dirname(os.path.realpath(tofu)))
        for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
            read += [path for path in env.get(name, "").split(os.pathsep) if path]
        write = [str(self.folder), str(self.cache), "/dev/null"]
        # OpenTofu and its providers talk over a socket in the temp folder; /tmp is closed
        return closed.command(write, read, [tofu, *args]), env | {"TMPDIR": str(self.folder)}

    async def _capture(self, args: list[str]) -> bytes:
        argv, env = self._start(args)
        process = await asyncio.create_subprocess_exec(
            *argv, cwd=self.folder, env=env,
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
            argv, env = self._start(args)
            self.process = await asyncio.create_subprocess_exec(
                *argv, cwd=self.folder, env=env,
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
                self.plain.append(text[:MAX_LINE])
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


def backend(place: dict, s3_endpoint: str | None = None) -> str:
    """The backend block of a state in a bucket. Its values were checked when the place was
    chosen (no `$`, no quotes); json.dumps writes them as HCL strings."""
    q = json.dumps
    if place["kind"] == "s3":
        lines = [
            f"bucket = {q(place['bucket'])}", f"key = {q(place['key'])}",
            f"region = {q(place['region'])}", "use_lockfile = true", "encrypt = true",
        ]  # fmt: skip
        if s3_endpoint:  # a local fake AWS (OMNIKRUX_CLOUD_ENDPOINTS)
            lines += [
                f"endpoints = {{ s3 = {q(s3_endpoint)} }}", "use_path_style = true",
                "skip_credentials_validation = true", "skip_requesting_account_id = true",
                "skip_metadata_api_check = true", "skip_region_validation = true",
            ]  # fmt: skip
    elif place["kind"] == "gcs":  # the token comes as GOOGLE_OAUTH_ACCESS_TOKEN, never written
        lines = [f"bucket = {q(place['bucket'])}", f"prefix = {q(place['key'])}"]
    elif place["kind"] == "oci":  # OpenTofu has no OCI backend: the S3-compatible endpoint
        url = s3_endpoint or compat_url(CloudEndpoints(), place)
        # shortcut: no use_lockfile, OmniKrux's own runs are one at a time per environment
        # (runs.claim); add it once OCI's S3 API is checked to honour conditional writes
        lines = [
            f"bucket = {q(place['bucket'])}", f"key = {q(place['key'])}",
            f"region = {q(place['region'])}", f"endpoints = {{ s3 = {q(url)} }}",
            "use_path_style = true", "skip_region_validation = true",
            "skip_credentials_validation = true", "skip_requesting_account_id = true",
            "skip_metadata_api_check = true", "skip_s3_checksum = true",
        ]  # fmt: skip
    else:
        lines = [
            f"resource_group_name = {q(place['resource_group'])}",
            f"storage_account_name = {q(place['storage_account'])}",
            f"container_name = {q(place['container'])}", f"key = {q(place['key'])}",
        ]  # fmt: skip
    body = "".join(f"    {line}\n" for line in lines)
    kind = "s3" if place["kind"] == "oci" else place["kind"]
    return f'terraform {{\n  backend "{kind}" {{\n{body}  }}\n}}\n'


def compat_url(endpoints: CloudEndpoints, place: dict) -> str:
    """OCI's S3-compatible endpoint of an Oracle bucket, by its namespace and region."""
    return endpoints.url("oci_s3", place["region"]).replace("{namespace}", place["namespace"])


def encryption(passphrase: str, *, migrate: bool = False) -> str:
    """OpenTofu state encryption, given as TF_ENCRYPTION so the key never lands in a file.
    `migrate` also reads a plain state, only while a move pushes one in."""
    plain = 'method "unencrypted" "migrate" {}\n' if migrate else ""
    fallback = "  fallback {\n    method = method.unencrypted.migrate\n  }\n" if migrate else ""
    return (
        f'key_provider "pbkdf2" "omnikrux" {{\n  passphrase = {json.dumps(passphrase)}\n}}\n'
        'method "aes_gcm" "omnikrux" {\n  keys = key_provider.pbkdf2.omnikrux\n}\n'
        f"{plain}state {{\n  method = method.aes_gcm.omnikrux\n"
        f"  enforced = {'false' if migrate else 'true'}\n{fallback}}}\n"
    )


_HCL_HEREDOC = re.compile(r"<<-?\s*([^\W\d][\w-]*)")


def strip_comments(text: str) -> str:
    """The code without `#`, `//` and `/* */` comments (each becomes one space), keeping
    double-quoted strings and heredocs whole: OpenTofu reads `data /**/ "x"` as `data "x"`."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif (m := _HCL_HEREDOC.match(text, i)) and c == "<":
            end = re.compile(rf"(?m)^[ \t]*{m.group(1)}[ \t]*$").search(text, m.end())
            j = end.end() if end else n
            out.append(text[i:j])
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c == "#" or text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        else:
            out.append(c)
            i += 1
    return "".join(out)


# Functions that read a file of the server, or run a text that could.
READS = r"file\w*|templatefile|templatestring|abspath|pathexpand"
# Arguments that name a file to read or upload, whatever the resource.
FILE_ARGS = (
    "content_file|zip_deploy_file|zip_file|config_bundle|local_ovf_path"
    "|job_artifact|model_artifact|pipeline_step_artifact|model_group_artifact"
    "|model_custom_metadatum_artifact|model_defined_metadatum_artifact|activation_file"
    "|import_custom_content_file|import_details_file|input_body_source_path"
    "|register_lookup_file|append_lookup_file|update_lookup_file"
)
# A comment right after one of these words: only somebody hiding code writes that. Looked for
# in the raw text, so it needs no reading of strings.
_WORD_START = r"(?:(?<![\w./-])|(?<=\*/))"
GLUED = re.compile(
    _WORD_START + r"(?:module|provisioner|terraform|provider|resource|data|ephemeral|dynamic)[ \t]*"
    r'(?:(?:"[^"\n]*"|[\w-]+)[ \t]*)?(?:/\*|//|#)'
    rf"|\b(?:{READS}|nonsensitive)\s*(?:/\*|//|#)"  # a function may follow - or /
    # `provider ::` cut by a comment. Looked for at the `::`, "provider" ends ordinary comments
    r"|(?:^|\*/)[ \t\r]*::"
    # an argument that names a file: a comment before its `=` hides it once a string is misread
    r"|(?:^|\{|\*/)[ \t\r]*"
    rf"(?:source|source_dir|source_file|filename|{FILE_ARGS})[ \t]*(?:/\*|//|#)",
    re.MULTILINE,
)
PROVIDER_FUNCTION = re.compile(r"provider\s*::")
# OpenTofu reads "\\u0061ws_s3_object" as that name, no check here would
ESCAPED_LABEL = re.compile(r'(?<![\w.-])(?:resource|data|ephemeral|dynamic)\s*"[^"\n]*\\')
# Types whose file argument can be an object key, written in too many ways to look for.
FILE_TYPES = (
    "cloudflare_workers_script", "cloudflare_worker_version",
    "cloudflare_cloudforce_one_request_asset", "proxmox_virtual_environment_file",
    "proxmox_file", "vsphere_file", "vsphere_content_library_item", "vsphere_ovf_vm_template",
    "oci_resourcemanager_stack_tf_state",  # writes a file of the server
)  # fmt: skip
# Types that read a file through `source` or `filename`; pushed code can't give them one.
PUSHED_FILE_TYPES = (
    "aws_s3_object", "aws_s3_bucket_object", "aws_lambda_function", "aws_lambda_layer_version",
    "aws_connect_contact_flow", "aws_connect_contact_flow_module",
    "aws_rds_custom_db_engine_version", "azurerm_storage_blob", "azurerm_storage_share_file",
    "google_storage_bucket_object", "digitalocean_spaces_bucket_object",
    "oci_objectstorage_object", "oci_generic_artifacts_content_artifact_by_path",
)  # fmt: skip


def found_lines(files: dict[str, str], pattern: re.Pattern) -> Counter:
    """The whole line(s) of each match, spaces squeezed: code may keep a line, never add one."""
    out = Counter()
    for text in files.values():
        done = -1  # a line is taken once, however many matches it holds
        for m in pattern.finditer(text):
            if m.end() <= done:
                continue
            done = text.find("\n", m.end())
            done = done if done >= 0 else len(text)
            out[" ".join(text[text.rfind("\n", 0, m.start()) + 1 : done].split())] += 1
    return out


def file_blocks(
    files: dict[str, str], types: tuple[str, ...], kinds: str = "resource|data|ephemeral"
) -> Counter:
    """Every whole block of these types, spaces squeezed. A block ends at a `}` alone at the
    start of a line, outside a heredoc; without one it runs to the end of the file."""
    head = re.compile(rf'(?<![\w."-])(?:{kinds})(?:\s+|\s*(?="))"?(?:{"|".join(types)})\b')
    out = Counter()
    for text in files.values():
        done = 0  # a head inside the last block is already in it
        for m in head.finditer(text):
            if m.start() < done:
                continue
            marker, at = None, m.start()
            while at < len(text):
                end = text.find("\n", at)
                end = end if end >= 0 else len(text)
                line, at = text[at:end], end + 1
                if marker:
                    marker = None if line.strip() == marker else marker
                elif heredoc := _HCL_HEREDOC.search(line):
                    marker = heredoc.group(1)
                elif line.rstrip() == "}":
                    break
            done = at
            out[" ".join(text[m.start() : at].split())] += 1
    return out


SETTINGS = re.compile(r'(?<![\w."-])(terraform|provider)\s*(?:("[^"]*"|[\w-]+)\s*)?\{')


def settings(files: dict[str, str]) -> set[str]:
    """Every terraform and provider block, spaces squeezed."""
    found = set()
    for text in files.values():
        done = 0
        for match in SETTINGS.finditer(text):
            if match.start() < done:
                continue
            depth, end = 0, match.end() - 1
            for end in range(match.end() - 1, len(text)):
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                if depth == 0:
                    break
            done = end + 1
            found.add(" ".join(text[match.start() : done].split()))
    return found


# The only providers a plan may install (OpenTofu refuses every other, however the code is
# written): the clouds the codegen writes, plus helpers that run no program and read no file.
ALLOWED_PROVIDERS = [
    f"registry.opentofu.org/{source}"
    for source in (
        *(m.SOURCE for m in (aws, azure, cloudflare, digitalocean, gcp, hetzner, oci, proxmox, vsphere)),
        "hashicorp/random", "hashicorp/tls", "hashicorp/time",
    )
]  # fmt: skip


def run_env(folder: Path, cache: Path) -> dict[str, str]:
    """A clean environment: HOME is the run folder, so no cloud login on this machine is used."""
    env = {name: os.environ[name] for name in KEEP_ENV if name in os.environ}
    rc = folder / "omnikrux.tofurc"  # not a .tf name, so tofu never reads it as code
    include = ", ".join(json.dumps(p) for p in ALLOWED_PROVIDERS)
    # no OSError suppressed: a run without the limit must fail, not install any provider
    rc.write_text(f"provider_installation {{\n  direct {{\n    include = [{include}]\n  }}\n}}\n")
    return env | {
        "TF_CLI_CONFIG_FILE": str(rc),
        "HOME": str(folder),
        "APPDATA": str(folder),
        "TF_HOME_OVERRIDE": str(folder),  # the oci provider reads the OS home, not HOME
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "TF_PLUGIN_CACHE_DIR": str(cache),
        # the registry is asked only on a first download; its defaults give up after 10 s
        "TF_REGISTRY_CLIENT_TIMEOUT": "30",
        "TF_REGISTRY_DISCOVERY_RETRY": "3",
    }
