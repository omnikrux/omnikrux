import asyncio
import json
import logging
import os
from copy import deepcopy
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from botocore.httpsession import URLLib3Session
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from omnikrux.cloud.aws import EKS_TOKEN_SECONDS, AwsKeys, eks_token
from omnikrux.cloud.dirs import CloudDirs
from omnikrux.cloud.exec_bridge import ExecBridge
from omnikrux.cloud.http import CloudHttp
from omnikrux.cloud.oci import OKE_TOKEN_SECONDS, OciProfileLogin, oke_token
from omnikrux.kube.tokens import ClusterUnavailable, ExecPluginToken, NativeToken, RunPlugin
from tests.fakecloud import (
    write_aws_cli_login,
    write_azure_cli_login,
    write_gcloud_login,
    write_oci_cli_login,
)

AWS_ACCESS_KEY = "AKIDBRIDGEEXAMPLE"
AWS_SECRET_KEY = "synthetic-bridge-aws-secret"
AWS_REGION = "eu-west-1"
AWS_PROFILE_REGION = "eu-north-1"
AZURE_SERVER = "api://bridge-test"
AZURE_TENANT = "a1656f69-93d5-4e1b-9583-d3722c77dafe"
AZURE_OTHER_TENANT = "c87afbde-f01b-4f27-b7ac-292a24ed41e5"
AZURE_REFRESH = "synthetic-bridge-azure-refresh"
AZURE_USER = "test-user@example.test"
OCI_REGION = "eu-frankfurt-1"
OCI_CLUSTER = "ocid1.cluster.oc1.eu-frankfurt-1.ccc"
ADC_FLAG = "--use_application_default_credentials"


def exec_config(command, *args, **env):
    return {
        "apiVersion": "client.authentication.k8s.io/v1beta1",
        "command": command,
        "args": list(args),
        "env": [{"name": name, "value": value} for name, value in env.items()],
    }


