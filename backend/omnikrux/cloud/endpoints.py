import json
from dataclasses import dataclass, fields

from yarl import URL

from omnikrux.cloud.messages import CLOUD_CLUSTER_ENDPOINT_INVALID
from omnikrux.cloud.types import CloudProvider

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "host.docker.internal"}
_OVERRIDE_COPY = (
    "OMNIKRUX_CLOUD_ENDPOINTS may only point at this machine "
    "(127.0.0.1, localhost, [::1] or host.docker.internal): it exists for testing against fake clouds"
)
_CLUSTER_API_ENDPOINTS = {
    "azure": "azure_arm",
    "aws": "aws_eks",
    "gcp": "gcp_container",
    "oci": "oci_containerengine",
}


class InvalidClusterEndpoint(ValueError):
    """The cluster server URL cannot be stored or used for cloud credentials."""


def _http_url(value: str) -> URL:
    if not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError
    if "\\" in value or "#" in value:
        raise ValueError
    url = URL(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.raw_host
        or url.raw_user is not None
        or url.raw_password is not None
        or not 1 <= (url.port or 0) <= 65535
    ):
        raise ValueError
    return url


def same_origin(url: str, expected: str) -> bool:
    try:
        actual_url = _http_url(url)
        expected_url = _http_url(expected)
    except (TypeError, ValueError):
        return False
    return (actual_url.scheme, actual_url.raw_host, actual_url.port) == (
        expected_url.scheme,
        expected_url.raw_host,
        expected_url.port,
    )


