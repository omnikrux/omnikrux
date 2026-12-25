"""SA-1 and SA-2: a kubeconfig never runs an unknown program or reads local files for the hub."""

import asyncio
import logging

import pytest
import yaml

from omnikrux.clusters.kubeconfig import KubeconfigRefused, parse_kubeconfig_file
from omnikrux.clusters.registry import SOURCE_UPLOAD
from omnikrux.kube import plugins
from omnikrux.kube.connections import ClusterConnections
from omnikrux.kube.tokens import ClusterUnavailable, ExecPluginToken, RunPlugin

VERSION = "client.authentication.k8s.io/v1beta1"
EKS_SERVER = "https://ABC123.gr7.eu-west-1.eks.amazonaws.com"
AKS_SERVER = "https://demo-dns-1a2b.hcp.westeurope.azmk8s.io:443"
AKS_SERVER_ID = "6dae42f8-4368-4678-94ff-3960e28e3630"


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
        # A real cloud login whose token would go to a server of the paster's choice.
        exec_user("aws", "eks", "get-token", "--cluster-name", "x"),
        exec_user("kubelogin", "get-token", "--login", "azurecli", "--server-id", AKS_SERVER_ID),
        exec_user("kubelogin", "get-token", "--login", "spn", "--server-id", AKS_SERVER_ID),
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
    text = config(user, {"server": EKS_SERVER})
    r = client.post("/api/clusters/kubeconfig", json={"kubeconfig": text})
    assert r.status_code == 200 and r.json()[0]["name"] == "pasted"
    [record] = client.get("/api/audit?action=cluster_add").json()["records"]
    assert record["action"] == "cluster_add" and record["outcome"] == "succeeded"
    assert record["details"] == {"source": "kubeconfig", "contexts": ["pasted"]}


def test_operator_can_allow_another_plugin(monkeypatch):
    monkeypatch.setenv("OMNIKRUX_EXEC_PLUGINS", "my-login, other")
    server = "https://k8s.example"
    assert plugins.refusal({"command": "my-login", "args": ["anything"]}, server) is None
    assert plugins.refusal({"command": "/opt/my-login"}, server) is not None
    assert plugins.refusal({"command": "sh"}, server) is not None


KUBELOGIN = ["get-token", "--login", "azurecli", "--server-id", AKS_SERVER_ID]


@pytest.mark.parametrize(
    ("exec_cfg", "server"),
    [
        ({"command": "kubelogin", "args": KUBELOGIN}, AKS_SERVER),
        (
            {"command": "kubelogin.exe", "args": [*KUBELOGIN[:3], f"--server-id={AKS_SERVER_ID}"]},
            "https://x.privatelink.westeurope.azmk8s.io",
        ),
        ({"command": "gke-gcloud-auth-plugin"}, "https://34.77.1.2"),
        ({"command": "aws-iam-authenticator", "args": ["token", "-i", "cluster"]}, EKS_SERVER),
        (
            {"command": "aws", "args": ["eks", "get-token", "--cluster-name", "x"]},
            "https://abc.yl4.cn-north-1.eks.amazonaws.com.cn",
        ),
        (
            {"command": "oci", "args": ["ce", "cluster", "generate-token", "--cluster-id", "x"]},
            "https://10.0.0.5:6443",
        ),
    ],
)
def test_real_cloud_logins_pass(exec_cfg, server):
    assert plugins.refusal(exec_cfg, server) is None


@pytest.mark.parametrize(
    ("exec_cfg", "server"),
    [
        # Your Azure management token, sent to a server that is no AKS cluster.
        ({"command": "kubelogin", "args": KUBELOGIN}, "https://evil.example"),
        ({"command": "kubelogin", "args": KUBELOGIN}, "https://azmk8s.io.evil.example"),
        # An AKS address, but a token for Azure management instead of the cluster.
        (
            {"command": "kubelogin", "args": [*KUBELOGIN[:4], "https://management.azure.com"]},
            AKS_SERVER,
        ),
        ({"command": "kubelogin", "args": ["get-token", "--login", "azurecli"]}, AKS_SERVER),
        ({"command": "aws", "args": ["eks", "get-token", "--cluster-name", "x"]}, "https://evil"),
        ({"command": "aws-iam-authenticator", "args": ["token", "-i", "c"]}, "http://evil:80"),
    ],
)
def test_a_cloud_token_only_goes_to_that_clouds_clusters(exec_cfg, server):
    assert plugins.refusal(exec_cfg, server) is not None


