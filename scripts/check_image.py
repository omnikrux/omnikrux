"""Content checks for one saved image (docker save): used by scripts/check-image.sh.

    python check_image.py IMAGE.tar

Exit 0 clean, 1 findings (printed as `FINDING <what>: <where>`, never the content), 2 could not run.
Every layer is read, so a file deleted in a later layer is still found. To forbid more, add to the
lists below.
"""

import fnmatch
import json
import re
import sys
import tarfile

# Names matched on the file's own name, anywhere in the image.
BAD_NAMES = [
    ".env", ".env.*", "*.env", ".npmrc", ".pypirc", ".netrc", "kubeconfig", "*.kubeconfig",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "*.key", "*.p12", "*.pfx", "*.jks",
    "*.db", "*.sqlite", "*.sqlite3", "*.map", ".DS_Store", ".git",
]  # fmt: skip
# Folder names: any file below one of them.
BAD_DIRS = [".git", ".aws", ".azure", ".docker", ".kube", ".ssh", ".npm", ".cache", ".pytest_cache"]
# Package caches by path (fnmatch on the whole path).
BAD_PATHS = ["var/cache/apk/*", "*/pip/cache/*", "*/node_modules/.cache/*", "root/.cache/*"]
# OmniKrux's own files: the content checks and the tests and docs rules apply here only.
OWN = ("app/backend/", "app/static/", "app/ui/", "opt/agents/")
OWN_BAD_DIRS = ["tests", "docs"]
KEY_BLOCK = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
HOME_PATH = re.compile(rb"/Users/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\|/home/(?!agent\b)[A-Za-z0-9._-]+")
# In environment, labels and history: a secret-like name with a value, or a known token shape.
# GPG_KEY is the Python base image's public signing key.
SECRET_NAME = re.compile(r"\b(?!GPG_KEY=)([A-Z0-9_]*(PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL)[A-Z0-9_]*)=(\S+)", re.I)
TOKEN_SHAPE = re.compile(r"://[^/\s:@]+:[^/\s@]+@|sk-ant-\w{10,}|ghp_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|xox[bap]-[\w-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")
MAX_READ = 8 * 1024 * 1024
WANT_UID = {"10001", "10001:10001"}


def path_finding(path: str) -> str | None:
    parts = path.strip("/").split("/")
    name = parts[-1]
    if any(fnmatch.fnmatch(name, p) for p in BAD_NAMES):
        return "forbidden file"
    if any(d in parts[:-1] for d in BAD_DIRS):
        return "forbidden folder"
    if any(fnmatch.fnmatch(path, p) for p in BAD_PATHS):
        return "package cache"
    if path.startswith(OWN) and any(d in parts[:-1] for d in OWN_BAD_DIRS):
        return "tests or docs in the image"
    return None


def config_findings(cfg: dict) -> list[str]:
    found = []
    c = cfg.get("config") or {}
    if str(c.get("User", "")) not in WANT_UID:
        found.append("user is not uid 10001: image config")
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


def check(image_tar: str) -> list[str]:
    found = []
    with tarfile.open(image_tar) as img:
        manifest = json.load(img.extractfile("manifest.json"))[0]
        found += config_findings(json.load(img.extractfile(manifest["Config"])))
        for layer in manifest["Layers"]:
            with tarfile.open(fileobj=img.extractfile(layer), mode="r:*") as lt:
                for m in lt:
                    if not m.isfile():
                        continue
                    path = m.name.removeprefix("./").lstrip("/")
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
    return sorted(set(found))


if __name__ == "__main__":
    try:
        findings = check(sys.argv[1])
    except (OSError, KeyError, ValueError, IndexError, tarfile.TarError) as e:
        print(f"ERROR could not read the image: {type(e).__name__}", file=sys.stderr)
        sys.exit(2)
    for f in findings:
        print("FINDING", f)
    sys.exit(1 if findings else 0)
