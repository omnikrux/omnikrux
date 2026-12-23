import type { HowStep } from "../features/settings/page/HowToGet";

export const GUIDE = "https://omnikrux.com/docs/user/security";

/** Steps for connecting a code platform (to read code and open fix pull requests). */
export const PLATFORM: Record<string, HowStep[]> = {
  github: [
    { text: "In GitHub make a fine-grained personal access token that can read the contents of the repositories to scan. To let OmniKrux open fix pull requests, also allow write on Contents and Pull requests.", link: ["Make a token", "https://github.com/settings/personal-access-tokens/new"] },
    { text: "Copy the token when GitHub shows it, and keep it safe." },
  ],
  gitlab: [
    { text: "In GitLab make a personal access token with the read_repository scope. Add api to let OmniKrux open fix merge requests.", link: ["GitLab: personal access tokens", "https://docs.gitlab.com/user/profile/personal_access_tokens/"] },
    { text: "For a server of your own, type its address in the form." },
  ],
  azure: [
    { text: "In Azure DevOps open User settings, then Personal access tokens, then New token. Choose your one organization and the Code scopes: read, and write to open fix pull requests.", link: ["Microsoft: personal access tokens", "https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/use-personal-access-tokens-to-authenticate"] },
    { text: "The organization address looks like https://dev.azure.com/your-organization." },
  ],
};

export const REGISTRY: Record<string, HowStep[]> = {
  ghcr: [
    { text: "GitHub's container registry takes a personal access token (classic) with the read:packages scope.", link: ["GitHub: container registry", "https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry"] },
  ],
  dockerhub: [
    { text: "In Docker Hub open Account settings, then Personal access tokens, then Generate new token, and give it the lowest repository permission that still lets it pull your images. Type your Docker Hub user name and that token.", link: ["Docker: access tokens", "https://docs.docker.com/security/access-tokens/personal-access-tokens/"] },
  ],
  harbor: [
    { text: "In Harbor open the project, then Robot Accounts, and make one that may pull. Type its name as the user name and its secret as the token.", link: ["Harbor: robot accounts", "https://goharbor.io/docs/main/working-with-projects/project-configuration/create-robot-accounts/"] },
    { text: "The registry address is the one you use in docker pull, with https." },
  ],
  acr: [
    { text: "Make a repository token whose scope map allows content/read, and generate its password. The token's name is the user name; type it and the password.", link: ["Microsoft: repository-scoped tokens", "https://learn.microsoft.com/en-us/azure/container-registry/container-registry-token-based-repository-permissions"] },
    { text: "The address looks like https://yourregistry.azurecr.io." },
  ],
};

/** Wazuh typed by hand: for one that runs outside a cluster OmniKrux can read, or under other names. */
export const WAZUH_BY_HAND: HowStep[] = [
  { text: "A Wazuh in one of your clusters is found by itself: use Link it at the top of the page instead." },
  { text: "The server API answers on port 55000 and the indexer on port 9200. Use the https addresses your computers reach them at.", link: ["Wazuh: server API", "https://documentation.wazuh.com/current/user-manual/api/getting-started.html"] },
  { text: "Make an API user that may only read, for the API, and use the indexer user your Wazuh gives for reading alerts. OmniKrux stores both passwords encrypted." },
];

export const DESTINATION: Record<string, HowStep[]> = {
  splunk: [
    { text: "In Splunk open Settings, Data inputs, HTTP Event Collector, make sure it is enabled, and add a token. The address is your HEC address; Splunk's page names its port.", link: ["Splunk: set up HTTP Event Collector", "https://help.splunk.com/en/splunk-enterprise/get-data-in/collect-http-event-data/set-up-and-use-http-event-collector-in-splunk-web"] },
  ],
  elastic: [
    { text: "In Kibana open API keys (from the navigation menu or the search box) and make a key that may write to the data stream you name here.", link: ["Elastic: API keys", "https://www.elastic.co/docs/deploy-manage/api-keys/elasticsearch-api-keys"] },
  ],
  sentinel: [
    { text: "Sentinel takes events through the Logs Ingestion API. Microsoft's page says which identity to use and which role it needs on the data collection rule; follow it for your setup.", link: ["Microsoft: Logs Ingestion API", "https://learn.microsoft.com/en-us/azure/azure-monitor/logs/logs-ingestion-api-overview"] },
  ],
  syslog: [
    { text: "Type the host and port of your syslog collector. For TLS paste the certificate authority that signed its certificate, and a client certificate and key if it asks for one." },
  ],
};
