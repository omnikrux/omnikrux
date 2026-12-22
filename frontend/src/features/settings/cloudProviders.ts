import type { CloudKubeProvider, CloudProvider } from "../../api/types";

export const CLOUD_PROVIDERS = {
  azure: { cloud: "Azure", account: "Azure subscription", cli: "Azure CLI", credential: "Service principal", kube: "aks" },
  aws: { cloud: "AWS", account: "AWS account", cli: "AWS CLI", credential: "Access key", kube: "eks" },
  gcp: { cloud: "Google Cloud", account: "Google Cloud project", cli: "gcloud", credential: "Service account", kube: "gke" },
  oci: { cloud: "Oracle Cloud", account: "Oracle Cloud tenancy", cli: "OCI CLI", credential: "API key", kube: "oke" },
  // an API token is its only login: no CLI, and no Kubernetes service
  hetzner: { cloud: "Hetzner", account: "Hetzner project", cli: "", credential: "Project token", kube: "hetzner" },
  digitalocean: { cloud: "DigitalOcean", account: "DigitalOcean team", cli: "", credential: "Access token", kube: "digitalocean" },
  cloudflare: { cloud: "Cloudflare", account: "Cloudflare account", cli: "", credential: "API token", kube: "cloudflare" },
  proxmox: { cloud: "Proxmox", account: "Proxmox server or cluster", cli: "", credential: "API token", kube: "proxmox" },
  vsphere: { cloud: "VMware", account: "vCenter", cli: "", credential: "Read-only user", kube: "vsphere" },
} satisfies Record<CloudProvider, { cloud: string; account: string; cli: string; credential: string; kube: CloudKubeProvider }>;

// Cloud's first page asks Settings to open the connect dialog with a provider chosen (the tab key is per browser tab, gone when it closes).
const CONNECT_KEY = "omnikrux.connect";
export const askToConnect = (provider: CloudProvider) => { try { sessionStorage.setItem(CONNECT_KEY, provider); } catch { /* private mode: Settings opens the plain dialog */ } };
export const connectAsked = (): CloudProvider | null => {
  try { const value = sessionStorage.getItem(CONNECT_KEY); return value && Object.hasOwn(CLOUD_PROVIDERS, value) ? value as CloudProvider : null; } catch { return null; }
};
export const connectDone = () => { try { sessionStorage.removeItem(CONNECT_KEY); } catch { /* nothing stored */ } };
