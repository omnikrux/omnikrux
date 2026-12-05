"""SA-6: no other site may frame the console."""

import base64
import hashlib

from fastapi.testclient import TestClient

from omnikrux.config import Settings
from omnikrux.hub.main import create_app
from tests.hub.split import HUB_KEYS


def test_every_answer_refuses_framing(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>OmniKrux</title>", encoding="utf-8")
    settings = Settings(data_dir=tmp_path, kubeconfig="", static_dir=static, **HUB_KEYS)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        for path in ("/", "/api/health", "/api/nothing-here"):
            r = client.get(path)
            assert r.headers["x-frame-options"] == "DENY", path
            assert "frame-ancestors 'none'" in r.headers["content-security-policy"], path
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["referrer-policy"] == "no-referrer"
        assert client.get("/").status_code == 200


def test_the_policy_lets_the_built_page_run(tmp_path):
    """The import map is an inline script and the shell's fonts are data: URLs; a policy that
    blocks them leaves every app unable to load React."""
    static = tmp_path / "static"
    static.mkdir()
    imports = '{"imports":{"react":"/assets/shared-react.js"}}'
    page = f'<!doctype html><script type="importmap">{imports}</script><title>x</title>'
    (static / "index.html").write_text(page, encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(imports.encode()).digest()).decode()
    settings = Settings(data_dir=tmp_path, kubeconfig="", static_dir=static, **HUB_KEYS)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        policy = client.get("/").headers["content-security-policy"]
    directives = {part.split()[0]: part.split()[1:] for part in policy.split("; ")}
    assert directives["script-src"] == ["'self'", f"'sha256-{digest}'"]
    assert "data:" in directives["font-src"]
    assert "'unsafe-inline'" not in directives["script-src"]


def test_the_hash_uses_line_feeds_because_browsers_normalize_windows_line_ends(tmp_path):
    """A page built on Windows keeps CRLF inside the inline script; the browser turns CRLF into LF before it hashes."""
    static = tmp_path / "static"
    static.mkdir()
    body = "\r\n  var a = 1;\r\n  var b = 2;\r\n"
    (static / "index.html").write_bytes(f"<!doctype html><script>{body}</script>".encode())
    digest = base64.b64encode(hashlib.sha256(body.replace("\r\n", "\n").encode()).digest()).decode()
    settings = Settings(data_dir=tmp_path, kubeconfig="", static_dir=static, **HUB_KEYS)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert f"'sha256-{digest}'" in client.get("/").headers["content-security-policy"]


def test_health_ignores_allowed_hosts(tmp_path):
    """The container's health check calls 127.0.0.1 whatever OMNIKRUX_ALLOWED_HOSTS says."""
    settings = Settings(
        data_dir=tmp_path, kubeconfig="", allowed_hosts=["omnikrux.example"], **HUB_KEYS
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8080") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/clusters").status_code == 400
