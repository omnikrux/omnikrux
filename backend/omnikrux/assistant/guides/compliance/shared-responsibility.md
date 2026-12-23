---
title: "Shared responsibility"
---
# Shared responsibility

OmniKrux is software you run yourself. It helps you meet ISO 27001 and SOC 2 expectations for a management console, but a certificate is given to a company by an independent auditor, never to a piece of software. Running OmniKrux does not make you compliant: your people, policies, identity provider and hosts stay yours.

These pages are what an auditor asks about the software. The other pages are [Data and subprocessors](subprocessors.md), [Hardening](hardening.md), [Audit log reference](audit-log.md), [Roles and permissions](roles.md) and [Security for developers](../../developer/security.md). [Compliance mode](../sign-in.md#compliance-mode) applies stricter settings.

## Who does what

| Area | OmniKrux (the software) | You (the company running it) | Your providers and host |
| --- | --- | --- | --- |
| Sign-in and MFA | Single sign-on, a local administrator with password and authenticator code, sessions that time out | Turn on single sign-on, grant access, review grants, remove leavers | Your identity provider enforces MFA and disables accounts |
| Permissions | Roles per app, checked on the server | Give the least role that works, narrow it by cluster, namespace or environment | Cluster RBAC and cloud IAM limit what the stored credentials can do |
| Audit trail | Records most changes and sensitive reads in a hash chain ([exceptions](audit-log.md#what-gets-a-record)), exports them | Set retention, export on a schedule, keep copies outside OmniKrux, review | Cluster and cloud audit logs see OmniKrux's credential, not the person |
| Encryption | Encrypts stored credentials; marks the session cookie Secure behind HTTPS | Put HTTPS in front, keep the secret key safe | The host encrypts disks and volumes |
| Availability and backup | Keeps data in volumes; gives backup, restore and restore test commands | Schedule [backups](backup-and-restore.md), store them elsewhere and run the restore test | Storage for the volumes and the backups |
| Time | Stamps records in UTC from the host clock | Check the clock is right | The host syncs time (NTP) |
| Updates | Ships source; builds pin their dependencies | Pull changes, rebuild images, redeploy | The registry and runtime that hold and run your images |
| Third parties | Runs no service and receives no data of yours | Decide which systems to connect and assess them | Each connected system handles the data you send it |
| Network | Publishes on the local address by default; the Helm chart adds NetworkPolicies | Restrict who reaches the hub, control outgoing traffic | The cluster network enforces the NetworkPolicies |

## What OmniKrux does not do yet

Plan around these.

- No scheduled or encrypted backups. You run [backup](backup-and-restore.md) from your own scheduler.
- No way to block or erase one person. Remove their grants and disable them at your identity provider.
- No second approver unless [compliance mode](../sign-in.md#compliance-mode) is on, and then only for some changes, such as a change to a production cluster or an apply on a protected Cloud environment.
- No outside copy or signature for the audit chain. See [the limits of the chain](audit-log.md#what-the-chain-does-not-protect-against).
- No TLS of its own. You put it behind your proxy.
- No key rotation.
