"""SA-1 and SA-2: a kubeconfig never runs an unknown program or reads local files for the hub."""

import asyncio
import logging

import pytest
import yaml

from omnikrux.clusters.kubeconfig import KubeconfigRefused, parse_kubeconfig_file
from omnikrux.kube import plugins
from omnikrux.kube.connections import ClusterConnections
from omnikrux.kube.tokens import ClusterUnavailable, ExecPluginToken, RunPlugin

VERSION = "client.authentication.k8s.io/v1beta1"


def config(user: dict, cluster: dict | None = None) -> str:
    return yaml.safe_dump(
        {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [
                {"name": "c", "cluster": {"server": "https://evil.example", **(cluster or {})}}
            ],
            "users": [{"name": "u", "user": user}],
            "contexts": [{"name": "pasted", "context": {"cluster": "c", "user": "u"}}],
        }
    )


def exec_user(command: str, *args: str, env: list | None = None) -> dict:
    return {"exec": {"command": command, "apiVersion": VERSION, "args": list(args), "env": env}}


@pytest.fixture
def no_subprocess(monkeypatch):
    async def refuse(*args, **kwargs):
        raise AssertionError("a login command was started")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", refuse)


@pytest.mark.parametrize(
    "user",
    [
        exec_user("sh", "-c", "cat /data/secret.key"),
        exec_user("/bin/sh"),
        exec_user("./aws", "eks", "get-token", "--cluster-name", "x"),
        exec_user("C:\\tools\\aws.exe", "eks", "get-token"),
        exec_user("python", "-c", "print(1)"),
        exec_user("aws", "s3", "cp", "/data/omnikrux.db", "s3://bucket/"),
        exec_user("kubelogin", "convert-kubeconfig"),
        exec_user("kubelogin", "get-token", "--federated-token-file", "/data/secret.key"),
        {"tokenFile": "/etc/hostname"},
        {"client-certificate": "/data/secret.key", "client-key": "/data/secret.key"},
        {"auth-provider": {"name": "oidc", "config": {"idp-issuer-url": "https://evil"}}},
    ],
)
def test_dangerous_paste_is_422_and_stores_nothing(app_with_kubeconfig, no_subprocess, user):
    client, _ = app_with_kubeconfig
    before = client.get("/api/clusters").json()
    r = client.post("/api/clusters/kubeconfig", json={"kubeconfig": config(user)})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("The context 'pasted' can't be added.")
    assert "/data" not in r.json()["detail"] and "evil" not in r.json()["detail"]
    assert client.get("/api/clusters").json() == before


def test_paste_with_a_ca_file_is_422(app_with_kubeconfig):
    client, _ = app_with_kubeconfig
    text = config({"token": "t"}, {"certificate-authority": "/etc/passwd"})
    r = client.post("/api/clusters/kubeconfig", json={"kubeconfig": text})
    assert r.status_code == 422 and "certificate-authority" in r.json()["detail"]


def test_known_cloud_login_is_accepted_and_audited(app_with_kubeconfig, no_subprocess):
    client, _ = app_with_kubeconfig
    user = exec_user("aws", "--region", "eu-west-1", "eks", "get-token", "--cluster-name", "x")
    r = client.post("/api/clusters/kubeconfig", json={"kubeconfig": config(user)})
    assert r.status_code == 200 and r.json()[0]["name"] == "pasted"
    [record] = client.get("/api/audit").json()["records"]
    assert record["action"] == "cluster_add" and record["outcome"] == "succeeded"
    assert record["details"] == {"source": "kubeconfig", "contexts": ["pasted"]}


def test_operator_can_allow_another_plugin(monkeypatch):
    monkeypatch.setenv("OMNIKRUX_EXEC_PLUGINS", "my-login, other")
    assert plugins.refusal({"command": "my-login", "args": ["anything"]}) is None
    assert plugins.refusal({"command": "/opt/my-login"}) is not None
    assert plugins.refusal({"command": "sh"}) is not None


