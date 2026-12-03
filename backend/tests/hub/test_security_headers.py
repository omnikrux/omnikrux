"""SA-6: no other site may frame the console."""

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
