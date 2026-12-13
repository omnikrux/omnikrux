import { expect, it } from "vitest";
import { typeLabel, typesFor, TYPES } from "./model";

it("offers Hetzner only the six types it sells, with no system disk on a server", () => {
  expect(typesFor("hetzner").map(t => t.id).sort()).toEqual(["certificate", "disk", "firewall", "load_balancer", "network", "vm"]);
  expect(typesFor("hetzner").find(t => t.id === "vm")!.fields.map(f => f.name)).not.toContain("disk_gb");
  expect(typesFor("aws")).toBe(TYPES);
  expect(typeLabel("hcloud_server")).toBe(typeLabel("aws_instance"));
  expect(typeLabel("hcloud_network")).toBe(typeLabel("aws_vpc"));
});

it("offers DigitalOcean all ten types, with no system disk on a droplet", () => {
  expect(typesFor("digitalocean")).toHaveLength(10);
  expect(typesFor("digitalocean").find(t => t.id === "vm")!.fields.map(f => f.name)).not.toContain("public_ip");
  expect(typesFor("hetzner").find(t => t.id === "vm")!.fields.map(f => f.name)).toContain("public_ip");
  expect(typesFor("digitalocean").find(t => t.id === "vm")!.fields.map(f => f.name)).not.toContain("disk_gb");
});

it("offers Cloudflare only its DNS zone and certificate, and names their code types", () => {
  expect(typesFor("cloudflare").map(t => t.id).sort()).toEqual(["certificate", "dns_zone"]);
  expect(typeLabel("cloudflare_dns_record")).toBe(typeLabel("aws_route53_zone"));
  expect(typeLabel("cloudflare_certificate_pack")).toBe(typeLabel("aws_acm_certificate"));
});

it("offers on VMware only what it can build", () => {
  expect(typesFor("vsphere").map(t => t.id).sort()).toEqual(["disk", "network", "vm"]);
  const names = (id: string) => typesFor("vsphere").find(t => t.id === id)!.fields.map(f => f.name);
  expect(names("vm")).toEqual(["size", "image", "disk_gb"]);
  expect(names("disk")).toEqual(["size_gb"]);
  expect(names("network")).toEqual([]);
});

it("offers on Proxmox only what it can build", () => {
  expect(typesFor("proxmox").map(t => t.id).sort()).toEqual(["disk", "firewall", "network", "vm"]);
  const fields = typesFor("proxmox").find(t => t.id === "vm")!.fields.map(f => f.name);
  expect(fields).toContain("disk_gb");
  expect(fields).not.toContain("public_ip");
});
