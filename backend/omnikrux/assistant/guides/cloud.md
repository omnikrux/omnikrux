---
title: "Cloud accounts and clusters"
---
# Cloud accounts and clusters

OmniKrux can find the managed Kubernetes clusters of a cloud account and add them next to the clusters from your kubeconfig. It supports nine providers. Hetzner, DigitalOcean, Cloudflare, Proxmox and VMware accounts are used by the [Cloud app](https://omnikrux.com/docs/user/cloud-resources) only: OmniKrux does not look for clusters in them.

| Provider | Account is a | Clusters |
| --- | --- | --- |
| Azure | Azure subscription | AKS |
| AWS | AWS account | EKS |
| Google Cloud | Google Cloud project | GKE |
| Oracle Cloud | Oracle Cloud tenancy | OKE |
| Hetzner | Hetzner project | none |
| DigitalOcean | DigitalOcean team | not searched |
| Cloudflare | Cloudflare account | none |
| Proxmox VE | Proxmox server or cluster | not searched |
| VMware vSphere | vCenter | not searched |

Discovery only reads from your provider. OmniKrux reads account and cluster metadata and uses short-lived tokens to talk to clusters you add. Operations on Kubernetes objects use the usual [review flow](https://omnikrux.com/docs/user/kubernetes#changing-things).

## Connect an account

With no account yet, the Cloud page asks you to connect your first cloud and shows one tile for each provider, with the credential it needs. A tile opens Settings, **Cloud accounts**, with that provider already chosen, and after saving a link leads back to Cloud. If you may not add accounts, the page tells you to ask an OmniKrux administrator.

You can also open Settings (`Alt 9`), go to **Cloud accounts** and choose **Connect an account**. Pick the provider, then how to sign in:

- **Use my CLI login.** Offered when OmniKrux finds that provider's CLI login folder. The folder must be mounted into the container (see below). Settings lists each login it found, did not find, or could not read.
- **Enter credentials.** Type the credentials in the dialog.

Each provider's form has a **How to get this** box: numbered steps to make a read only user or token in that cloud, commands to copy, and a link to the cloud's own page.

Fields by provider:

| Provider | Use my CLI login | Enter credentials |
| --- | --- | --- |
| Azure | Subscription (pick one) | Subscription ID, Tenant ID, Client ID, Client secret (a service principal) |
| AWS | Profile (pick one), Regions | Access key ID, Secret access key, Regions |
| Google Cloud | Project (pick one) | Project ID, Service account key JSON |
| Oracle Cloud | Profile (default `DEFAULT`), Regions | Tenancy OCID, User OCID, Fingerprint, Private key (PEM), Passphrase (optional), Regions |
| Hetzner | not offered | Project name, API token |
| DigitalOcean | not offered | Team name, Personal access token, Spaces access and secret key (optional) |
| Cloudflare | not offered | Account ID, API token |
| Proxmox VE | not offered | Address, Token ID, Token secret, CA certificate (optional) |
| VMware vSphere | not offered | Address, User, Password, CA certificate (optional) |

Regions are comma-separated, for example `us-east-1, us-west-2` or `us-ashburn-1`. With an AWS CLI login the list may be empty if the profile names a default region; entered credentials always need regions. For a Google service account key or an OCI private key, choose the key file (it is read in the browser and never drawn on screen) or paste it into a masked field with **Show key**. Key files over 64 KB are refused.

OmniKrux checks the login before it connects the account. Entered credentials are encrypted with the console's key before they are stored and are never sent back to the browser. A workload-identity source is not available yet.

A **Hetzner** account is one project and its API token. Make it in the Hetzner Console: open the project, then **Security**, **API tokens**. A **Read** token is enough to scan and plan. Applying changes needs **Read & Write**. The token names no project, so type the project's name yourself. OmniKrux stores the token encrypted and lends it to the Cloud app for each run; it is never written to a file or a state backend.

A **DigitalOcean** account is one team and a personal access token. Make it in DigitalOcean: **API**, then **Tokens**. To scan and plan, give it the read scopes `droplet`, `block_storage`, `vpc`, `firewall`, `database`, `domain`, `load_balancer`, `certificate`, `kubernetes`, `ssh_key`, `reserved_ip` and `snapshot`. Applying changes also needs create, update and delete for what they touch. A missing scope is named in the account's error. The token names no team, so type the team's name yourself. Spaces (buckets) use their own key pair: add a Spaces access key and secret key to see them; without it they are not read. The token and keys are stored encrypted and lent to the Cloud app for each run; they are never written to a file or a state backend.

A **Cloudflare** account is one account ID (32 letters and digits, shown in the dashboard) and an API token. Make the token in Cloudflare: **My Profile**, **API Tokens**, **Create Token**. To scan and plan, give it read access to `Zone`, `DNS`, `SSL and Certificates` and `Workers R2 Storage`, and `Account Settings` read for the drift watch. Applying changes needs `Zone Edit`, `DNS Edit`, `SSL and Certificates Edit` and `Workers R2 Storage Edit`. When a permission is missing, the error names it.

Connecting, removing and each cluster you add are written to the [audit log](https://omnikrux.com/docs/user/audit-and-settings#audit).

A **Proxmox** account is one server or cluster, on your own network:

- **Address** is the API's, such as `https://pve.lan:8006`. A private or loopback address is only reached when its host is listed in the hub's `OMNIKRUX_ONPREM_HOSTS` setting (comma-separated, for example `pve.lan,192.168.1.2`; with Helm, the `onpremHosts` value). Without it, connecting is refused and the message names the setting. Link-local and cloud metadata addresses are always refused.
- **Token** is an API token, made under **Datacenter**, **Permissions**, **API Tokens**, with its ID written `user@realm!tokenname`. The role `PVEAuditor` on `/` is enough to scan and plan. Applying changes needs more on what they touch, for example `PVEAdmin`. With privilege separation on, give the role to the token itself.
- **CA certificate** is for a self-signed server: paste `/etc/pve/pve-root-ca.pem`. OmniKrux then trusts only that authority for this account, and the certificate must be made for the name or address you typed. There is no option to skip the check.

The token is stored encrypted and lent to the Cloud app for each run; it is never written to a state backend or the code. **Replace keys** keeps the CA certificate unless you paste a new one.

A **VMware** account is one vCenter:

- **Address** is the vCenter's, such as `https://vcenter.lan`. A private address needs its host in `OMNIKRUX_ONPREM_HOSTS`, as for Proxmox above.
- **User** and **Password** sign in to vCenter. The **Read-only** role on the vCenter, with **Propagate to children**, is enough to scan and plan. Applying changes needs a role that may change what they touch, for example **Administrator**.
- **CA certificate** is for a certificate your computers do not already trust: paste the vCenter's root certificate. OmniKrux then trusts only that authority for this account. There is no option to skip the check.

The password is stored encrypted and lent to the Cloud app for each run; it is never written to a state backend or the code. **Replace keys** keeps the CA certificate unless you paste a new one.

### Mount an existing CLI login

Uncomment the mounts for the providers you use under the hub in `docker-compose.yml`, then run `docker compose --profile all up -d` again. The destination folders are the image defaults, so keep them as shown:

```yaml
    volumes:
      - ~/.kube:/kube:ro
      - hub-data:/data
      - ~/.azure:/cloud/azure:ro
      - ~/.aws:/cloud/aws:ro
      - ~/.config/gcloud:/cloud/gcloud:ro
      - ~/.oci:/cloud/oci:ro
```

On Windows write the sources as `${USERPROFILE}/.aws`, `${USERPROFILE}/.oci` and `${APPDATA}/gcloud`. Only the hub needs these folders: the apps get cluster credentials from it.

Provider notes:

- **Azure on Windows.** The Azure CLI encrypts its login cache for your Windows user, so the Linux container cannot read it. Use **Enter credentials** with a service principal (subscription ID, tenant ID, client ID and client secret).
- **Google Cloud.** Run `gcloud auth application-default login` on the host so the mounted folder holds Application Default Credentials.
- **Oracle Cloud.** Keep the API signing key and any session token file inside the mounted OCI folder.
- **AWS.** Sign in with `aws configure` or `aws sso login` on the host.
- **Permissions on Linux.** The container runs as uid 10001. If your login files are readable only by you, run the hub with `user: "<your uid>:<your gid>"` in `docker-compose.yml` and a data directory you own for `/data`. Keep credential files private.
- **Expired logins.** If a login has expired, OmniKrux says which command to run on your machine; run it and use **Check now**.

## Discovered clusters

After an account is connected, OmniKrux checks it for clusters right away, then every 600 seconds by default. Change the interval by adding `OMNIKRUX_CLOUD_DISCOVERY_SECONDS: "900"` under the `hub` service's `environment` in `docker-compose.yml` (Helm: `hub.extraEnv`) (a whole number of at least 60; OmniKrux refuses to start otherwise). **Check now** on an account in Settings checks it immediately. A check that does not finish within 60 seconds is reported as such.

Review what was found under **Discovered clusters** on Kubernetes Home. In Pods, a **New clusters found** notice links to the same list. Each account has its own group showing, for every cluster, the region, Kubernetes version, node pools, an environment label (Production or Development, when OmniKrux can tell from tags or the name) and its state:

| State | Meaning |
| --- | --- |
| New | Found and not added yet |
| In OmniKrux | Already added |
| Dismissed | You dismissed it |
| Can't add: ... | Not addable, with the reason (for example a private API endpoint, or an AKS cluster that uses local accounts instead of Microsoft Entra ID) |

Tick clusters (up to 50 at a time) and choose **Add N clusters**. Clusters that fail to add are listed with the reason; the rest are added. **Dismiss** hides new clusters you do not want, and the audit log records who did it. A cluster the last check no longer found says "Not found at the last check" and cannot be added until it is found again; if it stays gone for 30 days and was never added, it leaves the list. A cluster whose details the cloud sends unreadable is skipped with a note naming it, and the rest of the account is still checked. If OmniKrux can no longer read an account's stored credentials, its check is shown as failed.

Private clusters (an API endpoint the console cannot reach directly) cannot be added yet.

## Edit an account and replace its keys

In Settings, **Edit** on an account changes its name and, for AWS and Oracle Cloud, its regions. **Replace keys** asks for new keys, checks them first and keeps the old ones if the check fails. The new keys must belong to the same cloud account, so environments and history stay. A Hetzner token names no project, so OmniKrux compares what the new token can see (servers, networks, SSH keys, firewalls) with what the account had, and refuses a token from another project. For the same reason one project cannot be connected twice. A DigitalOcean token is checked the same way. Replacing it also replaces the Spaces key, so type the Spaces key again or buckets are no longer read. Keys are never shown again. An Oracle Cloud account also takes a Customer Secret Key (access key and secret, made in the Oracle Console under your user's Customer secret keys), needed only to keep OpenTofu state in an Oracle bucket. OmniKrux shows only that it is set, with **Replace** and **Remove**.

## Remove accounts and clusters

In Settings:

- Removing a **cloud cluster** removes it from OmniKrux and dismisses its discovery entry. Nothing changes in the cloud.
- Removing a **cloud account** disconnects its clusters from OmniKrux too. The Cloud app forgets that account's resources and change history. Environments in Build, their code and final snapshots stay, but cannot be planned or removed until you add the account again. Nothing changes in the cloud.

## Kubeconfigs that use cloud login plugins

The image includes no login plugin. OmniKrux makes the token itself from the mounted cloud login or the kubeconfig: for `aws`, `aws-iam-authenticator`, `oci` and `gke-gcloud-auth-plugin` when those tools are not installed, and for `kubelogin` with `-l azurecli`, `devicecode` or `interactive` (from the mounted Azure CLI login) or `-l spn` with a client secret (a service principal, on the public Azure cloud, its tenant given as the tenant id and not a domain name). The other `kubelogin` logins (certificate, managed identity, workload identity, password, `azd`) are not supported in the ready image: connect the subscription under Settings, or convert the kubeconfig to `spn`. Running from source, an installed `kubelogin` still handles them.

OmniKrux runs only these known login tools, and only with arguments that ask for a token: an `exec` command such as `sh` or `python`, a path to a program, or arguments that read or write local files are refused when you add the kubeconfig. The command gets a small environment: what it needs to run and reach the network, never OmniKrux's own settings such as the secret key. The token of an `aws` or `aws-iam-authenticator` login goes only to an EKS address (`*.eks.amazonaws.com`), and a `kubelogin` login only to an AKS address (`*.azmk8s.io`) with the cluster's own `--server-id`.

A pasted or uploaded kubeconfig may not log in through `gke-gcloud-auth-plugin` or `oci`, because those clusters are reached by IP address and the token could not be checked against the server: add GKE and OKE clusters through a cloud account. The name of an EKS cluster in an `aws` login can't be matched to its endpoint, so check it at import. A `proxy-url` is accepted only from the mounted kubeconfig file.

A kubeconfig you paste or upload may not name local files (`tokenFile`, `client-certificate`, `certificate-authority` and the like); put the contents in the `-data` fields instead. A kubeconfig file the hub reads at start may name files, but only inside its own folder.

To allow another login tool, list its name under the hub's `environment`, for example `OMNIKRUX_EXEC_PLUGINS: my-login`. The tool must be on the image's `PATH`, and OmniKrux then runs it with any arguments, so allow only a tool you trust.
