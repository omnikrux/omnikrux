from omnikrux.infra.providers import (
    aws,
    azure,
    cloudflare,
    digitalocean,
    gcp,
    hetzner,
    oci,
    proxmox,
    vsphere,
)

READERS = {
    "aws": aws,
    "azure": azure,
    "cloudflare": cloudflare,
    "digitalocean": digitalocean,
    "gcp": gcp,
    "hetzner": hetzner,
    "oci": oci,
    "proxmox": proxmox,
    "vsphere": vsphere,
}