@dataclass(frozen=True)
class CloudEndpoints:
    azure_login: str = "https://login.microsoftonline.com"
    azure_arm: str = "https://management.azure.com"
    aws_sts: str = "https://sts.{region}.amazonaws.com"
    aws_eks: str = "https://eks.{region}.amazonaws.com"
    aws_sso: str = "https://portal.sso.{region}.amazonaws.com"
    gcp_oauth: str = "https://oauth2.googleapis.com/token"
    gcp_container: str = "https://container.googleapis.com"
    digitalocean_api: str = "https://api.digitalocean.com/v2"
    # Spaces speaks the S3 protocol, one host per region
    digitalocean_spaces: str = "https://{region}.digitaloceanspaces.com"
    cloudflare_api: str = "https://api.cloudflare.com/client/v4"
    hetzner_api: str = "https://api.hetzner.cloud/v1"
    oci_identity: str = "https://identity.{region}.oci.oraclecloud.com"
    oci_containerengine: str = "https://containerengine.{region}.oci.oraclecloud.com"
    oci_cluster_request: str = "https://containerengine.{region}.oraclecloud.com"
    # Read by the Cloud app (infra) with credentials the hub lends; OCI requests the hub signs.
    aws_ec2: str = "https://ec2.{region}.amazonaws.com"
    aws_rds: str = "https://rds.{region}.amazonaws.com"
    aws_s3: str = "https://s3.{region}.amazonaws.com"
    aws_elbv2: str = "https://elasticloadbalancing.{region}.amazonaws.com"
    aws_route53: str = "https://route53.amazonaws.com"
    aws_acm: str = "https://acm.{region}.amazonaws.com"
    aws_resource_explorer_2: str = "https://resource-explorer-2.{region}.api.aws"
    gcp_asset: str = "https://cloudasset.googleapis.com"
    gcp_crm: str = "https://cloudresourcemanager.googleapis.com"
    gcp_compute: str = "https://compute.googleapis.com"
    gcp_sql: str = "https://sqladmin.googleapis.com"
    gcp_storage: str = "https://storage.googleapis.com"
    # Cloud debug (L2): audit history and identity reads, all free.
    aws_cloudtrail: str = "https://cloudtrail.{region}.amazonaws.com"
    aws_iam: str = "https://iam.amazonaws.com"
    gcp_logging: str = "https://logging.googleapis.com"
    gcp_iam: str = "https://iam.googleapis.com"
    oci_logging: str = "https://logging.{region}.oci.oraclecloud.com"
    oci_audit: str = "https://audit.{region}.oraclecloud.com"
    gcp_dns: str = "https://dns.googleapis.com"
    gcp_certificates: str = "https://certificatemanager.googleapis.com"
    oci_query: str = "https://query.{region}.oci.oraclecloud.com"
    oci_iaas: str = "https://iaas.{region}.oraclecloud.com"
    oci_database: str = "https://database.{region}.oraclecloud.com"
    oci_mysql: str = "https://mysql.{region}.oci.oraclecloud.com"
    oci_objectstorage: str = "https://objectstorage.{region}.oraclecloud.com"
    oci_s3: str = "https://{namespace}.compat.objectstorage.{region}.oraclecloud.com"
    oci_dns: str = "https://dns.{region}.oci.oraclecloud.com"
    oci_certificates: str = "https://certificatesmanagement.{region}.oci.oraclecloud.com"
    # Cloud changes (L30): the Identity data plane mints a session token for one run.
    oci_auth: str = "https://auth.{region}.oraclecloud.com"
    # Cloud discovery (L9): the full AWS scan, list and describe reads only.
    aws_lambda: str = "https://lambda.{region}.amazonaws.com"
    aws_ecs: str = "https://ecs.{region}.amazonaws.com"
    aws_ecr: str = "https://api.ecr.{region}.amazonaws.com"
    aws_dynamodb: str = "https://dynamodb.{region}.amazonaws.com"
    aws_elasticache: str = "https://elasticache.{region}.amazonaws.com"
    aws_sqs: str = "https://sqs.{region}.amazonaws.com"
    aws_sns: str = "https://sns.{region}.amazonaws.com"
    aws_events: str = "https://events.{region}.amazonaws.com"
    aws_stepfunctions: str = "https://states.{region}.amazonaws.com"
    aws_apigateway: str = "https://apigateway.{region}.amazonaws.com"
    aws_apigatewayv2: str = "https://apigateway.{region}.amazonaws.com"
    aws_cloudfront: str = "https://cloudfront.amazonaws.com"
    aws_wafv2: str = "https://wafv2.{region}.amazonaws.com"
    aws_kms: str = "https://kms.{region}.amazonaws.com"
    aws_secretsmanager: str = "https://secretsmanager.{region}.amazonaws.com"
    aws_cloudwatch: str = "https://monitoring.{region}.amazonaws.com"
    aws_logs: str = "https://logs.{region}.amazonaws.com"
    aws_autoscaling: str = "https://autoscaling.{region}.amazonaws.com"
    aws_efs: str = "https://elasticfilesystem.{region}.amazonaws.com"
    aws_backup: str = "https://backup.{region}.amazonaws.com"
    aws_resourcegroupstaggingapi: str = "https://tagging.{region}.amazonaws.com"

    # Cloud cost (L35): the free public price lists.
    aws_pricing: str = "https://api.pricing.{region}.amazonaws.com"
    azure_prices: str = "https://prices.azure.com"
    gcp_billing: str = "https://cloudbilling.googleapis.com"
    oci_prices: str = "https://apexapps.oracle.com"
    # Cloud spend (L35b): Oracle's free Usage API.
    oci_usage: str = "https://usageapi.{region}.oci.oraclecloud.com"

    def url(self, name: str, region: str | None = None) -> str:
        if name not in _ENDPOINT_NAMES:
            raise ValueError("Unknown cloud endpoint.")
        endpoint: str = getattr(self, name)
        if "{region}" in endpoint:
            if not region:
                raise ValueError("A region is required for this cloud endpoint.")
            return endpoint.replace("{region}", region)
        return endpoint

    def validate_cluster_server(self, provider: CloudProvider, server: str) -> None:
        try:
            url = _http_url(server)
            if "?" in server:
                raise ValueError
            if url.scheme == "http":
                # The provider fake and its Kubernetes API can run on separate ports.
                fake = _http_url(self.url(_CLUSTER_API_ENDPOINTS[provider], "test-region"))
                if url.raw_host not in _LOCAL_HOSTS or url.raw_host != fake.raw_host:
                    raise ValueError
        except (TypeError, ValueError):
            raise InvalidClusterEndpoint(CLOUD_CLUSTER_ENDPOINT_INVALID) from None

    @classmethod
    def from_json(cls, text: str) -> "CloudEndpoints":
        try:
            overrides = json.loads(text)
            if not isinstance(overrides, dict):
                raise TypeError
        except (TypeError, ValueError, RecursionError):
            raise ValueError("OMNIKRUX_CLOUD_ENDPOINTS must be a JSON object of URLs.") from None
        if overrides.keys() - _ENDPOINT_NAMES:
            raise ValueError("OMNIKRUX_CLOUD_ENDPOINTS contains an unknown endpoint name.")
        for value in overrides.values():
            try:
                url = _http_url(value)
                if "?" in value:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError(f"{_OVERRIDE_COPY}. Check the endpoint URL.") from None
            if url.raw_host not in _LOCAL_HOSTS:
                raise ValueError(f"{_OVERRIDE_COPY}, not {url.origin()}.")
        return cls(**overrides)


_ENDPOINT_NAMES = frozenset(item.name for item in fields(CloudEndpoints))
