import type { HowStep } from "./page/HowToGet";

/** The steps behind Settings' setup forms. Where a step cannot be confirmed for the current product, it links to the maker's own page instead of guessing. */
export const GUIDE = "https://omnikrux.com/docs/user/";

export const KUBECONFIG: HowStep[] = [
  { text: "On a computer that can reach the cluster, write its login into one file. This keeps only the cluster you are using now.", command: "kubectl config view --raw --flatten --minify > omnikrux-kubeconfig.yaml" },
  { text: "For a cloud cluster, make the file with the cloud's own command (it names your cluster, then you run the line above).", link: ["How kubeconfig files work", "https://kubernetes.io/docs/concepts/configuration/organize-cluster-access-kubeconfig/"] },
  { text: "Choose that file below, or paste what is inside it. Treat the file like a password: it holds the cluster's login." },
  { text: "A kubeconfig that starts the cloud's login tool needs more than this form.", link: ["Read this first", GUIDE + "cloud#kubeconfigs-that-use-cloud-login-plugins"] },
];

/** Steps for entering a cloud account's credentials by hand, one list per provider (the field names are the ones in the form). */
export const CLOUD_ACCOUNT: Record<string, HowStep[]> = {
  aws: [
    { text: "In AWS, open IAM, Users, and make a user just for OmniKrux with read-only access, for example the AWS managed policy ReadOnlyAccess. If something is missing, the account's error names it.", link: ["Open IAM users", "https://console.aws.amazon.com/iam/home#/users"] },
    { text: "On that user, make an access key. AWS shows the secret once: copy both values into the form.", link: ["AWS: access keys", "https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html"] },
    { text: "Type the regions you use, separated by commas, such as us-east-1, us-west-2." },
  ],
  azure: [
    { text: "Make a service principal that may only read the subscription. Replace the ID with yours (Subscriptions, in the Azure portal).", command: "az ad sp create-for-rbac --name omnikrux --role Reader --scopes /subscriptions/<subscription-id>", link: ["Microsoft's guide", "https://learn.microsoft.com/en-us/cli/azure/azure-cli-sp-tutorial-1"] },
    { text: "The answer holds appId (the Client ID), password (the Client secret) and tenant (the Tenant ID). Copy them into the form." },
  ],
  gcp: [
    { text: "Make a service account for OmniKrux in your project and give it a read-only role such as Viewer. Replace PROJECT with the project ID.", command: "gcloud iam service-accounts create omnikrux --project PROJECT" },
    { text: "Give it the role.", command: "gcloud projects add-iam-policy-binding PROJECT --member serviceAccount:omnikrux@PROJECT.iam.gserviceaccount.com --role roles/viewer" },
    { text: "Make its key file, then choose that file in the form. Anyone who holds the file can read the project, so delete it from your computer after.", command: "gcloud iam service-accounts keys create omnikrux-key.json --iam-account omnikrux@PROJECT.iam.gserviceaccount.com", link: ["Google: service account keys", "https://cloud.google.com/iam/docs/keys-create-delete"] },
  ],
  oci: [
    { text: "In the Oracle Cloud console open your profile, then API keys, then Add API key, and let it make a key pair. Download the private key.", link: ["Oracle: API signing keys", "https://docs.oracle.com/en-us/iaas/Content/API/Concepts/apisigningkey.htm"] },
    { text: "The page that follows shows the tenancy OCID, the user OCID and the fingerprint. Copy them into the form and choose the private key file." },
    { text: "The user needs read access to what you want scanned. Ask your tenancy administrator for a group with read policies." },
  ],
  hetzner: [
    { text: "In the Hetzner Console open the project, then Security, then API tokens, and make a token with Read access. Read is enough to scan and plan.", link: ["Hetzner: API token", "https://docs.hetzner.com/cloud/api/getting-started/generating-api-token/"] },
    { text: "Type the project's name as the console shows it. The token does not carry it." },
  ],
  digitalocean: [
    { text: "In DigitalOcean open API, then Tokens, and make a personal access token with the read scopes the guide lists.", link: ["DigitalOcean: personal access token", "https://docs.digitalocean.com/reference/api/create-personal-access-token/"] },
    { text: "Type the team's name as DigitalOcean shows it, top left. Buckets need their own Spaces keys; leave them out and buckets are not read." },
  ],
  cloudflare: [
    { text: "In Cloudflare open My Profile, API Tokens, Create Token, and give it the read permissions the guide lists.", link: ["Cloudflare: create a token", "https://developers.cloudflare.com/fundamentals/api/get-started/create-token/"] },
    { text: "The Account ID is the 32 letters and digits on the right of any zone's Overview page." },
  ],
  proxmox: [
    { text: "In Proxmox open Datacenter, Permissions, API Tokens, and add a token. Its ID is written user@realm!tokenname.", link: ["Proxmox: API tokens", "https://pve.proxmox.com/wiki/User_Management#pveum_tokens"] },
    { text: "Give the token the PVEAuditor role on / to scan and plan. With privilege separation on, give the role to the token itself." },
    { text: "A server with its own certificate: paste /etc/pve/pve-root-ca.pem as the CA certificate." },
  ],
  vsphere: [
    { text: "In vCenter make a user for OmniKrux and give it the Read-only role on the vCenter, with Propagate to children." },
    { text: "Type the vCenter's address and that user, such as omnikrux@vsphere.local. A certificate your computers do not trust needs the vCenter's root certificate pasted as the CA certificate." },
  ],
};