@pytest.fixture(autouse=True)
def keep_auth_local(monkeypatch):
    send = URLLib3Session.send

    def send_local(session, request):
        assert urlsplit(request.url).hostname == "127.0.0.1"
        return send(session, request)

    async def no_subprocess(*args, **kwargs):
        pytest.fail("Unexpected exec plugin subprocess")

    monkeypatch.setattr(URLLib3Session, "send", send_local)
    # kubelogin's own variables: a developer's shell must not change what the bridge reads.
    for name in [n for n in os.environ if n.upper().startswith(("AZURE_", "AAD_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_subprocess)


@pytest.fixture
def dirs(tmp_path):
    return CloudDirs(**{name: tmp_path / name for name in ("azure", "aws", "gcloud", "oci")})


@pytest.fixture
async def http():
    http = CloudHttp()
    try:
        yield http
    finally:
        await http.close()


@pytest.fixture
def bridge(dirs, fake_cloud, http):
    return ExecBridge(dirs, fake_cloud.endpoints(), http, which=lambda _: None)


def aws_login(directory, profile="default"):
    write_aws_cli_login(
        directory,
        profiles={profile: {"region": AWS_PROFILE_REGION}},
        credentials={
            profile: {"aws_access_key_id": AWS_ACCESS_KEY, "aws_secret_access_key": AWS_SECRET_KEY}
        },
    )


async def native_token(bridge, config):
    plan = bridge.resolve(config)
    assert isinstance(plan, NativeToken)
    return await plan.fetch()


def check_eks_token(token, cluster, region, fake_cloud):
    assert token.expires_at is not None
    assert token == eks_token(
        AwsKeys(AWS_ACCESS_KEY, AWS_SECRET_KEY, None),
        cluster,
        region,
        fake_cloud.endpoints(),
        now=token.expires_at - timedelta(seconds=EKS_TOKEN_SECONDS),
    )


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("aws", ["eks", "get-token", "--cluster-name", "prod", "--region", AWS_REGION]),
        (r"C:\cli\aws.exe", ["eks", "get-token", "--cluster-id=prod", f"--region={AWS_REGION}"]),
        (
            "aws",
            [
                "--region",
                AWS_REGION,
                "eks",
                "get-token",
                "--cluster-name",
                "prod",
                "--output",
                "json",
            ],
        ),
    ],
)
async def test_aws_eks_get_token_bridged(bridge, dirs, fake_cloud, command, args):
    aws_login(dirs.aws)
    config = exec_config(command, *args)
    original = deepcopy(config)

    token = await native_token(bridge, config)

    check_eks_token(token, "prod", AWS_REGION, fake_cloud)
    assert config == original
    assert fake_cloud.requests == []


async def test_aws_bridge_honours_profile_env_and_role_arn(bridge, dirs, fake_cloud, caplog):
    aws_login(dirs.aws, "ops")
    fake_cloud.aws.keys[AWS_ACCESS_KEY] = AWS_SECRET_KEY
    fake_cloud.aws.add_eks(AWS_REGION, "prod", server=fake_cloud.url)
    role = "arn:aws:iam::123456789012:role/BridgeReadOnly"
    config = exec_config(
        "aws",
        "eks",
        "get-token",
        "--cluster-name",
        "prod",
        "--role-arn",
        role,
        AWS_PROFILE="ops",
        AWS_DEFAULT_REGION=AWS_REGION,
    )

    with caplog.at_level(logging.DEBUG):
        token = await native_token(bridge, config)

    (request,) = fake_cloud.requests
    assert request.body["Action"] == "AssumeRole"
    assert request.body["RoleArn"] == role
    assert f"Credential={AWS_ACCESS_KEY}/" in request.headers["Authorization"]
    assert fake_cloud.kube_token_ok("aws")(f"Bearer {token.value}")
    for secret in (
        AWS_SECRET_KEY,
        "fake-assumed-role-secret-",
        "fake-assumed-role-token-",
        "CanonicalRequest:",
        request.headers["Authorization"],
        token.value,
    ):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    ("region_args", "env", "region"),
    [
        (["--region", AWS_REGION], {"AWS_REGION": "us-east-1"}, AWS_REGION),
        ([], {"AWS_REGION": AWS_REGION, "AWS_DEFAULT_REGION": "us-east-1"}, AWS_REGION),
        ([], {}, AWS_PROFILE_REGION),
    ],
)
async def test_aws_iam_authenticator_bridged(bridge, dirs, fake_cloud, region_args, env, region):
    aws_login(dirs.aws)
    config = exec_config("aws-iam-authenticator", "token", "-i", "prod", *region_args, **env)

    token = await native_token(bridge, config)

    check_eks_token(token, "prod", region, fake_cloud)
    assert fake_cloud.requests == []


@pytest.mark.parametrize("auth", [None, "api_key", "security_token"])
async def test_oci_generate_token_bridged(bridge, dirs, fake_cloud, auth):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    profile = {
        "region": "uk-london-1",
        "tenancy": "ocid1.tenancy.oc1..aaa",
        "user": "ocid1.user.oc1..bbb",
        "fingerprint": "aa:bb",
    }
    if auth == "security_token":
        profile["security_token_file"] = "token"
    write_oci_cli_login(
        dirs.oci, profiles={"OPS": profile}, key_pem=key_pem, key_path_as_written="key.pem"
    )
    if auth == "security_token":
        (dirs.oci / "token").write_text("synthetic.oci.session", encoding="ascii")
    signer = OciProfileLogin(dirs.oci, "OPS").signer()
    if auth != "security_token":
        # The CLI defaults to API-key auth even when the profile has a session file.
        profile["security_token_file"] = "token"
        write_oci_cli_login(
            dirs.oci, profiles={"OPS": profile}, key_pem=key_pem, key_path_as_written="key.pem"
        )
        (dirs.oci / "token").write_text("synthetic.oci.session", encoding="ascii")
    auth_args = ["--auth", auth] if auth else []
    config = exec_config(
        "oci",
        "ce",
        "cluster",
        "generate-token",
        "--cluster-id",
        OCI_CLUSTER,
        "--region",
        OCI_REGION,
        "--profile",
        "OPS",
        *auth_args,
    )

    token = await native_token(bridge, config)

    assert token.expires_at is not None
    assert token == oke_token(
        signer,
        OCI_CLUSTER,
        OCI_REGION,
        fake_cloud.endpoints(),
        now=token.expires_at - timedelta(seconds=OKE_TOKEN_SECONDS),
    )
    assert fake_cloud.requests == []


