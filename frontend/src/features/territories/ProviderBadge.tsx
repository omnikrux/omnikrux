import type { BadgeProvider, Provider } from "../../api/types";
import s from "./ProviderBadge.module.css";
import pc from "./provider.module.css";

export const PROVIDER_CODE: Record<BadgeProvider, string> = {
  aks: "AKS",
  eks: "EKS",
  gke: "GKE",
  oke: "OKE",
  kind: "KIND",
  onprem: "K8S",
  hetzner: "HZ",
  digitalocean: "DO",
  cloudflare: "CF",
  proxmox: "PVE",
  vsphere: "VMW",
  aws: "AWS",
};

// a cloud login has a badge but no cluster
export const CLOUD_NAME = { hetzner: "Hetzner", digitalocean: "DigitalOcean", cloudflare: "Cloudflare", proxmox: "Proxmox", vsphere: "VMware" };

const PROVIDER_NAME: Record<BadgeProvider, string> = {
  ...CLOUD_NAME,
  aws: "Amazon Web Services",
  aks: "Azure Kubernetes Service",
  eks: "Amazon Elastic Kubernetes Service",
  gke: "Google Kubernetes Engine",
  oke: "Oracle Kubernetes Engine",
  kind: "kind (local Kubernetes)",
  onprem: "Kubernetes (on-premises or other)",
};

/** Falls back to the generic K8S identity for anything the backend did not classify. */
export function knownProvider(p: string): Provider {
  return p !== "aws" && !(p in CLOUD_NAME) && p in PROVIDER_CODE ? (p as Provider) : "onprem";
}

/** Like knownProvider, but also for a cloud login, which has no cluster. */
export const badgeProvider = (p: string): BadgeProvider => p === "aws" || p in CLOUD_NAME ? (p as BadgeProvider) : knownProvider(p);

export function ProviderBadge({ provider, large = false }: { provider: BadgeProvider; large?: boolean }) {
  const p = badgeProvider(provider);
  return (
    <span className={`${s.pv} ${pc[p]}${large ? ` ${s.large}` : ""}`} title={PROVIDER_NAME[p]}>
      {PROVIDER_CODE[p]}
    </span>
  );
}
