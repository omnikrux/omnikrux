"""The certificates and passwords of a Wazuh OmniKrux installs, made at plan time and kept only in
the cluster's Secrets (and the plan, on the server, until it is applied)."""

import ipaddress
import secrets
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

# shortcut: ten years and no renewal; add a renew plan when someone keeps an install that long
YEARS = 10


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem_key(key: rsa.RSAPrivateKey) -> str:
    # PKCS#8: the indexer's security plugin reads no other form
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _pem(cert: x509.Certificate) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _name(cn: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OmniKrux"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
        ]
    )


def _builder(subject: x509.Name, issuer: x509.Name, key) -> x509.CertificateBuilder:
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365 * YEARS))
    )


def hosts(service: str, namespace: str) -> list[str]:
    return [
        service,
        f"{service}.{namespace}",
        f"{service}.{namespace}.svc",
        f"{service}.{namespace}.svc.cluster.local",
        f"{service}-0.{service}.{namespace}.svc",
        "localhost",
    ]


def _leaf(ca_key, ca_name: x509.Name, cn: str, names: list[str]) -> tuple[str, str]:
    key = _key()
    alt = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    cert = (
        _builder(_name(cn), ca_name, key)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage(
                [ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]
            ),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return _pem(cert), _pem_key(key)


INDEXER_CN = "wazuh-indexer"


def make_certs(namespace: str) -> dict[str, str]:
    """The `wazuh-certs` Secret's data (plain text): our own CA, the indexer's node certificate
    (also its transport certificate) and the manager API's server certificate."""
    ca_key = _key()
    ca_name = _name("OmniKrux Wazuh CA")
    ca = (
        _builder(ca_name, ca_name, ca_key)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    indexer, indexer_key = _leaf(ca_key, ca_name, INDEXER_CN, hosts("wazuh-indexer", namespace))
    manager, manager_key = _leaf(
        ca_key, ca_name, "wazuh-manager", hosts("wazuh-manager", namespace)
    )
    return {
        "root-ca.pem": _pem(ca),
        "indexer.pem": indexer,
        "indexer-key.pem": indexer_key,
        "manager.pem": manager,
        "manager-key.pem": manager_key,
    }


def password() -> str:
    """Wazuh's API asks for an upper and a lower case letter, a digit and one of @$!%*?&-_."""
    return secrets.token_urlsafe(24) + "Aa1-"


def make_logins() -> dict[str, str]:
    """The `wazuh-logins` Secret's data: the indexer's admin, the manager API's own user and the
    agents' enrollment password."""
    return {
        "indexer-password": password(),
        "api-password": password(),
        "enrollment-password": secrets.token_urlsafe(24),
    }