export const CHANNEL: Record<string, HowStep[]> = {
  slack: [
    { text: "In Slack make an app for your workspace, turn on Incoming Webhooks and add a webhook to the channel that should get alerts.", link: ["Slack: incoming webhooks", "https://api.slack.com/messaging/webhooks"] },
    { text: "Copy the webhook URL Slack shows. Anyone who has it can post to that channel, so keep it to yourself." },
  ],
  teams: [
    { text: "In Teams a channel's webhook is made with Workflows (Microsoft changes these screens often, so follow its page, not a screenshot).", link: ["Microsoft: webhooks with Workflows", "https://support.microsoft.com/en-us/office/create-incoming-webhooks-with-workflows-for-microsoft-teams-8ae491c7-0394-4861-ba59-055e33f75498"] },
    { text: "Copy the URL the workflow gives you into the form." },
  ],
  ntfy: [
    { text: "Pick a topic name nobody could guess: anyone who knows it can read what is sent there. Install the ntfy app and subscribe to it.", link: ["ntfy: publishing", "https://docs.ntfy.sh/publish/"] },
    { text: "Leave the server empty to use ntfy.sh, or type your own. An access token is only for a topic that needs a login." },
  ],
  webhook: [
    { text: "Use the address of a service of yours that accepts a POST with JSON, for example a chat bridge or an incident tool." },
    { text: "If it wants a bearer token, add it below. It is stored encrypted and never shown again." },
  ],
  email: [
    { text: "Connect the mail account that should send the alerts first, under Mail and calendar accounts. Then choose it here and type who gets them.", link: ["Connect an email account", GUIDE + "accounts-and-notifications#imap-smtp-and-caldav-accounts"] },
  ],
};

export const SSO: HowStep[] = [
  { text: "In your sign-in provider, register OmniKrux as a web application (an OpenID Connect app). Paste the callback URL shown first in this form as its redirect URL." },
  { text: "Copy three things from the provider: the issuer address, the client ID and a client secret. The issuer is the address whose end is /.well-known/openid-configuration, without that end." },
  { text: "Keep the local administrator sign-in. It is how you get back in if the provider is down.", link: ["More about single sign-on", GUIDE + "sign-in#single-sign-on"] },
];

export const DIRECTORY = (how: string, name: string): HowStep[] => [
  { text: how },
  { text: `Read only: OmniKrux never changes anyone in ${name}. Press Read now after saving to check it works.`, link: ["More about the directory", GUIDE + "sign-in#directory"] },
];
