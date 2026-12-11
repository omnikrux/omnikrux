# Security

## Reporting a problem

Please report security problems privately: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for them.

Say what you found, how to reproduce it, and which version or commit you used. You will get an answer as soon as possible, and a fix or a plan before anything is made public.

## Supported versions

OmniKrux is in early alpha. Fixes go into `main` and the next release of each app; older alpha tags are not patched.

## Known limits (by design, for now)

- Sign-in guards the hub, but roles inside each app are not checked yet: anyone with any grant on an app (even Viewer) can change things in it. Give app access only to people you trust with changes, and use HTTPS for any address other than localhost.
- Importing a kubeconfig runs its `exec` credential command on every connection. Import only kubeconfigs you trust.
- A node shell starts a privileged pod on the node you choose.

Reports about these limits are still welcome when you find a way around the protections that are in place: the `127.0.0.1` binding and the host check, the refusal of changes from other web origins, the review before every change, secret masking, and the audit log.
