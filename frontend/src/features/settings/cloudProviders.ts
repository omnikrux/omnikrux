import type { CloudKubeProvider, CloudProvider } from "../../api/types";

export const CLOUD_PROVIDERS = {
  azure: { cloud: "Azure", account: "Azure subscription", cli: "Azure CLI", kube: "aks" },
  aws: { cloud: "AWS", account: "AWS account", cli: "AWS CLI", kube: "eks" },
  gcp: { cloud: "Google Cloud", account: "Google Cloud project", cli: "gcloud", kube: "gke" },
  oci: { cloud: "Oracle Cloud", account: "Oracle Cloud tenancy", cli: "OCI CLI", kube: "oke" },
  // an API token is its only login: no CLI, and no Kubernetes service
  hetzner: { cloud: "Hetzner", account: "Hetzner project", cli: "", kube: "hetzner" },
  digitalocean: { cloud: "DigitalOcean", account: "DigitalOcean team", cli: "", kube: "digitalocean" },
  cloudflare: { cloud: "Cloudflare", account: "Cloudflare account", cli: "", kube: "cloudflare" },
  proxmox: { cloud: "Proxmox", account: "Proxmox server or cluster", cli: "", kube: "proxmox" },
  vsphere: { cloud: "VMware", account: "vCenter", cli: "", kube: "vsphere" },
} satisfies Record<CloudProvider, { cloud: string; account: string; cli: string; kube: CloudKubeProvider }>;
