from omnikrux.infra.providers import aws, azure, digitalocean, gcp, hetzner, oci

READERS = {
    "aws": aws,
    "azure": azure,
    "digitalocean": digitalocean,
    "gcp": gcp,
    "hetzner": hetzner,
    "oci": oci,
}
