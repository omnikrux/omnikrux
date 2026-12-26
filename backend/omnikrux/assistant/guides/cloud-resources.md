---
title: "Cloud resources"
---
# Cloud resources

The Cloud app shows what runs in your cloud accounts, across AWS, Azure, Google Cloud, Oracle Cloud, Hetzner, DigitalOcean, Cloudflare, Proxmox VE and VMware vSphere, in one place. Open it with `Alt 5`. It uses the cloud logins you keep in Settings, Cloud accounts, the same ones that find Kubernetes clusters (see [Connect cloud accounts](https://omnikrux.com/docs/user/cloud)). With no login yet, the app says so and links there.

Reading, searching and debugging only read. Something in a cloud account is created, changed or deleted only when you apply a plan in [Build](#build).

## What it reads

| Cloud | Reach | How |
| --- | --- | --- |
| Azure | every subscription the login sees | Azure Resource Graph |
| Google Cloud | every project the login sees | Cloud Asset Inventory |
| Oracle Cloud | every compartment, in each subscribed region | Resource Search |
| Hetzner | the token's project | the Cloud API's lists |
| DigitalOcean | the token's team | the API's lists, and the Spaces API for buckets |
| Cloudflare | the token's account | the API's lists: zones, DNS records, certificates and R2 buckets |
| Proxmox VE | the server or cluster | its API: VMs, containers, their disks, bridges, SDN networks and firewall rules |
| VMware vSphere | the vCenter | the vSphere API: VMs, their disks, port groups, datastores, hosts and clusters |
| AWS | the login's account and its assume-role targets | Resource Explorer when it is on, otherwise the Tagging API, plus direct lists of about 50 types |

Each cloud's search service is free to call. When it is off (Resource Explorer not set up, or the Cloud Asset API not enabled on a project), Cloud reads the core types directly instead: virtual machines, disks, networks, firewalls, databases, buckets, DNS zones, load balancers, certificates and Kubernetes clusters. The account then shows a notice that says what is missing, with a link to turn the search service on in the cloud's console. Organization wide discovery (AWS Organizations) is not used.

On AWS, Cloud also reads Lambda, ECS, ECR, DynamoDB, ElastiCache, SQS, SNS, EventBridge, Step Functions, API Gateway, CloudFront, WAF, IAM, KMS, Secrets Manager, CloudWatch, Auto Scaling, EFS and Backup, and the network parts (NAT gateways, Elastic IPs, internet gateways, route tables, network interfaces, VPC endpoints, Transit Gateways), each region on its own. Secret values are never read: Secrets Manager and Parameter Store give only their names, and environment values, user data and passwords inside connection strings are hidden before anything is stored.

A few reads are ordinary billed requests at the cloud's smallest per-request rate: listing S3 buckets (only when Resource Explorer is off) and reading a bucket's settings when you open its detail.

The login needs read access:

- Azure: Reader on the subscriptions it should see.
- AWS: `ReadOnlyAccess` or `ViewOnlyAccess`.
- Google Cloud: Viewer on the projects it should see.
- Oracle Cloud: a policy that lets the user `inspect all-resources` in the tenancy.
- Hetzner: a **Read** API token of the project.
- DigitalOcean: a personal access token with the read scopes, and a Spaces key for buckets (see [Cloud accounts](https://omnikrux.com/docs/user/cloud#connect-an-account)).

## Hetzner

A Hetzner project is scanned, split, written as code, planned, applied and graded like the other clouds. The differences:

- The Build tab offers six types: network, firewall, virtual machine, disk, load balancer and certificate. Everything else the scan finds is shown and written as Hetzner's own code.
- A server's system disk comes with its server type.
- Hetzner has no activity log, so drift is found by the scheduled check and **Check now**, not by watching changes.
- Applying changes needs a **Read & Write** token.
- Written code refers to other Hetzner resources by their number, and does not carry SSH keys or user data, which Hetzner never gives back.
- State stays in OmniKrux. A Hetzner bucket cannot hold it yet.

## DigitalOcean

A DigitalOcean team is scanned, split, written as code, planned, applied and graded like the other clouds. The differences:

- The Build tab offers all ten types. A droplet's system disk comes with its size, a database keeps a public host name (limit it with trusted sources), and a firewall rule can only allow.
- DigitalOcean has no activity log here, so drift is found by the scheduled check and **Check now**.
- Applying changes needs a token with write scopes.
- Written code does not carry SSH keys or user data.
- A reserved IP attached to nothing has no clear home in a split.
- State stays in OmniKrux. A Spaces bucket cannot hold it yet.
- Droplets and Kubernetes nodes are priced from the account's sizes list, which needs the `droplet:read` scope. Databases, volumes, load balancers and Spaces show "No price" with the reason.

## Cloudflare

A Cloudflare account is scanned, split, written as code, planned, applied and graded like the other clouds. The differences:

- It holds DNS zones (with their records), certificates and R2 buckets. The Build tab offers DNS zone and certificate. R2 buckets are scanned and written as plain OpenTofu, with no neutral type.
- R2 buckets are read in the default, EU and FedRAMP jurisdictions, and each bucket shows which one it is in. A jurisdiction the token cannot read is listed under **Coverage**, and the rest of the scan goes on.
- Drift is found from the account's audit log, which is free, and by **Check now**. The token needs `Account Settings` read for it.
- Grades include DNSSEC off on a zone, a public R2 bucket and a certificate about to expire. DNSSEC has a **Fix** that adds it as a plan.
- Cloudflare lists no prices through its API, so every line shows "No price" with that reason.
- The token is only lent per run and passed to OpenTofu as `CLOUDFLARE_API_TOKEN`. It is never in the written code or the state.
- State stays in OmniKrux. An R2 bucket cannot hold it yet.

## Proxmox VE

A Proxmox account is scanned, split, written as code, planned, applied and graded like the other clouds. The differences:

- VMs and LXC containers, SDN networks and subnets, bridges and the cluster and VM firewalls are read. A node is the region. Disks show inside their VM. OmniKrux does not look for Kubernetes clusters.
- Code uses the `bpg/proxmox` OpenTofu provider. **Build** can create VMs, disks, SDN networks and firewall groups; what already exists is taken over with **Split** and **Write the code**, not **Adopt**.
- **Write the code** leaves a cloud-init user and password as they are, and lists that as an exception: Proxmox does not give them out.
- There is no activity log to read, so drift is found by the scheduled check and **Check now**.
- Grades check for a VM or container whose firewall is off on a bridge, and one in no backup job. Neither has a **Fix**: turning a firewall on can cut access, and a backup job needs a storage and a schedule you choose.
- There is no cost data for your own hardware, and no price is shown.
- A Proxmox environment cannot be copied to or from a cloud.
- When the account has its own CA certificate, runs trust only that authority. This works in the shipped Linux image.

## VMware vSphere

A vCenter account is scanned, split, written as code, planned, applied and graded like the other clouds. The differences:

- VMs, templates, port groups, datastores, hosts and clusters are read. The datacenter is the region. Disks show inside their VM. vSphere tags are not read, so **Split** groups VMs by their folder. OmniKrux does not look for Kubernetes clusters.
- Code uses the `hashicorp/vsphere` OpenTofu provider. **Build** can create VMs from a template, disks on them and distributed port groups. It asks for the resource pool, datastore and distributed switch by their IDs, under **Extras**. What already exists is taken over with **Split** and **Write the code**, not **Adopt**.
- There is no event feed, so drift is found by the scheduled check and **Check now**.
- Grades check for a VM with a snapshot older than 7 days, and one powered off for more than 30 days. Each says what to do; neither has a **Fix** as a plan.
- There is no cost data for your own hardware, and no price is shown.
- A VMware environment cannot be copied to or from a cloud.
- When the account has its own CA certificate, runs trust only that authority. This works in the shipped Linux image.

## Freshness

Every account is read every 15 minutes and when you press Refresh. A Refresh never starts a second read of an account that is already being read. During the first read each account shows how far it got. Each account says when it was last read ("Updated 3 min ago").

An account that cannot be read shows its error, how to fix it (for example "Sign in again in Settings, Cloud accounts" for an expired login) and when it last succeeded. Its resources stay visible, marked as not current, and so does every resource of an account not read for 45 minutes. When a cloud limits requests, Cloud waits and tries again.

## The landing page

- **Services by environment:** a grid with one row per service and one column per environment, each cell counting the resources, split by region when you use more than one, and showing their clouds when you use more than one. Environments named `prod` or `production`, or starting with `prod-` or `production-`, have a lock. Select a cell to search for it.
- **In code:** for AWS, Azure, Google Cloud and Oracle Cloud, how many resources are in code out of all that were found, and where the rest stand: in code with exceptions, needs you, made by the cloud, owned elsewhere or not in code yet. **Split into states** opens the review below.
- **Not grouped:** resources with no service tag.
- **Needs a look:** shown above the grid, riskiest first: admin ports open to the internet, public buckets, certificates that expire within 30 days, accounts that fail, waste (stopped virtual machines that still hold disks, AWS, Azure, Google Cloud and Oracle Cloud disks attached to nothing, final snapshots waiting for removal) and resources with no owner tag. Each row names the worst item and the next step, and **Show** lists what it found. The box is hidden when nothing needs a look. Certificates show the days left, in red under 7 days.
- **Recent changes:** resources that appeared, disappeared or changed state between two reads.

The service comes from the tag `service`, `app`, `application` or `project`, and the environment from `env`, `environment` or `stage` (tag names in any case). The owner tag is `owner`, `team` or `contact`. A resource with no service tag is "Not grouped". The tag values `unknown`, `none`, `tbd` and `n/a` count as no tag.

## Inventory, map and coverage

Next to the landing page, the top of Cloud has three read only views of everything the scan found. Each says when its data was read.

- **Inventory:** resource types by category on the left, with how many there are and how many need a look. Select a type for its table. Core types have their own columns, other types show name, id, region, account, tags, creation date and state. Click Name, Created, State or Ownership to sort the whole table, not only the page you see; the order stays in the address. Select a row to open the Inspector beside the table: details and every property the cloud returned (open the branches, copy one value or the whole document), networking and security, tags, changes, related resources, and who owns it with the reason: not in code yet, made by the cloud, owned elsewhere, or in OmniKrux. Search and the Map open the same Inspector.
- **Map:** one column per region, one territory per service and environment, one tile per resource. Resources the cloud made, resources owned elsewhere and resources in no service sit below. A crowded territory folds its tiles by type. Select a territory's name to show that group alone, with **All / group** above to go back. Select a tile to open the Inspector. The Inspector and a resource's details have **Show on map** and, for AWS, Azure and Google Cloud, a link to the resource in the provider's console.
- **Coverage:** what was and was not read, per service and region. A refused read shows the exact action to allow, with a button that copies it. Regions not enabled in the account are listed, and so is the time of the next scan.

On Azure every resource is read with its properties and resource group, and the secrets among them (startup data, scripts, app settings values, connection strings, keys and passwords) are hidden before anything is kept. Resources in a group that another resource manages (such as the node group of an AKS cluster) and the system disk of a virtual machine count as made by the cloud. Coverage has one row per subscription and one per resource type, and a refused subscription asks for the Reader role. So does one the login can read only in part: what it stops showing is kept, not treated as deleted. Resources of a deployment stack made on the subscription count as owned elsewhere. Certificates kept inside a Key Vault are not read. The users, groups, service principals and managed identities that hold a role are listed under Security and identity, by their Microsoft Entra object id (managed identities by name), with their roles.

On Google Cloud every project the login sees is read through Cloud Asset Inventory, with its labels and properties, and the secrets among them (startup scripts, instance metadata values, environment variables and keys) are hidden before anything is kept. Coverage has one row per project, and a project the login cannot read asks for the Viewer role. Resources Google made for you (such as the virtual machines of a GKE node pool, default service accounts and snapshots) count as made by the cloud; resources managed by Config Connector or Deployment Manager count as owned elsewhere.

On Oracle Cloud every compartment is found through Resource Search in each subscribed region, then the common types (virtual machines, volumes, networks, security lists, databases, buckets, DNS zones, load balancers and OKE clusters) are read in full with their compartment and tags. Instance metadata values other than SSH keys are hidden before anything is kept. Coverage has one row per region and one per resource type, and a region or type the login cannot read asks for read access. The default security list, route table and DHCP options of a VCN, boot volumes, the nodes of an OKE cluster and backups count as made by the cloud. Users, groups and dynamic groups of every identity domain are listed with the policy statements that grant them; this needs `read all-resources` in the tenancy, and coverage says when it was not read in full.

The first scan of a new AWS or Azure account opens a page that shows each read as it happens. You can leave it, the scan goes on.

## Split into states

For AWS, Azure, Google Cloud and Oracle Cloud, the **Split** tab proposes how to divide what the scan found into OpenTofu states: one per service and environment, with shared things in a foundation. On Azure the resource group guides the grouping first, on Google Cloud the project and its `service` label, on Oracle Cloud the compartment and its `service` tag. Nothing changes in the cloud. Scan the account first.

Each state shows its region, how many resources it holds, why they are grouped and whether OmniKrux is sure. Resources with nothing to go by are in **No clear home**. You can:

- Open a state to see its resources, search them by name or type, and move one, several or all that match to another state of the same account, to **Leave out** or to **New state...**, which makes a proposed state with a name you type. A resource's details have the same move.
- Rename a state, split it by type, or tick two or more and merge them. A state name has lowercase letters, digits and single hyphens, up to 90 characters. Split by type and Accept all ask you to press twice.
- Accept one state, the ticked ones or all. An accepted state becomes an environment in Build, and from then on it is changed there. To undo an acceptance, choose **Undo accept** on the state (press twice): it goes back to proposed and its empty environment is removed. This works until something has been applied; after that, remove the environment in Build.

When the resources that can be in a state change, the proposal says it is out of date and cannot be changed or accepted until you **Propose again**. Accepted states and your own changes (renames, merges, splits and moves) stay. If you remove a cloud login and add the same account again, its accepted states and environments come back to it.

## Write the code

For the accepted states, **Write the code** reads each resource and writes OpenTofu code that is proven by a plan with 0 changes, then imports the resources. It only reads the cloud: a plan that would create, change or delete anything imports nothing.

- Start it from the **Split** or **Write the code** tab; before the first run you pick which accepted states to write. Foundation states go first. Each state shows its step: writing, polishing, planning, importing, then done, needs you or failed, with the reason in plain words, and how many of its resources are in code. The state's name opens it in Build. If resources it holds no longer exist, the row says it is out of date.
- You can leave the page, and the run goes on after a restart. **Cancel** stops each state after the step it is on and keeps what is done.
- To add one more resource to an accepted state, open its details and use **Adopt**. That state's code is written again.
- To change one resource that Build can write, open its details and select **Edit as a plan**. OmniKrux puts it in a state if it has none, writes the code and opens the plan editor. When the code is not written yet, it asks you to confirm first. Resources Build cannot write do not show it.
- A state built by hand in Build is not written from the cloud.

When something cannot be decided alone, you get one question with a suggested answer, for example a password AWS never gives back (make a new one used from the next change, use an OmniKrux secret, or leave it out with a written reason), a resource that fits two states, or a read the cloud refused. A question holds back only its own resource. Questions with the same kind and the same choices are grouped, for example "12 resources ask: password": untick any resource to leave it out, then **Answer all** once. The result says how many were answered, and a failure stays open with its reason. With **Use an OmniKrux secret** you can also **Add a new secret** by typing a name and a value on the spot; the value is stored encrypted and never shown again. Every answered question stays in an **Answered** list for its state, folded by default. **Change** reopens it with the old answer selected, and the state is marked "Write again to use the new answer" until you write it again. Change is not available while a run is going on that state.

Every resource then shows where it stands in lists and details: **In code**, **In code with exceptions** (with the reason), **Needs you** or not in code yet. The landing page counts them, and what you left out, with the time of the last plan.

## Grade

**Grade**, at the top of Cloud, scores what the last scan found from 0 to 100 with a letter: A from 90, B from 80, C from 70, D from 60, F below. It reads only what the scan already stored, so it adds no cloud calls. The rules cover AWS, Azure, Google Cloud and Oracle Cloud, in four categories: security, reliability, cost and tidiness.

Each rule that applies to a resource is one check, weighted by severity: high 10, medium 4, low 1. The score is the weight that passed out of the weight that was checked. A rule whose data the scan could not read is **not checked**, never passed, and the page lists why, such as a read the cloud refused. With nothing checked there is no score. Resources the cloud made itself are not graded, Low findings alone never give an F, and a resource or environment checked only on tag rules says so instead of a score.

The page shows the letter of everything, one per category and one per environment, then the findings by severity, each with why it matters and how to fix it. Findings of one rule are grouped, and can be opened one by one or dismissed together. Filter by environment, category, severity and status. A finding turns **resolved** after the first scan that no longer sees the problem. **Dismiss** asks for a reason and for how long: until you reopen it, 30 days, 90 days, or until a day you pick (up to a year ahead). It counts as passed while it lasts. A finding put aside until a day opens again by itself the day after, and counts as new for the bell notice if the problem is still there; if the problem is gone by then it turns resolved and stays gone. **Reopen** brings it back at once. Dismissing, reopening and the date passing are written to the audit log, without your reason text for the last. A finding with a safe change in code also has **Fix**, which makes the plan for it in the resource's environment; nothing changes until you apply it. The others show how to fix them by hand.

Cost findings say what cleaning them up would save a month, at the cloud's public list price: a disk attached to nothing, the disks of a stopped VM, and AWS gp2 volumes that gp3 would make cheaper. Where no price is known (other clouds, other rules) the finding says **Price not known**, and the sum above the list leaves it out and counts it. When a scan finds new problems, the bell gets one notice that holds only the count. The first scan of an account gives none.

The **Map** shows a grade letter on each group and resource, and marks resources with drift waiting to be decided.

The Inspector shows the score and open findings of one resource, and the overview shows the letter of everything.

## Interactive and Code

The switch beside the tabs at the top of Cloud picks how you edit, and your browser remembers it. **Interactive** is forms and diagrams. **Code** shows the OpenTofu files: pick an environment in the folder tree, edit a file and press **Make plan** or `Ctrl+S`. The saved code does not change until you apply that plan; discard the plan and your edit is gone. A pending drift decision appears in the file under the line it concerns, with **Accept** and **Put it back**. A design made in Build is read only here: edit it in the form. Code that points a resource at another account, project or compartment, or imports one, needs Operator on all of Cloud, not only on this environment.

For a resource in code written from your cloud, its details also have a **Written code** section, with the same switch for that one resource: a form of its fields, or its block of code. Sensitive values are not shown. Saving makes a plan too. If someone else changed the code in the meantime, you are asked to reload before planning.

## Search

The search box filters as you type. Words match the name, id, IP addresses, type, region, account and tags. You can also narrow by field:

| Write | Finds |
| --- | --- |
| `env=prod` | resources tagged `env` with a value starting with `prod` |
| `type:vm` | a kind (`vm`, `disk`, `network`, `firewall`, `database`, `bucket`, `dns`, `lb`, `certificate`, `kubernetes`) |
| `cloud:azure` | one cloud (`aws`, `azure`, `gcp`, `oci`, `hetzner`, `digitalocean`, `cloudflare`, `proxmox`, `vsphere`) |
| `region:`, `account:`, `state:` | by region, account name or state |
| `group:shop` | an Azure resource group |
| `service:checkout`, `env:prod` | by service or environment; `none` finds resources without that tag |

Put a value with spaces in quotes: `service:"web shop"`. Results are grouped by service.

## Details

Open a resource to see what Cloud keeps about it: cloud, account, region, state, tags, IP addresses and when it was first and last seen. For the ten core kinds above, Cloud also reads the details live from the cloud when you open them: size, versions, firewall rules, listeners and so on. For example, a bucket shows versioning and encryption (Azure: versioning), an AWS virtual machine shows its disks and firewall rules, a database its backups, and an AWS network its peerings. A value Cloud may not read is left out. They are kept, so when the live read fails the panel shows the last details with the error.

The Inspector's tabs are **Details** (the above), **Changes**, **Health**, **Networking and security**, **Tags**, **Related** and **Ownership**. Each tab reads the cloud when you open it and keeps its answer. When a read fails, the tab says which read failed and how to fix it, often naming the exact permission to grant, and shows the last answer with its age. The other tabs keep working.

### What changed

The cloud's own audit history for the resource, newest first, 50 at a time with **Load more**: who did it, the action in plain words, when, and the source IP. Open an entry to see the raw event, with secret fields removed. Changes OmniKrux saw between its own reads are mixed in by time and labelled "Seen by OmniKrux". With nothing to show, the tab says so and names how far back the cloud keeps its history.

| Cloud | Source | Window |
| --- | --- | --- |
| AWS | CloudTrail event history (at most two requests a second per account) | 90 days |
| Azure | Activity Log | 90 days |
| Google Cloud | Admin Activity audit logs | 400 days |
| Oracle Cloud | Audit | 90 days |

### Health

The resource's state and the cloud's free status checks: for example the system and instance checks of an EC2 instance, Azure Resource Health, a database's status, or the health of a load balancer's targets. There are no metrics and no charts; metrics will come from the Monitoring app later.

### Access

Two lists, in plain sentences, to read and never to change:

- **Who can reach it:** the network rules in front of the resource, in the order the cloud checks them, and whether the internet can reach it at all. A bucket has no network rules in front of it, so Cloud says whether it is public, as of the last sync, or that it isn't sure (always so for an Azure storage account that allows public blobs, and for a Google bucket without uniform access that has no public grant, since single files in it can be public). An AWS bucket's answer is read when you open the bucket and is trusted for 24 hours; after that, the next sync forgets it until you open the bucket again.
- **Can act on it:** who has rights on it. AWS: the resource's own policy, plus roles and users whose attached managed policies name it (best effort). Azure: role assignments at the resource and above. Google Cloud: IAM on the resource and its project. Oracle Cloud: policies that name its compartment.

When a rule has a condition or a wildcard Cloud can't resolve, it says "not sure" and why. The first 50 show, with **Show all**.

### Check a path

Virtual machines, databases and load balancers have **Check a path**, and the landing page has **Can A reach B?** next to the search. Pick where traffic starts (a virtual machine, a load balancer or the internet), where it goes (a virtual machine, a database or a load balancer), the port and TCP or UDP. Cloud works out the answer from the cloud's own rules:

| Cloud | Rules it reads |
| --- | --- |
| AWS | security groups, network ACLs, route tables, internet and NAT gateways, peering |
| Azure | network security groups on the subnet and the network interface, route tables, peerings |
| Google Cloud | firewall rules (priority and deny), routes; a firewall policy from the organization makes the answer "Not sure" |
| Oracle Cloud | security lists, network security groups, route tables |

The answer is **Reachable**, with each step that let it through; **Blocked**, naming the rule or missing route with a link (and when only the route is in the way, it says so, because the rules would let the traffic in once a route exists); or **Not sure**, with the reason. A path between two clouds, or through a VPN, an on-premises network or a network appliance, is "Not sure": Cloud can't see inside those. So is a path that leaves through a NAT or internet gateway when the far end has rules about who may connect, since it sees a different address. So is a path from the internet to a virtual machine whose only public address is IPv6, which the check does not read. Cloud never uses the clouds' paid path analyzers.

### Canvas

A network (a VPC, VNet or VCN) and each cell of the services grid have a **Canvas** view: the network's subnets, resources and gateways laid out automatically, with lines for real connections (rules, routes, peerings and load balancer targets). A path check is drawn on it: green when reachable, the blocking rule in red with its name. Drag or use the arrow keys to move, zoom with the buttons or `Ctrl` and the mouse wheel, `Tab` through the blocks and press `Enter` to open one. Above about 300 parts, Cloud groups resources by subnet and says so. The canvas is read only and has its own address, so Back, Forward, reload and a shared link work. While a sync runs it is drawn from the last scan, without routes or rules. When the login may not read one part, such as the target groups, the canvas draws the rest and says what is missing.

### Permissions for debugging

On top of the read access above:

- AWS: `ReadOnlyAccess` covers it. A narrower policy needs `cloudtrail:LookupEvents` for What changed, and `iam:ListPolicies`, `iam:GetPolicyVersion`, `iam:ListEntitiesForPolicy` and `s3:GetBucketPolicy` for Can act on it.
- Azure: Reader on the subscription.
- Google Cloud: Viewer on the project, with the Cloud Logging API enabled. A narrower role needs Logs Viewer for What changed and Security Reviewer for Can act on it.
- Oracle Cloud: `read all-resources` in the tenancy instead of `inspect`, so Cloud can read network rules, audit events and policies.

Every message about a missing permission names the exact grant.

## Keys

| Key | Does |
| --- | --- |
| `/` | Focus the search, or the filter of the view you are on |
| `↑` `↓` | Move through the results |
| `Enter` | Open the selected resource |
| `Escape` | Clear the search |

On a narrow screen the services grid scrolls sideways.

## Where the data lives

The Cloud app keeps its own copy of what it read, in its data volume. Your logins stay in the hub: the app borrows a short-lived credential for each read, and the hub lends cloud credentials to no other app. Removing a login in Settings drops its resources from Cloud at the next read.

## Build

Build lets you create and change resources on a diagram while OmniKrux writes the OpenTofu code for you. Open it with the **Build** tab at the top of Cloud.

### Environments

A service has environments, for example `orders` with `dev`, `staging` and `prod`. Each card has one status line, for example "In sync, applied 2 h ago" or "Edited since the apply 3 d ago" (saved changes that no apply has carried out), and a lock when it is protected. **New environment** asks for a service, a name (lowercase letters, numbers and hyphens), an account and a region.

An environment written from the cloud has no diagram: its page lists the resources in code, with their code files, and **Check against the cloud** plans it again. Open a resource to change its fields, or switch to **Code** to edit the files. **Remove** forgets it and its code in OmniKrux and deletes nothing in the cloud.

### Editing

Add a type from the palette (click it, or drag it onto the diagram): network, firewall, VM, disk, database, bucket, load balancer, certificate, DNS zone or Kubernetes cluster. Drag one block onto another to connect them, or pick the connection in the side form. The form asks for the common fields, and **Extras** takes any other argument of that cloud's provider. Sizes and images are the cloud's own names, such as `t3.medium` or `Standard_B2s`. A field that is not valid says why next to it. A data disk keeps its place on its machine (`scsi1`, `disk2`, `/dev/sdg`, LUN 1) when you add or remove other disks; on AWS a machine takes up to eleven data disks. `Delete` removes the selected block. Delete a block and **Undo** (or Ctrl+Z) brings it back.

The code drawer below shows the generated `.tf` files and marks the lines changed since you opened the environment. Edits are saved as you go. Nothing is sent to a cloud while you edit. A save never overwrites someone else's work: if another person saved the environment after you opened it, a bar says so, and you choose **Load the saved version** or **Save mine over it** (press it twice to confirm).

### Graph

The **Graph** button on an environment shows what is inside its state: one box per resource, with a line to each resource it depends on, as the state file records it. Columns run from left to right: from other states (resources it only looks up, drawn dashed), network and access, building blocks, running things, and what uses them. A state with more than 300 resources opens with same-type resources folded into one box with a count; **Fold same types** switches that.

Click a box (or reach it with Tab and press Enter) to highlight its lines and open the details of the resource, when the inventory has it. `Escape` clears the highlight. A box with drift decisions waiting is marked, and **Review the drift** opens them. An environment that has no state yet says so.

### Plans and applying

**Review plan** asks OpenTofu what would change. The diagram shows added resources in green, changed ones in amber and destroyed or replaced ones in red, and the list says each change field by field. **Apply** does it, with the output shown live. One run per environment at a time. If a run fails you see which resource failed and why, and you can plan again. An edit that changes no cloud resource can still be saved, with **Save the code**. A plan that leaves a bucket public says so next to **Apply**. A plan made before an update that could move a data disk is refused with "Plan again." The first run for a cloud downloads its OpenTofu provider, so it takes longer; a download that fails says so, with the raw log to open and **Retry** in Write the code.

Oracle Cloud runs use a session token the hub makes for each plan and apply from the stored API key; the key itself never leaves the hub. The token lasts one hour, so an apply still running after that stops, keeps in the state what it already applied, and asks you to plan again. Code written from Oracle Cloud can be edited and applied in Code mode, and adopted Oracle resources can be planned and put back on the Build tab. A new Oracle resource designed on the Build tab is planned in the account's root compartment.

### Protection and undo

- Environments named `prod` or `production`, or starting with `prod-` or `production-`, start protected, and every environment has a **Protected** switch. In a protected environment, a plan that replaces or deletes anything is applied only after you type the environment's name.
- Deletes and replacements wait 10 minutes. Until then, **Cancel the delete** stops them.
- With [compliance mode](https://omnikrux.com/docs/user/sign-in#compliance-mode) on, an apply in a protected environment, from Build or the versioned API, waits for a second person: the button says **Ask for approval** and the environment shows **Waiting for approval**. Another person with Operator on that environment (not the one who asked, not a service token) approves it, with an optional reason, or rejects it with a reason, in the plan. The approver sees the same price and public warnings as the requester. Approving runs the saved plan as an apply by the requester, with who approved it in the audit log; if the state moved on meanwhile, OpenTofu refuses the stale plan. Approving checks again that the requester still has Operator there, with their roles as they are now: if not, the request ends as **The requester no longer has access**, the audit log records it and nothing runs. An approval from a break-glass sign-in is allowed, and the plan and its audit record say so. **Cancel** withdraws a request. A request expires after 24 hours. A break-glass sign-in applies at once, with a warning notice.
- When a plan deletes a database or a disk, it says whether a final snapshot or backup is taken first, with its name and the day it is removed, for example: a final snapshot named orders-db-final is taken before the delete and removed on 14 Dec. AWS disks and databases, Google Cloud disks and databases, and Azure disks get one; Azure databases don't. For an Azure disk OmniKrux takes the snapshot itself, and if that fails the delete does not happen.
- Final snapshots are kept 7 days, then OmniKrux removes them. They are listed under **Final snapshots** on the environment page, with what each was, when it was taken, when it is removed and its state, and the environment card counts them. **Keep** stops the removal for good: the snapshot is then yours to delete in the cloud console. OmniKrux removes only a snapshot it recorded and tagged; if the tag or the id no longer match, it leaves the snapshot alone and the row says why. A removal that fails is tried again, with the reason on the row. Removed rows stay listed for 30 days. An environment cannot be removed while its final snapshots still wait for removal: keep them, or remove it after that day.
- Google Cloud removes its database backup after 7 days itself; OmniKrux lists it but never removes it.

Plans, applies, cancels, adoptions, protection switches, secret reveals, and each snapshot removal or keep are written to the audit log first. If the audit log cannot be written, nothing happens.

### Secrets

Passwords that a new resource needs are generated by OmniKrux, stored encrypted and kept out of the code. **Show** in the resource's form reveals one for 30 seconds.

### Adopting what already exists

A suggested service and environment (from your tags) has an **Adopt** button. You see which resources come in and which are skipped, because the type is not supported or another Terraform seems to manage them (you can still tick those). OmniKrux writes the definitions and shows an import plan. Adopting is finished when that plan changes nothing: for each difference, press **Accept into code**, or apply to put back what is written. To undo an adoption, open the environment and press **Stop managing** twice: OmniKrux forgets its code, state and answers, and every cloud resource stays as it is. The button shows only when every resource in the environment was adopted.

### Copying, moving and rebuilding

**Copy** (in the environment's bar) makes a new environment from this one. You give the new name, the account and the region. The dialog shows the values it carries over as editable fields, so you can change a size or a version before anything exists. OmniKrux then makes a plan of creates for you to review; the original is not touched. Secrets are never copied: the new environment gets new ones when its plan is made. A copy starts unprotected, unless its name is prod, production or starts with prod- or production-. A name that is already used is refused: "An environment named X already exists."

Pick an account of another cloud and the copy becomes a move between clouds. Each size is matched to the nearest one on the target cloud, and you can change any match. A size with no equivalent reads "No equivalent size, pick one", and the plan waits until you do. What cannot be carried over, such as native settings, an image or a Hetzner type that does not exist, is listed under **Not carried over**. An account that has no write access or whose login fails is reported in the dialog before anything is made. Environments written from the cloud copy the resources OmniKrux can describe neutrally; the rest is listed.

When a scan finds that resources of an environment no longer exist, the environment says so and offers **Rebuild**, which plans to create what is gone, or, when everything is gone, **Remove the state**, which forgets the environment. When everything is gone, Rebuild can also build it in another region or account. If part of it still runs, use Copy to build it somewhere else. A region the last scan could not read counts as unknown, not gone, so Rebuild elsewhere stays blocked and names the regions that were not read. Copying an environment that spans several clouds leaves the parts on other clouds behind and lists them.

### Templates and starters

**Save as template** (next to Copy) keeps the design of an environment so you can build it again. You tick the values that become parameters, such as sizes and counts, name the template and add a description. Secrets, resource ids and settings read from the original are not kept; the dialog lists what was left out. **Templates** (next to New environment) lists what you saved and four starters for each of AWS, Azure, Google Cloud and Oracle Cloud: a web service, a static site, Postgres with backups (MySQL on Oracle) and a Kubernetes cluster. **Use template** asks for a service, a name, an account and a region, shows the parameters (a value a cloud needs and the design cannot know, such as an image or a Key Vault id, must be filled in first), and ends in a plan of creates for you to review. A template from one cloud can be used on another; sizes are matched and what cannot travel is listed. The monthly estimate shows when prices are known, and is left out when they are not. Saving, using and deleting a template are in the audit log. Deleting asks you to confirm.

### Drift

When a managed resource is changed outside OmniKrux, the **Drift** page asks for a decision on each changed field. The menu shows how many are waiting, and you can filter by environment. Each card shows the value in your code and the value in the cloud, and who changed it and how, read from the provider's activity log. If no event explains the change, or the log cannot be read, the card says so. Sensitive values stay hidden.

- **Accept into code** updates the code to match the cloud. When a resource has more than one change, it takes them all together, after listing them for you to confirm.
- **Put it back** makes a plan that restores the written value. Nothing changes until you apply that plan in Build. A resource that is gone from the cloud can only be put back.
- **Always expect this kind of change** hides this and later changes of the same field on the same type of resource. The page still counts them and shows them on request, and **Settings**, **Cloud** lists the rules, including the built-in ones. **Remove** there, or **Stop hiding** next to a hidden change, brings the changes back, with **Undo**; **Restore built-in rules** puts the built-in ones back.

In code written from your cloud, **Accept** is not offered for every change; edit the code yourself, or write it again to take the cloud's values.

OmniKrux also checks by itself. Every environment you have written or applied is planned against the cloud on a schedule, read only: the check never applies anything, and it waits while a plan or apply of that environment runs. Set how often in **Settings**, **Cloud**: off, every hour, 6 hours (the default), 12 hours or 24 hours. The tab shows the last and the next check, and **Check now** starts one at once.

Between those checks, **Watch the activity log for changes** (on by default) reads the changes made in AWS CloudTrail, the Azure Activity Log, Google Cloud Admin Activity audit logs and Oracle Cloud Audit every 5 minutes, in the regions, subscriptions, projects and compartments the account scans, and checks only the environments that hold a changed resource, usually within one interval. Changes made by OmniKrux's own apply are not drift. The tab shows when the logs were last read; when a log cannot be read, it names the account and the permission to grant (`cloudtrail:LookupEvents` on AWS, Reader on Azure, Logs Viewer on Google Cloud, `read audit-events` on Oracle Cloud) instead of saying nothing changed.

- When the cloud no longer matches the code, the environment says **Drifted**, when it was found and how many resources would be added, changed or removed. **Open the check** shows the plan the check made. The bell tells you once per drift; it clears when the environment is back in sync, for example after you apply or a plan of the same code finds nothing to change.
- When the cloud cannot be read, that is not drift: the environment says **Could not check**, with the reason and the time. The bell tells you only after three failed checks in a row.

### Where code and state live

The **Where it lives** button on an environment shows where its code and its state are kept. By default both stay inside OmniKrux. The state in a bucket is encrypted with a key that stays in OmniKrux.

**Logins.** **Settings**, **Cloud**, under **Logins and code**, says which login scans and changes use: today both use the account's own login, so it needs write access to what you build.

**Code in Git.** In the same place, connect one repository per account with its https address, a branch, an optional folder and an access token. The token is stored encrypted and never shown again, and a new address needs it again. OmniKrux commits the applied code of each environment to its own folder, `<folder>/<service>/<name>/`, straight to the branch, after each apply, accepted drift decision or written state. A commit that would hold a secret value is refused. A commit that fails is tried again after an hour. OmniKrux tries the repository when you connect it and says if it cannot use it.

When someone pushes a change to that folder, OmniKrux finds it within about 5 minutes and shows **Pushed change, waiting for apply** on the environment. It never applies it on its own. Review the plan and apply it like any other. Until it is applied or a newer push arrives, OmniKrux leaves that folder as you pushed it. If its plan failed, the wait also ends once you change the code in OmniKrux and apply that: OmniKrux then writes the new code to the folder. A push is not planned by itself when it could run programs or read files on the OmniKrux server (modules, provisioners, functions or arguments that read or upload files, other providers), or when the environment was built on the diagram: the change then says why. A plan, pushed or edited, installs only these providers: AWS, Azure, Cloudflare, DigitalOcean, Google Cloud, Hetzner, Oracle Cloud, Proxmox, vSphere, and the helpers `random`, `tls` and `time`. Code that needs any other provider fails the plan, however it is written. Where the system supports Landlock (Linux), each OpenTofu run can open only its own folder; without it Cloud logs one warning when it starts and only the checks on the code protect the server's files.

**State in your own bucket.** An AWS environment can keep its state in an S3 bucket, an Azure one in a storage container, a Google Cloud one in a Cloud Storage bucket. An Oracle Cloud one can use an Oracle bucket once its account has a Customer Secret Key in Settings: OpenTofu reaches the bucket through Oracle's S3-compatible endpoint with that key, given to each run and never written to a file. An environment that uses both AWS and Oracle Cloud keeps its state in OmniKrux or an AWS bucket. Plan the move, check that the old place can be read and the new one written, then move. The old copy is removed only after the new one is read back, and plans waiting for apply are cancelled. You can move back into OmniKrux the same way. While the state is in a bucket, code cannot be written from the cloud again and the answers of a written resource cannot be changed.

OmniKrux never creates a bucket on its own. **Create a bucket for state** makes a plan that you review and apply, and your cloud provider may bill you for the bucket.

**Download.** **Download the code** gives one environment's code as a zip, and **Download all code** in Settings gives a whole account's. Secrets are variables, so they are not in it. Only applied code is included.

### History

Each environment page lists its plans, applies, automatic checks and state moves under **History**, newest first: what ran, what it found or did, who started it (you, Automatic, or a token with "through the API") and when. Open a line to see when it started and ended, the changes, and the full output, with secrets hidden. The last 100 are kept. Removing an environment removes its history too.

### Scripts and the API

Scripts, CI and tools such as Terraform providers use the versioned API at `/api/infra/v1`, with a [service token](https://omnikrux.com/docs/user/sign-in#service-tokens) or a signed-in browser. It does what Build does, with the same rules: every change is a plan and then an apply, deletes and replacements wait 10 minutes, a protected environment needs its name typed (`confirm_name`) to apply a destructive plan, to remove it or to turn its protection off, and every change goes to the audit log as `token <name>`.

| Route | Does | Role |
| --- | --- | --- |
| `GET /accounts` | The cloud accounts and their regions | Viewer |
| `GET /environments`, `GET /environments/<id>` | Environments, with their definitions and status | Viewer |
| `POST /environments` | A new environment: `service`, `name`, `account_id`, `region` | Operator |
| `PUT /environments/<id>/definitions` | Replace its definitions | Operator |
| `PATCH /environments/<id>` | Turn `protected` on, or off with `confirm_name` | Operator |
| `DELETE /environments/<id>?confirm_name=<name>` | Remove it; nothing in the cloud is deleted | Operator |
| `POST /environments/<id>/plans`, `GET /plans/<id>` | Plan, then read the plan until it is `ready` | Operator, Viewer |
| `POST /plans/<id>/apply`, `POST /plans/<id>/cancel` | Apply (body `{"confirm_name": "<name>"}` when asked), or cancel | Operator |

```bash
curl https://omnikrux.example.com/api/infra/v1/environments -H "Authorization: Bearer $OMNIKRUX_TOKEN"
```

A token granted on one environment sees and changes only that environment; others answer `404`. Creating an environment, adopting resources into one, or pointing one at another cloud account, project or compartment, needs the role on the whole app. Without a token or session the answer is `401` (`signed_out`), and without the role `403` (`forbidden`). The full schema is at `/api/infra/v1/openapi.json`.

### The omnikrux provider

The `omnikrux/omnikrux` provider for Terraform and OpenTofu manages environments through the same API, so code and clicks agree. It is not published to a registry yet: build it from the `provider/` folder of the repository (see the [developer guide](https://omnikrux.com/docs/developer/cloud#the-omnikrux-provider)) and point your CLI at the binary with a `dev_overrides` block.

```hcl
terraform {
  required_providers {
    omnikrux = { source = "omnikrux/omnikrux" }
  }
}

provider "omnikrux" {} # endpoint and token come from OMNIKRUX_ENDPOINT and OMNIKRUX_TOKEN

data "omnikrux_account" "main" {
  name = "Main AWS"
}

resource "omnikrux_environment" "shop" {
  service    = "shop"
  name       = "prod"
  account_id = data.omnikrux_account.main.id
  region     = "eu-west-1"

  definition {
    key        = "data"
    type       = "disk"
    provider   = "aws"
    account_id = data.omnikrux_account.main.id
    region     = "eu-west-1"
    core       = jsonencode({ size_gb = 20, disk_type = "gp3" })
  }
}
```

The token is a [service token](https://omnikrux.com/docs/user/sign-in#service-tokens) with the Operator role on Cloud. Each `definition` block is one resource in OmniKrux's neutral form (`core` and `extras` are JSON; a nested `link` block has `to` and `kind`). An apply saves the definitions, asks OmniKrux for a plan and applies exactly that plan, then waits for it. If OmniKrux's plan would delete or replace anything that `terraform plan` did not show as removed, the apply stops with an error and changes nothing in the cloud; the new definitions stay saved as a draft. Use an `https` endpoint for an OmniKrux on another machine: over plain `http` the provider warns that the token is sent without encryption. Deleting resources waits the usual 10 minutes. `terraform destroy` empties the environment and removes it, passing the environment's name as the confirmation when it is protected. The `omnikrux_account` and `omnikrux_environment` data sources read an account by name and an environment by service and name.

## Cost

Cloud estimates what your environments cost each month from each provider's free public price list. It never calls a paid pricing or billing service.

**Where the numbers show.** Every plan shows the monthly change of each resource and the total, with savings for what it destroys. Each managed environment shows "About $X/mo" on its page, on its card in the Build list and in its cell on the landing page.

**What is counted.** Running hours of virtual machines, database instances, managed Kubernetes control planes and load balancers, and the storage you provision for disks and databases. A month is 730 hours. Prices are on demand list prices in USD, before discounts, reservations and savings plans. Charges that depend on use (bucket storage and requests, traffic, DNS queries) are not guessed: the line says "plus usage" and shows the unit price where the price list has one. Node disks of a cluster, public IP addresses, zone fees and Windows machines are not priced.

**When there is no price.** The line says "No price" and why, and a total says how many resources it left out. A price never blocks a plan or an apply. A total that misses resources reads "Price not known for 3 of 4 resources".

**What the price lists need.**

- AWS: the login needs the `pricing:GetProducts` permission.
- Google Cloud: the Cloud Billing API must be enabled in the project. The line links to the page that turns it on.
- Azure and Oracle Cloud: nothing, their price lists are public.

Prices are kept for a day, so every total says the date of the list it used. Code written from the cloud is priced for what runs now and for what a plan destroys; a plan that creates or changes written code is not priced yet, and neither are Oracle Cloud PostgreSQL and the Oracle Cloud database shapes with `VM.Standard` in their name.

## Spend

**Spend**, at the top of Cloud, shows what your accounts really cost: the last 30 days and the month so far, per account, per service and per environment, grouped by the same tags the landing page uses (`service` and `environment`, anything untagged is listed as Untagged). Each account says when it was last read. It is read once a day and with **Refresh**, and kept in the Cloud database. Money is never added across currencies, so each currency has its own total.

**Where the numbers come from.** Only free, read-only sources:

- Azure: the Cost Management query of each enabled subscription. The login needs the Cost Management Reader role.
- Oracle Cloud: the Usage API of the tenancy.
- AWS: a cost export (CSV, gzip) that you create in your own S3 bucket. OmniKrux never creates it. In the account's row enter the bucket, the folder and the region; the page shows how to create the export. The export and reading it may add small S3 charges to your AWS bill. OmniKrux never calls AWS Cost Explorer, which charges per request. **Remove export** makes OmniKrux forget the bucket and the spend it read from it; nothing in AWS changes.
- Google Cloud: not read. It needs a BigQuery export, which may cost money, so the page only says so.
- Hetzner and DigitalOcean: spend comes later.

An account with spend can have a **monthly limit**, set in the account's row in its own currency (if the cloud changes the bill's currency, the limit stops and asks to be set again). The row shows how much of it this month used, in words and as a bar. OmniKrux tells you once at 80% and once at 100% each month, with a notice that holds no account name and no amount. It never turns anything off, and clouds report spend up to a day late. If the spend cannot be read, the row says the limit cannot be checked.

**What changed** sits under the totals and shows what moved the bill: the last 7 days against the 7 before, or the month so far against the same days of last month, per service and per environment, with the ten biggest moves. A service that was not there before shows **New**, one that has no spend now shows **Stopped**, never a percent of zero. The newest full day the cloud has reported ends the period, and the page names it, so a bill that is a day or two late is not read as a drop. An account whose billing stopped long ago ends the period at most 4 days back, and its services then show Stopped. OmniKrux keeps up to 400 days of daily spend, so a comparison only uses the days it holds and says from which day it has data. Each currency is compared on its own. Changes you applied through OmniKrux in the same days are listed as **In the same days**; they are not given as the reason. No extra cloud call is made.

**When a source fails.** The account shows the error and how to fix it, and no numbers: an old answer is never shown as current.