@pytest.mark.parametrize(
    ("login_args", "env", "tenant_args", "tenant"),
    [
        (["--login", "azurecli"], {}, [], AZURE_TENANT),
        (["-l", "interactive"], {}, ["--tenant-id", AZURE_OTHER_TENANT], AZURE_OTHER_TENANT),
        ([], {"AAD_LOGIN_METHOD": "devicecode"}, [], AZURE_TENANT),
    ],
)
async def test_kubelogin_azurecli_bridged_with_server_id_scope(
    bridge, dirs, fake_cloud, login_args, env, tenant_args, tenant
):
    write_azure_cli_login(
        dirs.azure,
        subscriptions=[
            {
                "id": "d6e0f202-c8fd-4a40-86c9-e541a03b8079",
                "name": "Other",
                "tenantId": AZURE_OTHER_TENANT,
                "isDefault": False,
            },
            {
                "id": "050d52ed-0bc8-46c3-95e1-a7aef67ff331",
                "name": "Default",
                "tenantId": AZURE_TENANT,
                "isDefault": True,
            },
        ],
        refresh_token=AZURE_REFRESH,
        user=AZURE_USER,
    )
    fake_cloud.azure.refresh_tokens[AZURE_REFRESH] = (tenant, AZURE_USER)
    config = exec_config(
        "kubelogin", "get-token", *login_args, "--server-id", AZURE_SERVER, *tenant_args, **env
    )

    token = await native_token(bridge, config)

    assert token.value.startswith("az-")
    (request,) = fake_cloud.requests
    assert (request.method, request.path) == ("POST", f"/{tenant}/oauth2/v2.0/token")
    assert request.body["refresh_token"] == AZURE_REFRESH
    assert request.body["scope"] == f"{AZURE_SERVER}/.default offline_access openid profile"


async def test_kubelogin_devicecode_without_azure_login_plain(bridge):
    config = exec_config("kubelogin", "get-token", "-l", "devicecode", "--server-id", AZURE_SERVER)

    with pytest.raises(ClusterUnavailable) as failure:
        await native_token(bridge, config)

    assert str(failure.value) == (
        "This AKS cluster signs in with kubelogin's devicecode login, which needs a browser or "
        "the Azure CLI, and the console has neither. Connect the subscription under Settings, "
        "or convert the kubeconfig with `kubelogin convert-kubeconfig -l spn`."
    )


SP_CLIENT = "7e1f9a50-3c6d-4f0b-9a7e-2d1c5b8a4e63"
SP_SECRET = "synthetic-bridge-sp-secret"


def spn_config(*args, **env):
    return exec_config("kubelogin", "get-token", "--server-id", AZURE_SERVER, *args, **env)


SP_ARGS = ["-l", "spn", "--client-id", SP_CLIENT, "--client-secret", SP_SECRET, "-t", AZURE_TENANT]
SP_ENV = {
    "AAD_LOGIN_METHOD": "spn",
    "AZURE_CLIENT_ID": SP_CLIENT,
    "AZURE_CLIENT_SECRET": SP_SECRET,
    "AZURE_TENANT_ID": AZURE_TENANT,
}
AAD_ENV = {
    "AAD_SERVICE_PRINCIPAL_CLIENT_ID": SP_CLIENT,
    "AAD_SERVICE_PRINCIPAL_CLIENT_SECRET": SP_SECRET,
    "AZURE_TENANT_ID": AZURE_TENANT,
}
STALE = ["--client-id", "stale", "--client-secret", "stale", "--tenant-id", "stale"]


@pytest.mark.parametrize(
    ("args", "env", "hub_env"),
    [
        (SP_ARGS, {}, {}),
        ([], SP_ENV, {}),
        (["--login", "spn"], AAD_ENV, {}),
        ([], {}, SP_ENV),
        # As kubelogin reads them: the environment beats a flag, AZURE_ beats AAD_.
        (["-l", "azurecli", *STALE], SP_ENV, {}),
        (["-l", "spn"], {**dict.fromkeys(AAD_ENV, "stale"), **SP_ENV}, {}),
        ([*SP_ARGS, "--disable-environment-override"], dict.fromkeys(SP_ENV, "stale"), {}),
        ([*SP_ARGS, "--environment", "AzurePublicCloud"], {}, {}),
    ],
)
async def test_kubelogin_spn_gives_a_token_without_the_program(
    bridge, fake_cloud, monkeypatch, args, env, hub_env
):
    fake_cloud.azure.service_principals[(AZURE_TENANT, SP_CLIENT)] = SP_SECRET
    for name, value in hub_env.items():
        monkeypatch.setenv(name, value)

    token = await native_token(bridge, spn_config(*args, **env))

    assert token.value.startswith("az-")
    (request,) = fake_cloud.requests
    assert (request.method, request.path) == ("POST", f"/{AZURE_TENANT}/oauth2/v2.0/token")
    assert request.body == {
        "client_id": SP_CLIENT,
        "client_secret": SP_SECRET,
        "grant_type": "client_credentials",
        "scope": f"{AZURE_SERVER}/.default",
    }


