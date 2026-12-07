import type { KindInfo } from "../../api/types";

// Asked for where no resource list is open (Kubernetes Home): the list that opens next takes it.
let asked = false;
export const askNewYaml = () => { asked = true; };
export const takeNewYaml = () => { const was = asked; asked = false; return was; };

const pods = (indent: string) => [
  "containers:",
  "  - name: app",
  "    image: nginx:1.27",
].map((line) => indent + line).join("\n");

const workload = (kind: string, replicas: string) => `apiVersion: apps/v1
kind: ${kind}
metadata:
  name: my-app
spec:
${replicas}  selector:
    matchLabels:
      app: my-app
  template:
    metadata:
      labels:
        app: my-app
    spec:
${pods("      ")}
`;

const TEMPLATES: Record<string, string> = {
  pods: `apiVersion: v1\nkind: Pod\nmetadata:\n  name: my-pod\nspec:\n${pods("  ")}\n`,
  "deployments.apps": workload("Deployment", "  replicas: 1\n"),
  "statefulsets.apps": workload("StatefulSet", "  replicas: 1\n  serviceName: my-app\n"),
  "daemonsets.apps": workload("DaemonSet", ""),
  services: "apiVersion: v1\nkind: Service\nmetadata:\n  name: my-service\nspec:\n  selector:\n    app: my-app\n  ports:\n    - port: 80\n      targetPort: 8080\n",
  configmaps: "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: my-config\ndata:\n  key: value\n",
  secrets: "apiVersion: v1\nkind: Secret\nmetadata:\n  name: my-secret\ntype: Opaque\nstringData:\n  key: value\n",
  namespaces: "apiVersion: v1\nkind: Namespace\nmetadata:\n  name: my-namespace\n",
  "jobs.batch": `apiVersion: batch/v1\nkind: Job\nmetadata:\n  name: my-job\nspec:\n  template:\n    spec:\n      restartPolicy: Never\n${pods("      ")}\n`,
  "cronjobs.batch": `apiVersion: batch/v1\nkind: CronJob\nmetadata:\n  name: my-cronjob\nspec:\n  schedule: "0 * * * *"\n  jobTemplate:\n    spec:\n      template:\n        spec:\n          restartPolicy: Never\n${pods("          ")}\n`,
  "ingresses.networking.k8s.io": "apiVersion: networking.k8s.io/v1\nkind: Ingress\nmetadata:\n  name: my-ingress\nspec:\n  rules:\n    - host: app.example.com\n      http:\n        paths:\n          - path: /\n            pathType: Prefix\n            backend:\n              service:\n                name: my-service\n                port:\n                  number: 80\n",
  persistentvolumeclaims: "apiVersion: v1\nkind: PersistentVolumeClaim\nmetadata:\n  name: my-claim\nspec:\n  accessModes:\n    - ReadWriteOnce\n  resources:\n    requests:\n      storage: 1Gi\n",
};

export const EMPTY_YAML = "# Paste one or more documents, separated by ---\n";

/** What "New" starts with on a kind's list. */
export function templateFor(kind: KindInfo): string {
  return TEMPLATES[kind.key]
    ?? `apiVersion: ${kind.group ? `${kind.group}/` : ""}${kind.version}\nkind: ${kind.kind}\nmetadata:\n  name: my-${kind.kind.toLowerCase()}\n`;
}

/** How many documents the paste holds, counting those with more than comments. */
export function countDocuments(text: string): number {
  return text.split(/^---.*$/m).filter((part) => part.split("\n").some((line) => !/^\s*(#.*)?$/.test(line))).length;
}
