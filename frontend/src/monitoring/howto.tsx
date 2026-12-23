import type { HowStep } from "../features/settings/page/HowToGet";

export const GUIDE = "https://omnikrux.com/docs/user/monitoring/";

/** Steps for adding a source by hand. The check lines work from any computer that reaches the address. */
export const SOURCE: Record<string, HowStep[]> = {
  prometheus: [
    { text: "Use the address where Prometheus answers its API, such as http://prometheus.example.com:9090. Open it in a browser first: you should see a Prometheus page.", link: ["Prometheus: getting started", "https://prometheus.io/docs/prometheus/latest/getting_started/"] },
    { text: "To check it from a terminal, this answers with the version.", command: "curl http://prometheus.example.com:9090/api/v1/status/buildinfo", link: ["Prometheus: HTTP API", "https://prometheus.io/docs/prometheus/latest/querying/api/"] },
    { text: "If a proxy asks for a sign-in in front of it, choose the sign-in below and type that user or header." },
  ],
  loki: [
    { text: "Use the address where Loki answers, such as http://loki.example.com:3100.", link: ["Grafana Loki: HTTP API", "https://grafana.com/docs/loki/latest/reference/loki-http-api/"] },
    { text: "To check it, a 200 answer means Loki is ready.", command: "curl http://loki.example.com:3100/ready" },
    { text: "A Loki that keeps logs per tenant needs the tenant sent as the header X-Scope-OrgID. Add it under the headers below." },
  ],
  alertmanager: [
    { text: "Use the address where Alertmanager answers, such as http://alertmanager.example.com:9093.", link: ["Prometheus: Alertmanager", "https://prometheus.io/docs/alerting/latest/alertmanager/"] },
    { text: "To check it, this answers when it is up.", command: "curl http://alertmanager.example.com:9093/-/ready" },
  ],
};

export const GRAFANA: HowStep[] = [
  { text: "Use the address you open Grafana at, such as https://grafana.example.com." },
  { text: "Make a service account with the Viewer role and add a token to it. Copy the token when Grafana shows it, and keep it safe.", link: ["Grafana: service accounts", "https://grafana.com/docs/grafana/latest/administration/service-accounts/"] },
  { text: "OmniKrux reads your dashboards through that token. It never changes them in Grafana." },
];

export const CONTACT: Record<string, HowStep[]> = {
  slack: [
    { text: "In Slack make an app, turn on Incoming Webhooks and add one to the channel that should get alerts.", link: ["Slack: incoming webhooks", "https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/"] },
    { text: "Copy the webhook address Slack shows into the form. Treat it as a secret." },
  ],
  teams: [
    { text: "In Teams a channel's webhook is made with Workflows. Microsoft changes those screens often, so follow its page.", link: ["Microsoft: webhooks with Workflows", "https://support.microsoft.com/en-us/workflows/send-messages-in-teams-using-incoming-webhooks"] },
    { text: "Copy the address the workflow gives you into the form." },
  ],
  pagerduty: [
    { text: "In PagerDuty open Services, then Service Directory, then the service that should be paged, then its Integrations tab, and add an Events API V2 integration.", link: ["PagerDuty: services and integrations", "https://docs.pagerduty.com/incident-management/services/services-and-integrations"] },
    { text: "Copy its Integration Key. It goes in the form as the routing key." },
  ],
  email: [
    { text: "Ask your mail provider for its SMTP server, its port and which security it uses. Port 587 is the standard one for sending mail.", link: ["RFC 6409: mail submission", "https://www.rfc-editor.org/info/rfc6409/"] },
    { text: "Use an account or app password made for alerts, not your own login." },
  ],
  webhook: [
    { text: "Use the address of a service of yours that accepts a POST with JSON. If it wants a bearer token, add it below." },
  ],
};