@pytest.mark.parametrize(
    ("missing", "label"),
    [
        ("AZURE_TENANT_ID", "tenant id"),
        ("AZURE_CLIENT_ID", "client id"),
        ("AZURE_CLIENT_SECRET", "client secret"),
    ],
)
async def test_kubelogin_spn_says_what_is_missing(bridge, fake_cloud, missing, label):
    env = {name: value for name, value in SP_ENV.items() if name != missing}

    with pytest.raises(ClusterUnavailable) as failure:
        await native_token(bridge, spn_config(**env))

    assert f"is missing the {label}." in str(failure.value)
    assert SP_SECRET not in str(failure.value)
    assert fake_cloud.requests == []


async def test_kubelogin_spn_wrong_secret_is_plain(bridge, fake_cloud, caplog):
    fake_cloud.azure.service_principals[(AZURE_TENANT, SP_CLIENT)] = "another"
    caplog.set_level(logging.DEBUG)

    with pytest.raises(ClusterUnavailable) as failure:
        await native_token(bridge, spn_config(*SP_ARGS))

    assert "credentials were rejected" in str(failure.value)
    assert SP_SECRET not in str(failure.value) + caplog.text


async def test_kubelogin_spn_takes_a_secret_that_starts_with_a_dash(bridge, fake_cloud):
    fake_cloud.azure.service_principals[(AZURE_TENANT, SP_CLIENT)] = "-dashed"
    args = ["-l", "spn", "--tenant-id", AZURE_TENANT, "--client-id", SP_CLIENT]

    token = await native_token(bridge, spn_config(*args, "--client-secret", "-dashed"))

    assert token.value.startswith("az-")


def test_kubelogin_spn_tenant_domain_needs_the_program(dirs, fake_cloud, http, bridge):
    config = spn_config(**SP_ENV | {"AZURE_TENANT_ID": "contoso.onmicrosoft.com"})
    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(config)
    assert "tenant id (a GUID)" in str(failure.value)

    installed = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: "/usr/bin/kubelogin" if name == "kubelogin" else None,
    )
    assert isinstance(installed.resolve(config), RunPlugin)


OTHER_WAYS = [
    (["-l", "spn", "--client-certificate", "/x.pem", "--client-secret", "s"], {}, "certificate"),
    (["-l", "msi"], {}, "msi"),
    (["-l", "workloadidentity"], {}, "workloadidentity"),
    (["-l", "ropc"], {}, "ropc"),
    (["-l", "a-secret-word"], {}, "unknown"),
    (["-l", "spn", "--client-certificate", "/x.pem"], {}, "certificate"),
    (["-l", "spn"], {"AZURE_CLIENT_CERTIFICATE_PATH": "/x.pem"}, "certificate"),
    ([*SP_ARGS, "--legacy"], {}, "legacy"),
    ([*SP_ARGS, "--pop-enabled", "--pop-claims", "u=x"], {}, "PoP token"),
    ([*SP_ARGS, "--environment", "AzureChinaCloud"], {}, "national cloud"),
    ([*SP_ARGS, "--authority-host", "https://evil.example/"], {}, "national cloud"),
    ([*SP_ARGS, "--use-azurerm-env-vars"], {}, "ARM_ variables"),
]


@pytest.mark.parametrize(("args", "env", "way"), OTHER_WAYS)
def test_kubelogin_other_ways_say_what_to_use(bridge, args, env, way):
    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(spn_config(*args, **env))

    assert str(failure.value) == (
        f"This AKS cluster signs in with kubelogin's {way} login, which the ready image does not "
        "support. Connect the subscription under Settings, or convert the kubeconfig with "
        "`kubelogin convert-kubeconfig -l spn` and a client secret."
    )