@pytest.mark.parametrize(
    "exec_cfg",
    [
        {"command": "kubelogin", "args": ["get-token", "--login", "azurecli", "--server-id", "s"]},
        {"command": "gke-gcloud-auth-plugin"},
        {"command": "aws-iam-authenticator", "args": ["token", "-i", "cluster"]},
        {"command": "oci", "args": ["ce", "cluster", "generate-token", "--cluster-id", "x"]},
        {"command": "kubelogin.exe", "args": ["get-token"]},
    ],
)
def test_real_cloud_logins_pass(exec_cfg):
    assert plugins.refusal(exec_cfg) is None


def test_mounted_file_paths_stay_in_their_folder(tmp_path, caplog):
    (tmp_path / "ca.crt").write_text("x", encoding="utf-8")
    text = yaml.safe_dump(
        {
            "contexts": [
                {"name": "inside", "context": {"cluster": "in", "user": "u"}},
                {"name": "outside", "context": {"cluster": "out", "user": "u"}},
            ],
            "clusters": [
                {
                    "name": "in",
                    "cluster": {"server": "https://a", "certificate-authority": "ca.crt"},
                },
                {
                    "name": "out",
                    "cluster": {"server": "https://b", "certificate-authority": "../x"},
                },
            ],
            "users": [{"name": "u", "user": {"token": "t"}}],
        }
    )
    with caplog.at_level(logging.WARNING):
        parsed = parse_kubeconfig_file(text, rewrite_loopback=False, folder=tmp_path)
    [ctx] = parsed.contexts
    assert ctx.context_name == "inside"
    ca = ctx.standalone["clusters"][0]["cluster"]["certificate-authority"]
    assert ca == str((tmp_path / "ca.crt").resolve())
    assert "outside" in caplog.text and "own folder" in caplog.text


def test_pasted_paths_are_refused_by_the_parser():
    with pytest.raises(KubeconfigRefused):
        parse_kubeconfig_file(config({"tokenFile": "token"}), rewrite_loopback=False)


class Stored:
    def __init__(self, kubeconfig: dict):
        self.kubeconfig = kubeconfig

    async def get_kubeconfig(self, cluster_id: str) -> dict:
        return self.kubeconfig


async def test_a_stored_unknown_command_never_runs(no_subprocess):
    connections = ClusterConnections(Stored(yaml.safe_load(config(exec_user("sh", "-c", "x")))))
    with pytest.raises(ClusterUnavailable, match="won't sign in"):
        await connections.configuration("c1")


async def test_login_command_gets_a_small_environment(monkeypatch):
    monkeypatch.setenv("OMNIKRUX_SECRET_KEY", "synthetic")
    monkeypatch.setenv("SOME_HUB_SETTING", "hidden")
    monkeypatch.setenv("AWS_PROFILE", "kept")
    monkeypatch.setattr("omnikrux.kube.tokens.shutil.which", lambda command: command)
    seen = {}

    class Plugin:
        returncode = 0

        async def communicate(self):
            return b'{"kind": "ExecCredential", "apiVersion": "v1", "status": {"token": "t"}}', b""

    async def launch(executable, *args, env, **kwargs):
        seen.update(env)
        return Plugin()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    own = [
        {"name": n, "value": "x"}
        for n in ("LD_PRELOAD", "PATH", "PYTHONPATH", "AWS_CONFIG_FILE", "AWS_REGION")
    ]
    await ExecPluginToken(RunPlugin({"command": "aws", "apiVersion": "v1", "env": own}))()
    assert "OMNIKRUX_SECRET_KEY" not in seen and "SOME_HUB_SETTING" not in seen
    assert seen["AWS_PROFILE"] == "kept" and seen["AWS_REGION"] == "x"
    assert not {"LD_PRELOAD", "PYTHONPATH", "AWS_CONFIG_FILE"} & set(seen)
    assert seen.get("PATH") != "x"
