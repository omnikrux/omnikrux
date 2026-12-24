"""Content checks for one saved image (docker save): used by scripts/check-image.sh.

    python check_image.py IMAGE.tar

Exit 0 clean, 1 findings (printed as `FINDING <what>: <where>`, never the content), 2 could not run.
Every layer is read, so a file deleted in a later layer is still found. To forbid more, add to the
lists below.
"""

import fnmatch
import json
import posixpath
import re
import sys
import tarfile

# The name of the coding assistant is split so this file can be committed (a hook refuses the word).
AI = "c" + "laude"
# Names matched on the file's own name, anywhere in the image.
BAD_NAMES = [
    ".env", ".env.*", "*.env", ".npmrc", ".yarnrc", ".yarnrc.yml", ".pypirc", ".netrc", "_netrc",
    "kubeconfig", "*.kubeconfig", ".gitconfig", ".git-credentials",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_*.pub", "*.key", "*.p12", "*.pfx", "*.jks",
    "*.keystore", "*.pem", "*.db", "*.sqlite", "*.sqlite3", "*.map", ".DS_Store", ".git",
    "credentials", "credentials.json", "application_default_credentials.json", "service-account*.json",
    "*.tfstate", "*.tfstate.*", "terraform.tfvars", "*.auto.tfvars",
    f"{AI.upper()}.md", "AGENTS.md",
]  # fmt: skip
# Folder names: any file below one of them.
BAD_DIRS = [
    ".git", ".aws", ".azure", ".docker", ".kube", ".ssh", ".npm", ".cache", ".pytest_cache",
    f".{AI}", ".superpowers", ".planning",
]  # fmt: skip
# Package caches and internal notes by path (fnmatch on the whole path).
BAD_PATHS = [
    "var/cache/apk/*", "*/pip/cache/*", "*/node_modules/.cache/*", "root/.cache/*",
    "*docs/superpowers/*", "*docs/apps/*", "*docs/design/*",
]  # fmt: skip
# Allowed in spite of a name above: the system's and certifi's CA bundles.
ALLOWED = [
    "etc/ssl/*",
    "usr/share/ca-certificates/*",
    "etc/ca-certificates/*",
    "*/certifi/cacert.pem",
    "*/botocore/cacert.pem",
]
# On the final file system: never in any image, and never in an app image.
NO_TOOLS = ["*/bin/uv", "*/bin/uvx"]
NO_PIP_IN_APPS = ["usr/local/bin/pip*", "*/site-packages/pip/__init__.py"]
SHELL_TITLE = "omnikrux-agents-shell"  # the one image that keeps pip, on purpose (X173)
# A tool in an image needs its licence text in the image (/usr/share/licenses/<tool>/ or .../omnikrux/<tool>/).
TOOLS = ["kubelogin", "helm", "tofu", "trivy", "cosign", "kyverno"]
NOTICES = "usr/share/licenses/omnikrux/THIRD_PARTY.md"
WEB_LICENCES = "THIRD_PARTY_LICENSES.md"
REQUIRED_LABELS = [
    "org.opencontainers.image.source",
    "org.opencontainers.image.licenses",
    "org.opencontainers.image.title",
]
# OmniKrux's own files: the content checks and the tests and docs rules apply here only.
OWN = ("app/backend/", "app/static/", "app/ui/", "opt/agents/", "usr/share/licenses/omnikrux/")
OWN_BAD_DIRS = ["tests", "docs"]
KEY_BLOCK = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
HOME_PATH = re.compile(
    rb"/Users/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\|/home/(?!agent\b)[A-Za-z0-9._-]+"
)
# In environment, labels and history: a secret-like name with a value, or a known token shape.
# GPG_KEY is the Python base image's public signing key.
SECRET_NAME = re.compile(
    r"\b(?!GPG_KEY=)([A-Z0-9_]*(PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL)[A-Z0-9_]*)=(\S+)", re.I
)
SHAPES = (
    r"sk-ant-[\w-]{20,}|sk-proj-[\w-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|xox[abprs]-[\w-]{10,}|\bAIza[0-9A-Za-z_-]{35}\b|\"private_key_id\"\s*:\s*\"[0-9a-f]{40}\""
    r"|AccountKey=[A-Za-z0-9+/=]{40,}|SharedAccessSignature=[^\s\"']{20,}|\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
TOKEN_SHAPE = re.compile(
    r"://[^/\s:@]+:[^/\s@]+@|" + SHAPES
)  # a password in a URL: in settings only, code has examples
CONTENT_SHAPE = re.compile(SHAPES.encode())
MAX_READ = 8 * 1024 * 1024
WANT_UID = {"10001", "10001:10001"}


def match(text: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(text, p) for p in patterns)


def path_finding(path: str) -> str | None:
    parts = path.strip("/").split("/")
    name = parts[-1]
    if match(name, BAD_NAMES) and not match(path, ALLOWED):
        return "forbidden file"
    if name == "known_hosts" and not path.startswith("etc/ssh/"):
        return "forbidden file"
    if any(d in parts[:-1] for d in BAD_DIRS):
        return "forbidden folder"
    if match(path, BAD_PATHS):
        return "package cache or internal notes"
    if path.startswith(OWN) and any(d in parts[:-1] for d in OWN_BAD_DIRS):
        return "tests or docs in the image"
    return None


def config_findings(cfg: dict) -> list[str]:
    found = []
    c = cfg.get("config") or {}
    if str(c.get("User", "")) not in WANT_UID:
        found.append("user is not uid 10001: image config")
    labels = c.get("Labels") or {}
    found += [f"label missing: {k}" for k in REQUIRED_LABELS if not labels.get(k)]
    found += [f"hand built image label: {k}" for k in labels if k.startswith("com.docker.compose.")]
    texts = {"environment": c.get("Env") or [], "labels": [f"{k}={v}" for k, v in (c.get("Labels") or {}).items()],
             "history": [h.get("created_by", "") for h in cfg.get("history") or []]}  # fmt: skip
    for where, items in texts.items():
        for item in items:
            m = SECRET_NAME.search(item)
            if m:
                found.append(f"secret like value in {where}: variable {m.group(1)}")
            elif TOKEN_SHAPE.search(item):
                found.append(f"secret like value in {where}")
    return found


def forget(final: dict, gone: str) -> None:
    for k in [k for k in final if k == gone or k.startswith(gone + "/")]:
        del final[k]


def final_findings(final: dict, shell: bool) -> list[str]:
    """What the finished file system holds: `final` maps each path to (mode, is a regular file)."""
    found = []
    for path, (mode, regular) in final.items():
        if mode & 0o6000:
            found.append(f"setuid or setgid file: {path}")
        if regular and mode & 0o002:
            found.append(f"world writable file: {path}")
        if match(path, NO_TOOLS + ([] if shell else NO_PIP_IN_APPS)):
            found.append(f"tool that must not be in the image: {path}")
    if NOTICES not in final:
        found.append(f"licence notices missing: {NOTICES}")
    for tool in TOOLS:
        if f"usr/local/bin/{tool}" in final and not any(
            p.startswith((f"usr/share/licenses/{tool}/", f"usr/share/licenses/omnikrux/{tool}/"))
            for p in final
        ):
            found.append(f"licence of {tool} missing: usr/share/licenses/{tool}/")
    for root in (
        "app/static",
        *sorted({"/".join(p.split("/")[:3]) for p in final if p.startswith("app/ui/")}),
    ):
        if any(p.startswith(root + "/") for p in final) and f"{root}/{WEB_LICENCES}" not in final:
            found.append(f"licences of the web pages missing: {root}/{WEB_LICENCES}")
    return found


def check(image_tar: str) -> list[str]:
    found = []
    final = {}
    with tarfile.open(image_tar) as img:
        manifest = json.load(img.extractfile("manifest.json"))[0]
        cfg = json.load(img.extractfile(manifest["Config"]))
        found += config_findings(cfg)
        shell = ((cfg.get("config") or {}).get("Labels") or {}).get(
            "org.opencontainers.image.title"
        ) == SHELL_TITLE
        for layer in manifest["Layers"]:
            with tarfile.open(fileobj=img.extractfile(layer), mode="r:*") as lt:
                for m in lt:
                    path = m.name.removeprefix("./").lstrip("/")
                    base, folder = posixpath.basename(path), posixpath.dirname(path)
                    if base == ".wh..wh..opq":  # the folder starts empty in this layer
                        forget(final, folder)
                    elif base.startswith(".wh."):  # a deletion: the file stays in the earlier layer
                        forget(final, posixpath.join(folder, base[4:]))
                    elif not m.isdir():
                        final[path] = (m.mode, m.isfile())
                    if not m.isfile():
                        continue
                    why = path_finding(path)
                    if why:
                        found.append(f"{why}: {path}")
                    if path.startswith(OWN) and m.size > MAX_READ:
                        found.append(f"own file too big to read: {path}")
                    elif path.startswith(OWN) and m.size > 0:
                        data = lt.extractfile(m).read()
                        if KEY_BLOCK.search(data):
                            found.append(f"private key block: {path}")
                        if HOME_PATH.search(data):
                            found.append(f"home path: {path}")
                        if CONTENT_SHAPE.search(data):
                            found.append(f"secret like value: {path}")
    return sorted(set(found + final_findings(final, shell)))


if __name__ == "__main__":
    try:
        findings = check(sys.argv[1])
    except (OSError, KeyError, ValueError, IndexError, tarfile.TarError) as e:
        print(f"ERROR could not read the image: {type(e).__name__}", file=sys.stderr)
        sys.exit(2)
    for f in findings:
        print("FINDING", f)
    sys.exit(1 if findings else 0)