@pytest.mark.parametrize(("args", "env", "way"), OTHER_WAYS)
def test_kubelogin_other_ways_run_the_installed_program(dirs, fake_cloud, http, args, env, way):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: "/usr/bin/kubelogin" if name == "kubelogin" else None,
    )

    assert isinstance(bridge.resolve(spn_config(*args, **env)), RunPlugin)


async def test_kubelogin_spn_runs_binary_with_azure_config_dir(dirs, fake_cloud, http, monkeypatch):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: f"/usr/bin/{name}" if name in {"kubelogin", "az"} else None,
    )
    config = exec_config("kubelogin", "get-token", "-l", "spn", AZURE_CLIENT_ID="synthetic-client")
    original = deepcopy(config)
    executable = str(dirs.azure / "bin" / "kubelogin")
    monkeypatch.setattr("omnikrux.kube.tokens.shutil.which", lambda _: executable)

    class Plugin:
        returncode = 0

        async def communicate(self):
            return json.dumps(
                {
                    "apiVersion": config["apiVersion"],
                    "kind": "ExecCredential",
                    "status": {"token": "synthetic-plugin-token"},
                }
            ).encode(), b""

    async def launch(command, *args, env, **kwargs):
        assert command == executable
        assert list(args) == config["args"]
        assert env["AZURE_CONFIG_DIR"] == str(dirs.azure)
        assert env["AZURE_CLIENT_ID"] == "synthetic-client"
        return Plugin()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    plan = bridge.resolve(config)

    assert isinstance(plan, RunPlugin)
    assert (await ExecPluginToken(plan)()).value == "synthetic-plugin-token"
    assert config == original


GKE = "gke-gcloud-auth-plugin"
GKE_ACCOUNT = "gke-user@example.test"
GKE_REFRESH = "synthetic-bridge-gke-refresh"


@pytest.mark.parametrize("args", [[], [ADC_FLAG]])
async def test_gke_plugin_bridged_authorized_user(bridge, dirs, fake_cloud, args):
    fake_cloud.gcp.refresh_tokens[GKE_REFRESH] = GKE_ACCOUNT
    adc = {
        "type": "authorized_user",
        "account": GKE_ACCOUNT,
        "client_id": "synthetic-client-id.apps.googleusercontent.com",
        "client_secret": "synthetic-client-secret",
        "refresh_token": GKE_REFRESH,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    write_gcloud_login(dirs.gcloud, adc=adc, project=None)
    config = exec_config(GKE, *args)
    original = deepcopy(config)

    token = await native_token(bridge, config)

    assert token.expires_at is not None
    assert fake_cloud.kube_token_ok("gcp")(f"Bearer {token.value}")
    assert config == original


async def test_gke_plugin_bridged_service_account(bridge, dirs, fake_cloud):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )
    email = "gke-sa@example-project.iam.gserviceaccount.test"
    fake_cloud.gcp.service_accounts[email] = public_pem
    adc = {
        "type": "service_account",
        "project_id": "example-project",
        "client_email": email,
        "private_key_id": "synthetic-key-id",
        "private_key": private_pem,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    write_gcloud_login(dirs.gcloud, adc=adc, project=None)

    token = await native_token(bridge, exec_config(GKE, ADC_FLAG))

    assert fake_cloud.kube_token_ok("gcp")(f"Bearer {token.value}")
    # Like Google's plugin: the email scope makes GKE see the account by its email address.
    assert fake_cloud.gcp.jwt_scopes == [
        "https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email"
    ]


def test_gke_plugin_without_adc_plain(bridge):
    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(exec_config(GKE))

    assert str(failure.value) == (
        "Found a gcloud login, but no application-default credentials. "
        "Run `gcloud auth application-default login` on this machine, then try again."
    )


async def test_gke_plugin_unknown_login_type_plain(bridge, dirs):
    write_gcloud_login(dirs.gcloud, adc={"type": "external_account"}, project=None)

    with pytest.raises(ClusterUnavailable) as failure:
        await native_token(bridge, exec_config(GKE))

    assert str(failure.value).startswith("This cluster signs in with 'gke-gcloud-auth-plugin'")
    assert "Traceback" not in str(failure.value)


@pytest.mark.parametrize("args", [["--other"], [ADC_FLAG, "--other"], ["get-token"]])
def test_gke_plugin_unknown_argument_refused(bridge, dirs, args):
    write_gcloud_login(dirs.gcloud, adc={"type": "authorized_user"}, project=None)

    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(exec_config(GKE, *args))

    assert "can't run" in str(failure.value)
    assert "it only runs 'gke-gcloud-auth-plugin --use_application_default_credentials'" in str(
        failure.value
    )
    assert "--other" not in str(failure.value)


def test_gke_plugin_runs_as_is_with_gcloud_on_path(dirs, fake_cloud, http):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: "/bin/gcloud" if name == "gcloud" else None,
    )
    config = exec_config(GKE)

    plan = bridge.resolve(config)

    assert isinstance(plan, RunPlugin)
    assert plan.exec_cfg == config


