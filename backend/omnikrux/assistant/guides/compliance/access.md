---
title: "Who reaches what"
---
# Who reaches what

The Access area of the Compliance app lists each person with everything they can reach: their OmniKrux grants, the RoleBindings and ClusterRoleBindings in each cluster, and the IAM principals in each Cloud account. It is under **Compliance**, then **Access**, in three pages: **People and grants**, **Access reviews** and **Leavers**. It helps you meet ISO 27001 A.5.15, A.5.18 and A.8.2 and SOC 2 CC6.1 to CC6.3.

The Compliance app only reads for this. It never changes a cluster's RBAC, a cloud account's IAM or your identity provider. When a grant has to go, each one says where it is removed (see [Remove a grant](#remove-a-grant)).

## What is read

Each compliance scan reads, through the hub, from the apps that hold the credentials:

- **OmniKrux**: every person who has signed in, their grants, the grants of their provider groups, and service tokens (their names and grants, never the token itself).
- **The sign-in directory**, when its read is set up (see [Sign-in and access](https://omnikrux.com/docs/user/sign-in)): who is in it, who is disabled, and which groups they are in.
- **Each cluster**: every RoleBinding and ClusterRoleBinding with its subjects, read by the Kubernetes app with the cluster connection's credentials. Each role gets flags for what is risky in it: cluster admin, reads Secrets, exec into pods. The cluster's own `system:` users and groups and the built-in bindings are left out.
- **Each Cloud account**: the IAM principals in the Cloud app's inventory. AWS, Google Cloud, Azure and Oracle Cloud are read; for other providers the page says IAM is not read yet. An inventory older than two days counts as not read, and so does one that could not read IAM in full (see [What is read from Azure and Oracle Cloud](#what-is-read-from-azure-and-oracle-cloud)).

A long list is read in pages up to a limit. A part that was cut short, did not answer, or is older than two days says so on the page and never makes a check pass.

The scan keeps a dated summary as evidence: the counts, each row's ids and how it was matched.

## What is read from Azure and Oracle Cloud

Both are read only and cost nothing. The first inventory after you upgrade reads them; until then the page says IAM has not been read yet.

**Azure** lists every user, group, service principal and managed identity that holds a role in, above or inside a subscription, with its roles. The Reader role on the subscription is enough. When your sign-in directory is Entra ID, users and groups take their names from it and a user is matched to the person with the same id. Otherwise, and for service principals, they show by their Microsoft Entra object id. Managed identities show the name of the resource they belong to. A group that holds a role is listed as a service identity and needs an owner; its members are not expanded.

**Oracle Cloud** lists users, groups and dynamic groups, with the policy statements that grant each group something. A user is matched by email only when Oracle has verified the address, or when the user name is an email address. Groups and dynamic groups need an owner. Every identity domain of the tenancy is read, with the same `read all-resources` in the tenancy. A domain that cannot be read is named, and the tenancy is shown as not read in full.

## How people are matched

A subject is matched to a person by the directory id or the email address, never by a guess on a name.

- An OmniKrux grant belongs to the person who signed in.
- A cluster `User` is matched by email. If your cluster's sign-in adds a prefix to user names (for example `oidc:`), an Admin sets that prefix for the cluster on the People and grants page. Setting it also updates the open reviews of that cluster. While a review of the cluster is open, saving it needs a whole, current read, so run the scan first if one part did not answer. Only that prefix is stripped; without it, names are matched as they are. A new prefix never counts as a removal in a running review: a grant counts as removed only once the access itself is gone.
- A cluster `Group` is matched to the directory group of the same name, and each member gets the binding.
- A cloud IAM user is matched by its email.

What cannot be matched is listed under **Not matched**. A Compliance Admin links it to a person, or marks it a service identity with its owner. Both need a reason and are recorded in the audit log. Every service identity (service accounts, roles, tokens) needs an owner. **Undo link**, next to a linked grant, takes the link or the mark away again; that is in the audit log too.

## Access reviews

Once a quarter, someone confirms each grant is still needed:

1. An Operator on Compliance opens **Access reviews**, picks an area (OmniKrux, one cluster or one Cloud account) and names the reviewer by the email they sign in with. Only an Auditor or Admin can name themself. An area can be reviewed only when its last read was whole and current.
2. The reviewer sees each grant of that area in **My tasks**, also with only the Member role. They keep it, or remove it with a reason. The local administrator account can only be kept.
3. A removal counts once a later scan shows the grant gone. If it comes back, it counts as not gone again. The review is finished when every grant is kept or seen gone.

Nobody decides their own access. A grant held by the reviewer, a group grant they hold through a group, or a cluster binding matched to them goes to the person who started the review instead, in their **My tasks**. When the starter is the reviewer, or is concerned by that grant too, any Admin on Compliance who is not concerned decides it. The reviewer sees who decides each of these, and the review is not finished until they are decided. If every Admin on Compliance is concerned by such a grant, the review does not start and says why: give Admin on Compliance to someone it is not about first.

A cluster binding or cloud principal matched to nobody stays with the reviewer and shows **Not matched to a person**. An Admin can link it to a person from the review, or under **Not matched**, even while the review is open. If the link shows it is the reviewer's own access, it goes to an Admin it is not about, and a decision the reviewer already made on it is cleared. Undoing the link brings it back to the reviewer.

If the starter leaves (gone or disabled in the directory, or no longer Operator or Admin on Compliance), the next scan that reads every person hands their items to any Admin on Compliance who is not concerned. The scan's audit record lists the items it moved.

A review that can't finish, for example because the reviewer left, can be cancelled by an Operator with a reason. A cancelled review never counts.

The check **A2** passes for an area when it had a finished review in the last 92 days (a warning). Each start, decision and cancel is in the audit log, and the finished review is the evidence. A1 and A2 can't be marked done by hand: only a scan that finds them true passes them.

## Leavers

A person who is disabled in the directory, or no longer in it, and still holds a grant is a leaver. The check **A1** is a blocker while any leaver remains. When the directory read is not set up, stale or incomplete, A1 is not checked and counts as open.

A Compliance Admin can mark a person as kept on purpose, with a reason, for example a guest your directory read leaves out.

## Remove a grant

The Compliance app does not remove access in clusters, clouds or your identity provider. Each grant says where it goes:

| Grant | Where it is removed |
|---|---|
| OmniKrux grant | On the page, after a confirmation, through OmniKrux's own grant removal (needs Admin on OmniKrux) |
| Service token | Settings, Service tokens |
| Cluster binding | The Kubernetes app: the link opens that one RoleBinding or ClusterRoleBinding |
| Cloud IAM principal | Its resource page in the Cloud app |
| Membership of a provider group | Your identity provider's admin takes the person out of the group |

## Who can see it

| Page | Who |
|---|---|
| People and grants, Leavers | Auditor or Admin on Compliance |
| Access reviews | Operator, Auditor or Admin on Compliance; Operator starts and cancels reviews; Auditor or Admin opens a review's grants |
| Links, service identities, sign-in prefixes | Admin on Compliance |
| A review's grants to decide | The named reviewer, in My tasks; their own access goes to the starter or an Admin |
