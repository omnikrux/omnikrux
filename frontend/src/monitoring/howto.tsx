import type { HowStep } from "../features/settings/page/HowToGet";

export const GUIDE = "https://omnikrux.com/docs/user/monitoring/";

/** Steps for adding a source by hand. The check lines work from any computer that reaches the address. */
export const SOURCE: Record<string, HowStep[]> = {
  prometheus: [
    { text: "Use the address where Prometheus answers its API, such as http://prometheus.example.com:9090. Open it in a browser first: you should see the Prometheus page.", link: ["Prometheus: querying API", "https://prometheus.io/docs/prometheus/latest/querying/api/"] },
    { text: "To check it from a terminal, this answers with the version.", command: "curl http://prometheus.example.com:9090/api/v1/status/buildinfo" },
    { text: "If a proxy asks for a sign-in in front of it, choose the sign-in below and type that user or header." },
  ],
  loki: [
    { text: "Use the address where Loki answers, such as http://loki.example.com:3100.", link: ["Grafana Loki: HTTP API", "https://grafana.com/docs/loki/latest/reference/loki-http-api/"] },
    { text: "To check it, this answers ready when Loki is up.", command: "curl http://loki.example.com:3100/ready" },
    { text: "A Loki that keeps logs per tenant needs the tenant sent as the header X-Scope-OrgID. Add it under the headers below." },
  ],
  alertmanager: [
    { text: "Use the address where Alertmanager answers, such as http://alertmanager.example.com:9093.", link: ["Prometheus: Alertmanager", "https://prometheus.io/docs/alerting/latest/alertmanager/"] },
    { text: "To check it, this answers when it is up.", command: "curl http://alertmanager.example.com:9093/-/ready" },
  ],
};

export const GRAFANA: HowStep[] = [
  { text: "Use the address you open Grafana at, such as https://grafana.example.com." },
  { text: "Make a service account with the Viewer role and add a token to it. Copy the token when Grafana shows it: it is shown once.", link: ["Grafana: service accounts", "https://grafana.com/docs/grafana/latest/administration/service-accounts/"] },
  { text: "OmniKrux reads your dashboards through that token. It never changes them in Grafana." },
];

export const CONTACT: Record<string, HowStep[]> = {
  slack: [
    { text: "In Slack make an app, turn on Incoming Webhooks and add one to the channel that should get alerts.", link: ["Slack: incoming webhooks", "https://api.slack.com/messaging/webhooks"] },
    { text: "Copy the webhook address Slack shows into the form. Anyone who has it can post in that channel." },
  ],
  teams: [
    { text: "In Teams a channel's webhook is made with Workflows. Microsoft changes those screens often, so follow its page.", link: ["Microsoft: webhooks with Workflows", "https://support.microsoft.com/en-us/office/create-incoming-webhooks-with-workflows-for-microsoft-teams-8ae491c7-0394-4861-ba59-055e33f75498"] },
    { text: "Copy the address the workflow gives you into the form." },
  ],
  pagerduty: [
    { text: "In PagerDuty open the service that should be paged, then Integrations, and add an Events API v2 integration.", link: ["PagerDuty: Events API v2", "https://developer.pagerduty.com/docs/events-api-v2-overview"] },
    { text: "Copy its Integration Key. It goes in the form as the routing key." },
  ],
  email: [
    { text: "Ask your mail provider for its SMTP server, its port and which security it uses (STARTTLS on port 587 is the usual one)." },
    { text: "Use an account or app password made for alerts, not your own login." },
  ],
  webhook: [
    { text: "Use the address of a service of yours that accepts a POST with JSON. If it wants a bearer token, add it below." },
  ],
};
