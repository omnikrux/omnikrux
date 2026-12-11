from omnikrux.infra.providers import aws, azure, gcp, hetzner, oci

READERS = {"aws": aws, "azure": azure, "gcp": gcp, "hetzner": hetzner, "oci": oci}
