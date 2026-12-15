"""cosign runs: is this image signed by someone we accept, and does it carry SLSA provenance."""

import base64
import json
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path

from cryptography import x509

from omnikrux.secops.imagefacts import ImageRef, Signature
from omnikrux.secops.tools import ToolError, child_env, run
from omnikrux.secops.tools.trivy import ref_text

COSIGN = "cosign"
_NO_SIG = re.compile(
    r"no signatures found|no matching signatures|no signatures associated|MANIFEST_UNKNOWN|NAME_UNKNOWN|not found",
    re.IGNORECASE,
)
_UNREACHABLE = re.compile(
    r"UNAUTHORIZED|DENIED|unauthorized|forbidden|no such host|connection|timeout|dial tcp|TOOMANYREQUESTS",
    re.IGNORECASE,
)


def parse_signer(out: str) -> tuple[str, str]:
    """(identity, issuer) of the first signature in `cosign verify --output json`; empty for a key."""
    try:
        for entry in json.loads(out):
            opt = entry.get("optional") or {}
            if opt.get("Subject") or opt.get("Issuer"):
                return opt.get("Subject", ""), opt.get("Issuer", "")
    except (ValueError, AttributeError, TypeError):
        pass
    return "", ""


def parse_bundle_identity(out: str) -> str:
    """The workflow identity (certificate SAN) from `cosign download signature` bundle lines.
    cosign 3's verify JSON leaves it out, the signing certificate in the bundle has it."""
    for line in out.splitlines():
        try:
            der = base64.b64decode(
                json.loads(line)["verificationMaterial"]["certificate"]["rawBytes"]
            )
            san = x509.load_der_x509_certificate(der).extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            )
            return next(iter(san.value.get_values_for_type(x509.UniformResourceIdentifier)), "")
        except (ValueError, KeyError, TypeError, x509.ExtensionNotFound):
            continue
    return ""


def _docker_config(root: Path, registry: str, auth: tuple[str, str]) -> None:
    host = (
        "https://index.docker.io/v1/" if registry in ("docker.io", "index.docker.io") else registry
    )
    token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    cfg = root / "config.json"
    cfg.touch(mode=0o600)
    cfg.write_text(json.dumps({"auths": {host: {"auth": token}}}))


async def verify(
    ref: ImageRef,
    keys: Sequence[tuple[str, bytes]],
    identities: Sequence[tuple[str, str]],
    auth: tuple[str, str] | None,
) -> Signature:
    target = ref_text(ref)
    # mkdtemp is 0700; the login file and the public keys are deleted with it.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        extra: dict[str, str] = {}
        if auth:
            _docker_config(root, ref.registry, auth)
            extra["DOCKER_CONFIG"] = str(root)
        env = child_env(extra)
        secrets = tuple(auth) if auth else ()

        async def cosign(*argv: str) -> tuple[int, str, str]:
            return await run([COSIGN, *argv, target], env, 90, secrets)

        key_files = []
        for i, (name, pem) in enumerate(keys):
            f = root / f"key{i}.pub"
            f.write_bytes(pem)
            key_files.append((name, f))
        # (state, signer, issuer, args for verify and verify-attestation)
        tries = [("ours_key", n, "", ["--key", str(f)]) for n, f in key_files] + [
            (
                "ours_keyless",
                "",
                iss,
                ["--certificate-identity-regexp", rx, "--certificate-oidc-issuer", iss],
            )
            for iss, rx in identities
        ]
        problems: list[str] = []
        try:
            for state, name, issuer, args in tries:
                code, out, err = await cosign("verify", "--output", "json", *args)
                if code == 0:
                    who, iss = parse_signer(out)
                    if not who and not name:
                        who = await _identity(cosign)
                    prov = await _provenance(cosign, args)
                    return Signature(state, who or name, iss or issuer, prov)  # type: ignore[arg-type]
                if _UNREACHABLE.search(err) and not _NO_SIG.search(err):
                    problems.append(err)
            if problems:
                return Signature(
                    "not_checked", note=f"The registry did not answer cosign: {problems[0]}"
                )
            # Nobody we accept: is it signed at all? Any keyless signature, then any stored signature.
            code, out, _ = await cosign(
                "verify",
                "--output",
                "json",
                "--certificate-identity-regexp",
                ".*",
                "--certificate-oidc-issuer-regexp",
                ".*",
            )
            if code == 0:
                who, iss = parse_signer(out)
                return Signature("other", who, iss)
            code, out, err = await cosign("download", "signature")
            if code == 0 and out.strip():
                return Signature("other")
            if code and _UNREACHABLE.search(err) and not _NO_SIG.search(err):
                return Signature("not_checked", note=f"The registry did not answer cosign: {err}")
            return Signature("unsigned")
        except ToolError as e:
            return Signature("not_checked", note=e.message)


async def _identity(cosign) -> str:
    try:
        code, out, _ = await cosign("download", "signature")
    except ToolError:
        return ""
    return parse_bundle_identity(out) if code == 0 else ""


async def _provenance(cosign, args: list[str]) -> bool | None:
    for kind in ("slsaprovenance", "slsaprovenance1"):
        try:
            code, _, _ = await cosign("verify-attestation", "--type", kind, *args)
        except ToolError:
            return None
        if code == 0:
            return True
    return False