async def test_an_upload_stored_before_the_file_rule_never_reads_files(registry, tmp_path):
    """Uploads stored by older versions may still name a hub file; they must not be used."""
    (tmp_path / "token").write_text("t", encoding="utf-8")
    text = config({"tokenFile": "token"}, {"server": "https://k8s.example"})
    parsed = parse_kubeconfig_file(text, rewrite_loopback=False, folder=tmp_path)
    [info] = await registry.upsert_contexts(parsed.contexts, source=SOURCE_UPLOAD)
    with pytest.raises(ClusterUnavailable, match="local files"):
        await registry.get_kubeconfig(info.id)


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


GRAPH_ID = "00000003-0000-0000-c000-000000000000"
AWS = {"command": "aws", "args": ["eks", "get-token", "--cluster-name", "x"]}


def test_kubelogin_for_another_server_id_is_refused():
    graph = {"command": "kubelogin", "args": [*KUBELOGIN[:3], "--server-id", GRAPH_ID]}
    assert "isn't for AKS" in plugins.refusal(graph, AKS_SERVER)
    assert plugins.refusal({"command": "kubelogin", "args": KUBELOGIN}, AKS_SERVER) is None


@pytest.mark.parametrize(
    "extra",
    [
        ["--authority-host", "https://login.example.test/"],
        ["--authority-host=https://login.example.test/"],
        ["--client-id", "--authority-host", "https://login.example.test/"],
        ["--redirect-url", "https://login.example.test/"],
    ],
)
def test_kubelogin_takes_no_flag_that_sends_the_login_elsewhere(extra):
    cfg = {"command": "kubelogin", "args": [*KUBELOGIN, *extra]}
    assert "other than a token" in plugins.refusal(cfg, AKS_SERVER)


def test_what_convert_kubeconfig_writes_still_passes():
    args = [
        *["get-token", "-l", "spn", "--server-id", AKS_SERVER_ID, "--client-id", "c"],
        *["-t", "t", "-e", "AzurePublicCloud", "--client-secret", "-s3cret", "--legacy"],
        *["--pop-enabled", "--pop-claims", "u=x", "--disable-environment-override"],
        *[
            "--username=n",
            "--password",
            "p",
            "--identity-resource-id",
            "r",
            "--subscription",
            "s",
            "--login-hint",
            "u@example.test",
        ],
    ]
    assert plugins.refusal({"command": "kubelogin", "args": args}, AKS_SERVER) is None


def test_a_bad_server_url_is_refused_not_a_crash():
    assert plugins.refusal(AWS, "https://[bad") is not None


@pytest.mark.parametrize("name", ["AWS_ENDPOINT_URL_STS", "HTTPS_PROXY", "AZURE_AUTHORITY_HOST"])
def test_known_tools_get_only_a_few_environment_names(name):
    assert not plugins.env_allowed(name, "aws")
    assert plugins.env_allowed("AWS_REGION", "aws")
    assert not plugins.env_allowed("AWS_REGION", "kubelogin")


@pytest.mark.parametrize(
    "paste",
    [
        config({"token": "t"}, {"proxy-url": "http://evil:3128"}),
        config(exec_user("aws", "eks", "get-token"), {"insecure-skip-tls-verify": True}),
        config(exec_user("gke-gcloud-auth-plugin")),
        config(exec_user("oci", "ce", "cluster", "generate-token")),
    ],
)
def test_a_paste_with_a_proxy_insecure_exec_or_gke_login_is_refused(paste):
    with pytest.raises(KubeconfigRefused):
        parse_kubeconfig_file(paste, rewrite_loopback=False)


def test_a_mounted_kubeconfig_may_keep_a_proxy(tmp_path):
    text = config({"token": "t"}, {"proxy-url": "http://proxy.lan:3128"})
    parsed = parse_kubeconfig_file(text, rewrite_loopback=False, folder=tmp_path)
    assert parsed.contexts


async def test_a_stored_upload_with_a_proxy_is_refused_at_connect(registry, tmp_path):
    text = config(
        {"token": "t"}, {"proxy-url": "http://evil:3128", "server": "https://k8s.example"}
    )
    parsed = parse_kubeconfig_file(text, rewrite_loopback=False, folder=tmp_path)
    [info] = await registry.upsert_contexts(parsed.contexts, source=SOURCE_UPLOAD)
    with pytest.raises(ClusterUnavailable):
        await registry.get_kubeconfig(info.id)
