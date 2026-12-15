"""The checks of the Images and Code areas (S3). Their hits are built by `images.py` and
`code.py` from Trivy's results, not from file text, so these rows only name and rank them."""

from .base import register

register("any", [("img.vulnerable", "high", "Image has known vulnerabilities")], area="images")
register(
    "any",
    [
        ("code.dependency", "high", "Dependency with known vulnerabilities"),
        ("code.secret", "critical", "Secret in a file"),
        ("code.config", "medium", "Misconfiguration in Terraform, Helm or Kubernetes files"),
    ],
    area="code",
)
