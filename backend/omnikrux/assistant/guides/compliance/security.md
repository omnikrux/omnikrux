---
title: "Cluster and cloud security"
---
# Cluster and cloud security

The compliance scan also checks every connected cluster: known vulnerabilities in its images, configuration checks, secrets baked into images, certificates and how old its credentials are. It shows the security findings of each Cloud account's grade next to them. The results are under **Compliance**, then **Security**, and in the scan's evidence.

OmniKrux only reads for these checks. It never installs anything in a cluster, never patches an image, never renews a certificate and never rotates or deletes a Secret. Each fix is a task with steps for a person on your team.

## What is read

The Kubernetes app holds the cluster credentials, so the Compliance app asks it through the hub. The Kubernetes app reads, with the credentials of the cluster connection:

- **Trivy Operator reports**: vulnerability reports, configuration audit reports and exposed secret reports (`aquasecurity.github.io/v1alpha1`).
- **TLS certificates**: Secrets of type `kubernetes.io/tls`. Only the certificate (`tls.crt`) is read, for its name and dates. The private key never leaves the Kubernetes app.
- **cert-manager Certificates**, when cert-manager is installed: their expiry and renewal times.
- **Secret ages**: the name, namespace, type and creation date of each Secret. Secrets are listed without their values, so no value is read at all.

The connected account needs read access to those. The scan keeps a dated summary of what it read (counts, ids, names and dates, never whole reports or values) with the matching controls.

A cluster that did not answer, or a read older than two days, is shown as such, never as current. A check that cannot read its facts counts as not passed. When a cluster has more findings than one read holds, K2, K3 or K4 say they were not checked instead of passing on a part of them; the longest lists of names are left out of such a read first.

## The cluster checks

Each cluster gets one result per check:

| Check | Passes when | Kind |
|---|---|---|
| K0 | The cluster's security summary could be read | Warning |
| K1 | Trivy Operator scans the cluster, reports under two days old | Warning |
| K2 | No critical vulnerability with a fix older than 30 days | Warning |
| K3 | No failed critical or high configuration check | Warning |
| K4 | No secret inside an image | Warning |
| K5 | No expired certificate | Blocker |
| K6 | No certificate expiring within 30 days | Warning |
| K7 | No credential older than 365 days | Warning |

K2 counts from the vulnerability's published date. K7 looks at Secrets that hold credentials: service account tokens, basic auth, SSH keys, registry logins, bootstrap tokens, and Opaque Secrets whose name says password, token, key, credential, secret, auth or api. K7 reads every Secret in the cluster; when the read is cut short (an error or a time limit), it is not checked and says so.

A finding you cannot fix yet can be accepted as a risk with a reason and an end date, as for any other check (see [The compliance process](https://omnikrux.com/docs/user/compliance/process)).

## The Security app's checks

When the Security app is installed and on, the compliance scan also asks it for counts: open findings by area and severity, how many are overdue, when each area was last scanned, whether SIEM sending is on and whether detections are handled. It reads only counts and ids, never the text of a finding, a secret or a person's name, and it never writes to Security. The scan keeps that summary with its other evidence.

With Security on, **Compliance**, then **Security** also shows a **Summary** page next to the four pages above: each cluster's image vulnerabilities (naming any cluster that was not read), then a row for each area with its open findings by severity, what is overdue and when it was last scanned, a line each for SIEM and detections, and a link to open that area in Security. Before Security has scanned anything it says so and links to its Connections page. When Security is not installed, or installed but not answering, there is no Summary page, and the four pages say so when it is not answering.

Six checks use these counts. They are all warnings, so they never block turning compliance mode on.

| Check | Passes when |
|---|---|
| SEC1 | No critical finding is open past its due date |
| SEC2 | No committed secret is open |
| SEC3 | Every connected code platform was scanned in the last 7 days |
| SEC4 | Every accepted risk has a reason |
| SEC5 | Events are sent to a SIEM destination, or Wazuh is linked |
| SEC6 | The default detection rules are on and no critical detection has waited over 7 days |

Without the Security app these checks say **Needs the Security app** and are not counted as failed. They help you meet your own targets for fixing findings; they are not a certificate.

## Install Trivy Operator

K1 to K4 need [Trivy Operator](https://aquasecurity.github.io/trivy-operator/), a free, open source scanner that runs in the cluster and writes its results as Kubernetes resources. Without it those checks say Trivy Operator is not installed and are not checked; the certificate and secret age checks still run.

Install it the way your team installs cluster tools (Argo CD, Flux or Helm). With Helm:

```bash
helm repo add aqua https://aquasecurity.github.io/helm-charts/
helm install trivy-operator aqua/trivy-operator --namespace trivy-system --create-namespace
```

Then check its reports appear:

```bash
kubectl get vulnerabilityreports -A
```

The first reports take a few minutes, longer in a large cluster. Run the compliance scan again once they are there.

## Cloud grade

When the Cloud app is installed and an account is connected, the Security area shows each account's security grade and its open security findings, as the Cloud app computed them, with the time of that grade. Compliance never recomputes the grade: open the account in Cloud to see the full grade or grade it again. Without a connected Cloud account the page says so.

## Who can see it

Anyone with **Viewer** on Compliance can read the Security pages and the evidence. They show every connected cluster and Cloud account the scan read.
