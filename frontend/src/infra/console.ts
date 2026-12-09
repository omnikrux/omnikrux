import type { Provider } from "./api";

interface Thing { provider: Provider; type: string; native_id: string; region: string | null; scope: string }

const SAFE = /^[\w.:@=+-]+$/;
const last = (s: string) => s.split(/[/:]/).pop() ?? "";
const e = encodeURIComponent;

/** The cloud's own page for one resource, for the types whose address is known; else null. */
export function consoleUrl(r: Thing): { url: string; label: string } | null {
  const region = r.region && /^[a-z0-9-]+$/.test(r.region) && !/^(cn|us-gov)-/.test(r.region) ? r.region : null; // those partitions have other hosts
  if (r.provider === "azure") {
    return /^\/subscriptions\/[\w-]+\/[\w./ -]+$/i.test(r.native_id) ? { url: `https://portal.azure.com/#@/resource${encodeURI(r.native_id)}`, label: "Open in the Azure portal" } : null;
  }
  if (r.provider === "aws") {
    const id = last(r.native_id);
    if (!SAFE.test(id) || (!region && r.type !== "s3:bucket")) return null;
    const home = (svc: string, hash: string) => `https://${region}.console.aws.amazon.com/${svc}/home?region=${region}#${hash}`;
    const url = {
      "ec2:instance": () => home("ec2", `InstanceDetails:instanceId=${id}`),
      "ec2:vpc": () => home("vpc", `VpcDetails:VpcId=${id}`),
      "ec2:subnet": () => home("vpc", `SubnetDetails:subnetId=${id}`),
      "ec2:security-group": () => home("ec2", `SecurityGroup:groupId=${id}`),
      "rds:db": () => home("rds", `database:id=${id};is-cluster=false`),
      "rds:cluster": () => home("rds", `database:id=${id};is-cluster=true`),
      "lambda:function": () => home("lambda", `/functions/${id}`),
      "eks:cluster": () => home("eks", `/clusters/${id}`),
      "dynamodb:table": () => home("dynamodbv2", `table?name=${id}`),
      "s3:bucket": () => `https://s3.console.aws.amazon.com/s3/buckets/${e(id)}${region ? `?region=${region}` : ""}`,
    }[r.type];
    return url ? { url: url(), label: "Open in the AWS console" } : null;
  }
  if (r.provider === "gcp") {
    const m = /^\/\/[\w.-]+\.googleapis\.com\/(.+)$/.exec(r.native_id)?.[1].split("/") ?? [];
    const project = e(r.scope);
    const name = e(m[m.length - 1] ?? "");
    const base = "https://console.cloud.google.com";
    if (!name || !SAFE.test(r.scope)) return null;
    const url = {
      "compute.googleapis.com/Instance": m[2] === "zones" ? `${base}/compute/instancesDetail/zones/${e(m[3])}/instances/${name}?project=${project}` : null,
      "container.googleapis.com/Cluster": m[2] === "locations" ? `${base}/kubernetes/clusters/details/${e(m[3])}/${name}/details?project=${project}` : null,
      "storage.googleapis.com/Bucket": `${base}/storage/browser/${name}?project=${project}`,
      "sqladmin.googleapis.com/Instance": `${base}/sql/instances/${name}/overview?project=${project}`,
    }[r.type];
    return url ? { url, label: "Open in the Google Cloud console" } : null;
  }
  return null;
}