@pytest.mark.parametrize(
    ("command", "installed"),
    [
        ("aws", "aws"),
        ("aws-iam-authenticator", "aws-iam-authenticator"),
        ("oci", "oci"),
        ("gke-gcloud-auth-plugin", "gcloud"),
    ],
)
def test_real_binary_on_path_wins(dirs, fake_cloud, http, command, installed):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: f"/usr/bin/{name}" if name == installed else None,
    )
    config = exec_config(command, "custom-command")

    assert bridge.resolve(config) == RunPlugin(config, cloud=True)


@pytest.mark.parametrize("mode", ["azurecli", "devicecode", "interactive"])
def test_real_kubelogin_runs_when_the_azure_cli_is_installed(dirs, fake_cloud, http, mode):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: f"/usr/bin/{name}" if name in {"kubelogin", "az"} else None,
    )
    config = exec_config("kubelogin", "get-token", "-l", mode, "--server-id", AZURE_SERVER)

    plan = bridge.resolve(config)

    assert plan == RunPlugin(config, env={"AZURE_CONFIG_DIR": str(dirs.azure)}, cloud=True)


@pytest.mark.parametrize("installed", [{"kubelogin"}, {"az"}])
def test_kubelogin_is_bridged_without_both_binaries(dirs, fake_cloud, http, installed):
    bridge = ExecBridge(
        dirs,
        fake_cloud.endpoints(),
        http,
        which=lambda name: f"/usr/bin/{name}" if name in installed else None,
    )
    config = exec_config("kubelogin", "get-token", "-l", "azurecli", "--server-id", AZURE_SERVER)

    assert isinstance(bridge.resolve(config), NativeToken)


async def test_kubelogin_bridge_keeps_the_azure_cli_cause(bridge, dirs):
    """A login that exists but can't be used says why, not that the console has no Azure CLI."""
    write_azure_cli_login(
        dirs.azure,
        subscriptions=[
            {
                "id": "050d52ed-0bc8-46c3-95e1-a7aef67ff331",
                "name": "D",
                "tenantId": AZURE_TENANT,
                "isDefault": True,
            }
        ],
        refresh_token=AZURE_REFRESH,
        user=AZURE_USER,
    )
    (dirs.azure / "msal_token_cache.json").unlink()
    config = exec_config("kubelogin", "get-token", "-l", "azurecli", "--server-id", AZURE_SERVER)

    with pytest.raises(ClusterUnavailable) as failure:
        await native_token(bridge, config)

    assert str(failure.value) == (
        "Your Azure CLI login has expired. Run `az login` on this machine, then try again."
    )


def test_unsupported_aws_subcommand_plain(bridge):
    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(exec_config("aws", "sts", "get-caller-identity"))

    assert str(failure.value) == (
        "This cluster signs in with 'aws sts get-caller-identity', which the console can't run: "
        "it only runs 'aws eks get-token'. Connect the AWS account under Settings instead."
    )


def test_unsupported_command_does_not_echo_untrusted_arguments(bridge):
    secret = "synthetic-secret-argument"
    config = exec_config("oci", "ce", "cluster", "generate-token", "--unknown", secret)

    with pytest.raises(ClusterUnavailable) as failure:
        bridge.resolve(config)

    assert "it only runs 'oci ce cluster generate-token'" in str(failure.value)
    assert secret not in str(failure.value)
