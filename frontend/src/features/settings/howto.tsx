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
    { text: "In the AWS console open IAM, then Users in the left menu, and make a user just for OmniKrux with read-only access, for example the AWS managed policy ReadOnlyAccess.", link: ["AWS: the ReadOnlyAccess policy", "https://docs.aws.amazon.com/aws-managed-policy/latest/reference/ReadOnlyAccess.html"] },
    { text: "On that user, make an access key. AWS shows the secret once: copy both values into the form.", link: ["AWS: access keys", "https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html"] },
    { text: "Type the regions you use, separated by commas, such as us-east-1, us-west-2." },
  ],
  azure: [
    { text: "Make a service principal that may only read the subscription. Replace the ID with your subscription's ID (it is on the subscription's page in the Azure portal).", command: "az ad sp create-for-rbac --name omnikrux --role Reader --scopes /subscriptions/<subscription-id>", link: ["Microsoft's guide", "https://learn.microsoft.com/en-us/cli/azure/azure-cli-sp-tutorial-1"] },
    { text: "The answer holds appId (the Client ID), password (the Client secret) and tenant (the Tenant ID). Copy them into the form." },
  ],
  gcp: [
    { text: "Make a service account for OmniKrux in your project. Replace PROJECT with the project ID.", command: "gcloud iam service-accounts create omnikrux --project PROJECT", link: ["Google: create a service account", "https://docs.cloud.google.com/sdk/gcloud/reference/iam/service-accounts/create"] },
    { text: "Give it a read-only role (Viewer here).", command: "gcloud projects add-iam-policy-binding PROJECT --member serviceAccount:omnikrux@PROJECT.iam.gserviceaccount.com --role roles/viewer" },
    { text: "Make its key file, then choose that file in the form. Anyone who holds the file can read the project, so keep it safe.", command: "gcloud iam service-accounts keys create omnikrux-key.json --iam-account omnikrux@PROJECT.iam.gserviceaccount.com", link: ["Google: service account keys", "https://docs.cloud.google.com/iam/docs/keys-create-delete"] },
  ],
  oci: [
    { text: "In the Oracle Cloud console open the Profile menu, then User settings, then API Keys under Resources, then Add API Key, and let it make a key pair. Download the private key.", link: ["Oracle: API signing keys", "https://docs.oracle.com/en-us/iaas/Content/API/Concepts/apisigningkey.htm"] },
    { text: "The configuration file preview that follows shows the tenancy OCID, the user OCID and the fingerprint. Copy them into the form and choose the private key file." },
    { text: "The user needs read access to what you want scanned. Oracle's policy pages say how a group gets it; ask your tenancy administrator.", link: ["Oracle: policies", "https://docs.oracle.com/en-us/iaas/Content/Identity/Concepts/policygetstarted.htm"] },
  ],
  hetzner: [
    { text: "In the Hetzner Console open the project, then Security, then API tokens, and make a token with Read access. Read is enough to scan and plan.", link: ["Hetzner: API token", "https://docs.hetzner.com/cloud/api/getting-started/generating-api-token/"] },
    { text: "Type the project's name as the console shows it. The token does not carry it." },
  ],
  digitalocean: [
    { text: "In DigitalOcean open Account, then API, then the Tokens tab, then Generate New Token, and choose the Read Only scope.", link: ["DigitalOcean: personal access token", "https://docs.digitalocean.com/reference/api/create-personal-access-token/"] },
    { text: "Type the team's name as DigitalOcean shows it. Buckets need their own Spaces keys; leave them out and buckets are not read." },
  ],
  cloudflare: [
    { text: "In Cloudflare open your profile at the top right, then Settings, API tokens, Create token. Start from scratch and add the read-only permissions for what you want scanned.", link: ["Cloudflare: create a token", "https://developers.cloudflare.com/fundamentals/api/get-started/create-token/"] },
    { text: "The Account ID is the 32 letters and digits in the API section of a domain's Overview page.", link: ["Cloudflare: find your IDs", "https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/"] },
  ],
  proxmox: [
    { text: "In Proxmox add an API token for a user (in Datacenter, Permissions, API Tokens). Its ID is written user@realm!tokenname.", link: ["Proxmox: API tokens", "https://pve.proxmox.com/wiki/User_Management#pveum_tokens"] },
    { text: "Give the token the PVEAuditor role, which is read only access. With privilege separation on (the default for a new token), give the role to the token itself." },
    { text: "A server with its own certificate: paste /etc/pve/pve-root-ca.pem as the CA certificate." },
  ],
  vsphere: [
    { text: "In vCenter make a user for OmniKrux and give it the Read-only role on the vCenter. Choose Propagate to children: it is off by default, and without it the user sees nothing below.", link: ["VMware: vSphere security guide", "https://techdocs.broadcom.com/us/en/vmware-cis/vsphere/vsphere/8-0/vsphere-security.html"] },
    { text: "Type the vCenter's address and that user, such as omnikrux@vsphere.local. A certificate your computers do not trust needs the vCenter's root certificate pasted as the CA certificate." },
  ],
};

export const CHANNEL: Record<string, HowStep[]> = {
  slack: [
    { text: "In Slack make an app for your workspace, turn on Incoming Webhooks and add a webhook to the channel that should get alerts.", link: ["Slack: incoming webhooks", "https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/"] },
    { text: "Copy the webhook URL Slack shows. Treat it as a secret." },
  ],
  teams: [
    { text: "In Teams a channel's webhook is made with Workflows (Microsoft changes these screens often, so follow its page, not a screenshot).", link: ["Microsoft: webhooks with Workflows", "https://support.microsoft.com/en-us/workflows/send-messages-in-teams-using-incoming-webhooks"] },
    { text: "Copy the URL the workflow gives you into the form." },
  ],
  ntfy: [
    { text: "Pick a topic name nobody could guess: anyone who knows it can read what is sent there. Install the ntfy app and subscribe to it.", link: ["ntfy: subscribe on a phone", "https://docs.ntfy.sh/subscribe/phone/"] },
    { text: "Leave the server empty to use the default ntfy server, or type your own. An access token is only for a topic that needs a login." },
  ],
  discord: [
    { text: "In Discord open the channel's settings, then Integrations, then Webhooks, and make a new webhook.", link: ["Discord: webhooks", "https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks"] },
    { text: "Copy the webhook URL. Treat it as a secret. A message never pings anyone." },
  ],
  mattermost: [
    { text: "In Mattermost open Integrations, then Incoming Webhooks, and add one for the channel that should get alerts. An administrator may need to turn webhooks on first.", link: ["Mattermost: incoming webhooks", "https://developers.mattermost.com/integrate/webhooks/incoming/"] },
    { text: "Copy the webhook URL. Treat it as a secret." },
  ],
  telegram: [
    { text: "In Telegram talk to @BotFather, send /newbot and follow the steps. It gives you the bot token.", link: ["Telegram: bots", "https://core.telegram.org/bots#how-do-i-create-a-bot"] },
    { text: "Send your bot any message (or add it to the group or channel), then open the bot's getUpdates page to read the chat id. Use @name for a public channel." },
    { text: "Take care with the token: whoever has it controls the bot. It is stored encrypted and never shown again." },
  ],
  matrix: [
    { text: "Make an account for OmniKrux on your Matrix server and invite it to the room that should get alerts. Accept the invite once from a Matrix app." },
    { text: "Copy the room id (in the room's settings, under Advanced; it starts with !) and an access token for the account.", link: ["Matrix: client API", "https://spec.matrix.org/latest/client-server-api/"] },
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
