---
title: "Data and subprocessors"
---
# Data and subprocessors

The OmniKrux project runs no hosted service. It receives none of your data, and so it has no subprocessors. An install sends no usage reports and does not call home.

Data leaves your install only toward systems you connect or features you use. Those systems are your providers, under your agreements with them.

## What an install connects to

| App | Connects to | When | What goes there |
| --- | --- | --- | --- |
| All | Your identity provider | Single sign-on is set up | Sign-in requests; it returns names, emails and groups |
| All | Slack, Microsoft Teams, ntfy, a webhook address, or a mail account | You add a notification channel | The notification text. The ntfy channel uses `ntfy.sh` unless you name your own server |
| Kubernetes | Your clusters' API servers | A cluster is added | Reads and the changes you make |
| Kubernetes | The registry your cluster pulls from | You open a debug container or a node shell | Your cluster pulls the debug image (`busybox:1.36.1`, pinned by its digest, unless you set `OMNIKRUX_DEBUG_IMAGE`) |
| Monitoring | Your Prometheus, Loki, Grafana and alerting tools | You add them | Queries, and the dashboards, rules and silences you write |
| Monitoring | Slack, Microsoft Teams, PagerDuty, email or a webhook | You add a contact point | Alert text and labels |
| Email | Gmail, Microsoft 365, or your IMAP and SMTP servers | You add a mail account | Your mail |
| Calendar | Google, Microsoft 365, or a CalDAV or Nextcloud server | You add a calendar account | Your events |
| Cloud accounts | AWS, Azure, Google Cloud, Oracle Cloud, DigitalOcean, Hetzner, Cloudflare, Proxmox | You connect an account | Requests to read what runs there, and changes you apply |
| Cloud | The OpenTofu provider registry | A plan needs a provider not yet downloaded | The provider names and versions |
| Cloud | Public price lists | You ask for cost figures | Product and region names |
| Cloud | Your git repository and state storage | You configure them | Generated code to the repository, OpenTofu state to the storage |
| Assistant | The AI provider you set: Anthropic, OpenAI or a compatible server, Ollama, LM Studio or llama.cpp | You add a provider and ask a question | Your questions and the conversation, attached files, and what the assistant reads to answer. Mail and calendar data only as allowed for that provider |
| Assistant | OpenAI (`auth.openai.com` and `api.openai.com`) | You sign in with ChatGPT | The sign-in, then the same as for any provider |
| Security | GitHub, GitLab or Azure DevOps | You add a connection | Requests to read repositories, settings and history, and the fix pull requests you open |
| Security | Your container registries | You add a registry and it is scanned | Sign-in with your token; requests for image lists, images and signatures |
| Security | Sigstore's public services | A scan checks an image signature | What `cosign` sends to verify the signature |
| Security | `www.cisa.gov` and `epss.empiricalsecurity.com` | A scan runs and the lists are over a day old | Download requests only |
| Security | Trivy's database download locations | A scan needs a newer database | Download requests only |
| Security | Your SIEM: Wazuh, Splunk, Elastic, Microsoft Sentinel (with `login.microsoftonline.com`) or a syslog server | You add a destination | Finding changes and audit records |
| Security | The registries your cluster pulls from, and `falcosecurity.github.io` | You install Falco or Wazuh | Your cluster pulls the images and Falco's rules |
| Agent terminal | The internet, such as the program's maker, its AI provider and Alpine's package mirrors | You install or run a program or a package in the terminal | Whatever the program you run sends, including what you give it |

Adding an account or a custom mail domain also uses DNS lookups.

The web page in your browser loads its own scripts and fonts from your install. Pictures in a mail from outside are loaded only when you allow them.

Building the images downloads base images and dependencies from public registries, and installing the Monitoring tools makes your cluster pull the chart images. Both happen with your tooling.
