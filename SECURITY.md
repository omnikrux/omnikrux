# Security

## Reporting a problem

Please report security problems privately: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for them.

Say what you found, how to reproduce it, and which version or commit you used. You will get an answer as soon as possible, and a fix or a plan before anything is made public.

## Supported versions

OmniKrux is in early alpha. Fixes go into `main` and the next release of each app; older alpha tags are not patched.

## What protects an install today

- **Sign-in.** Every page and API needs a session or a service token, except the health check, sign-in and first setup. People sign in with single sign-on (OpenID Connect with PKCE) or with the one break-glass administrator (password and authenticator code). Wrong tries are limited, and each lockout leaves an audit record and a warning notice.
- **Roles.** Each app checks the caller's role (Viewer, Operator, Admin, Auditor) for every read and change, scoped to a cluster, namespace or Cloud environment where the grant says so. A service token never holds more than the person who made it.
- **Sessions.** HttpOnly, SameSite=Lax cookies, Secure over HTTPS, with idle and absolute timeouts. An admin can end a person's sessions everywhere, which also stops the service tokens they made.
- **Proxies.** `X-Forwarded-Proto` and `X-Forwarded-For` count only from the addresses in `OMNIKRUX_TRUSTED_PROXIES`.
- **Web.** The `Host` header is checked, changes from other web origins are refused, and a Content Security Policy blocks framing.
- **Apps.** Apps accept only the hub, which proves itself with each app's own join key.
- **Secrets.** Kubeconfigs, cloud keys, mail passwords, tokens and authenticator keys are encrypted at rest. Session and token secrets are kept only as hashes, the break-glass password with scrypt.
- **Audit.** Every change and sign-in is recorded in a hash chain that can be checked for gaps or edits. Records are kept at least 90 days (or for ever), whether set in Settings or in `OMNIKRUX_AUDIT_KEEP_DAYS`.
- **Containers.** The images run as a non-root user with a read-only root filesystem and no Linux capabilities, in Docker Compose and in Helm alike.

These help you meet common security controls; they do not make an install certified on their own. The full picture is on [omnikrux.com/docs/developer/security](https://omnikrux.com/docs/developer/security).

## Scanning

`bash scripts/scan.sh` audits the backend and frontend dependencies, scans the built images and writes an SBOM for each. It is run by hand, also before a release.

## Known limits

- Importing a kubeconfig runs its `exec` credential command on every connection. Import only kubeconfigs you trust.
- A node shell starts a privileged pod on the node you choose. Shells, node shells and debug containers are not reviewed before they start.
- Traffic between the hub and the apps is plain HTTP on the private container or cluster network. Put HTTPS in front of the hub for any address other than localhost.
- There is one maintainer, so changes are not approved by a second person, and no external penetration test has been done.

Reports are welcome whenever you find a way around any of the protections above.
