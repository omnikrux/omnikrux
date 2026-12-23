import { useId, useRef, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { HowToGet } from "./page/HowToGet";
import { CLOUD_ACCOUNT, GUIDE } from "./howto";
import { createPortal } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";
import { failure, HttpError } from "../../api/http";
import type { AccountIn, CliLogin, CloudProvider } from "../../api/types";
import { connectAccount } from "../../api/useCloud";
import { DialogShell } from "../dock/ConfirmDialog";
import dialog from "../dock/ConfirmDialog.module.css";
import { CLOUD_PROVIDERS } from "./cloudProviders";
import { loginWords } from "./LoginsSection";
import s from "./CloudSettings.module.css";

type Source = "cli" | "entered";

export function accountInput(provider: CloudProvider, source: Source, form: FormData, secret: string, passphrase: string): AccountIn {
  const field = (name: string) => String(form.get(name) ?? "").trim();
  const parseRegions = () => field("regions").split(",").map(region => region.trim()).filter(Boolean);
  switch (provider) {
    case "azure": {
      const subscription_id = field("subscription_id");
      return source === "cli" ? { provider, source, subscription_id }
        : { provider, source, subscription_id, tenant_id: field("tenant_id"), client_id: field("client_id"), client_secret: secret };
    }
    case "aws": {
      const regions = parseRegions();
      return source === "cli" ? { provider, source, profile: field("profile"), regions }
        : { provider, source, regions, access_key_id: field("access_key_id"), secret_access_key: secret };
    }
    case "gcp": {
      const project_id = field("project_id");
      return source === "cli" ? { provider, source, project_id }
        : { provider, source, project_id, service_account_key: secret };
    }
    case "hetzner": return { provider, source: "entered", project: field("project"), token: secret.trim() };
    case "digitalocean": {
      const spaces_access_key = field("spaces_access_key"), spaces_secret_key = field("spaces_secret_key");
      return { provider, source: "entered", project: field("project"), token: secret.trim(),
        ...(spaces_access_key ? { spaces_access_key } : {}), ...(spaces_secret_key ? { spaces_secret_key } : {}) };
    }
    case "cloudflare": return { provider, source: "entered", project: field("project").trim().toLowerCase(), ...(field("name") && { name: field("name") }), token: secret.trim() };
    case "proxmox": return { provider, source: "entered", endpoint: field("endpoint"), token_id: field("token_id"), token: secret.trim(),
      ...(field("name") && { name: field("name") }), ...(field("ca_cert") && { ca_cert: field("ca_cert") }) };
    case "vsphere": return { provider, source: "entered", endpoint: field("endpoint"), username: field("username"), password: secret,
      ...(field("name") && { name: field("name") }), ...(field("ca_cert") && { ca_cert: field("ca_cert") }) };
    case "oci": {
      const regions = parseRegions();
      return source === "cli" ? { provider, source, profile: field("profile"), regions }
        : {
          provider, source, regions, tenancy_ocid: field("tenancy_ocid"), user_ocid: field("user_ocid"),
          fingerprint: field("fingerprint"), private_key: secret, ...(passphrase ? { passphrase } : {}),
        };
    }
  }
}

function TextField({ label, name, required = true, defaultValue, children }: {
  label: string; name: string; required?: boolean; defaultValue?: string; children?: ReactNode;
}) {
  return <label className={s.field}>
    {label}
    <input name={name} required={required} defaultValue={defaultValue} autoComplete="off" spellCheck={false} />
    {children}
  </label>;
}

function LoginChoice({ label, name, login, defaultValue }: {
  label: string; name: string; login: CliLogin | undefined; defaultValue?: string;
}) {
  return login?.choices.length ? <label className={s.field}>
    {label}
    <select name={name} required>
      {login.choices.map(choice => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
    </select>
  </label> : <TextField label={label} name={name} defaultValue={defaultValue} />;
}

const AwsRegions = ({ required }: { required: boolean }) =>
  <TextField label="Regions" name="regions" required={required}><small>Comma-separated, e.g. us-east-1, us-west-2</small></TextField>;

function CaField({ keysOnly, hint }: { keysOnly?: boolean; hint: string }) {
  return <label className={s.field}>
    CA certificate (optional)
    <textarea name="ca_cert" rows={4} className={s.secret} autoComplete="off" spellCheck={false} placeholder="-----BEGIN CERTIFICATE-----" />
    <small>{keysOnly ? "Leave empty to keep the one in use." : `${hint} Only that authority is then trusted. The check is never skipped.`}</small>
  </label>;
}

export function AccountFields({ provider, source, login, keysOnly }: { provider: CloudProvider; source: Source; login?: CliLogin; keysOnly?: boolean }) {
  const cli = source === "cli";
  switch (provider) {
    case "azure": return cli ? <LoginChoice label="Subscription" name="subscription_id" login={login} /> : <>
      <TextField label="Subscription ID" name="subscription_id" />
      <TextField label="Tenant ID" name="tenant_id" />
      <TextField label="Client ID" name="client_id" />
    </>;
    case "gcp": return cli ? <LoginChoice label="Project" name="project_id" login={login} />
      : <TextField label="Project ID" name="project_id" />;
    case "aws": return <>
      {cli ? <LoginChoice label="Profile" name="profile" login={login} /> : <TextField label="Access key ID" name="access_key_id" />}
      {!keysOnly && cli && <AwsRegions required={false} />}
    </>;
    case "hetzner": return keysOnly ? null : <TextField label="Project name" name="project"><small>As the Hetzner Console shows it. A token does not name its project.</small></TextField>;
    case "digitalocean": return <>
      {!keysOnly && <TextField label="Team name" name="project"><small>As DigitalOcean shows it, top left. A token does not name its team.</small></TextField>}
      <TextField label="Spaces access key (optional)" name="spaces_access_key" required={false}><small>Only buckets need it. Without it, Spaces buckets are not read.</small></TextField>
      <label className={s.field}>
        Spaces secret key (optional)
        <input type="password" name="spaces_secret_key" autoComplete="off" />
      </label>
    </>;
    case "cloudflare": return keysOnly ? null : <>
      <TextField label="Name" name="name" required={false}><small>What to call this account here, e.g. Shop. Without one it shows its ID.</small></TextField>
      <TextField label="Account ID" name="project"><small>The 32 character ID from the Cloudflare dashboard, on the right of any zone's Overview page.</small></TextField>
    </>;
    case "proxmox": return <>
      {!keysOnly && <>
        <TextField label="Name" name="name" required={false}><small>What to call it here, e.g. Lab. Without one it shows its address.</small></TextField>
        <TextField label="Address" name="endpoint"><small>As https://host:8006. A private address also needs its host in the OMNIKRUX_ONPREM_HOSTS setting.</small></TextField>
      </>}
      <TextField label="Token ID" name="token_id"><small>As user@realm!tokenname, e.g. omnikrux@pve!read.</small></TextField>
      <CaField keysOnly={keysOnly} hint="For a self-signed server: paste /etc/pve/pve-root-ca.pem." />
    </>;
    case "vsphere": return <>
      {!keysOnly && <>
        <TextField label="Name" name="name" required={false}><small>What to call it here, e.g. Lab. Without one it shows its address.</small></TextField>
        <TextField label="Address" name="endpoint"><small>As https://host. A private address also needs its host in the OMNIKRUX_ONPREM_HOSTS setting.</small></TextField>
      </>}
      <TextField label="User" name="username"><small>As vCenter signs it in, e.g. omnikrux@vsphere.local.</small></TextField>
      <CaField keysOnly={keysOnly} hint="For a certificate your computers do not already trust: paste the vCenter's root certificate." />
    </>;
    case "oci": return <>
      {cli ? <LoginChoice label="Profile" name="profile" login={login} defaultValue="DEFAULT" /> : <>
        <TextField label="Tenancy OCID" name="tenancy_ocid" />
        <TextField label="User OCID" name="user_ocid" />
        <TextField label="Fingerprint" name="fingerprint" />
      </>}
      {!keysOnly && <TextField label="Regions" name="regions" required={!cli}><small>Comma-separated, e.g. us-ashburn-1</small></TextField>}
    </>;
  }
}

// The server's own patterns (cloud/types.py), checked here so a typo does not cost the typed secret.
export const REGION = { aws: /^[a-z]{2}(-[a-z]+)+-\d+$/, oci: /^[a-z]{2}-[a-z]+-\d+$/ };

const GUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const OCID = /^ocid1\.[a-z0-9]+\.[a-z0-9-]*\.[a-z0-9-]*\.[a-z0-9]+$/;

/** The server's ID formats, checked here so its refusal (field names, a wiped secret) is never what a person reads. */
function idProblem(body: AccountIn): string | null {
  if (body.provider === "azure" && body.source !== "workload") {
    const ids = [["Subscription ID", body.subscription_id], ...(body.source === "entered" ? [["Tenant ID", body.tenant_id], ["Client ID", body.client_id]] : [])];
    const bad = ids.find(([, value]) => !GUID.test(value));
    return bad ? `${bad[0]} is 32 letters and digits with dashes, like 00000000-0000-0000-0000-000000000000.` : null;
  }
  if (body.provider === "gcp" && body.source !== "workload" && !/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(body.project_id))
    return "Project ID is 6 to 30 small letters, digits and dashes, starting with a letter.";
  if (body.provider === "oci" && body.source === "entered") {
    if (!OCID.test(body.tenancy_ocid)) return "Tenancy OCID starts with ocid1.tenancy. and is copied whole from the Oracle Console.";
    if (!OCID.test(body.user_ocid)) return "User OCID starts with ocid1.user. and is copied whole from the Oracle Console.";
    if (!/^[a-f0-9:]+$/i.test(body.fingerprint)) return "Fingerprint is pairs of letters and digits with colons, as the Oracle Console shows it.";
  }
  return null;
}

export function inputProblem(body: AccountIn): string | null {
  const id = idProblem(body);
  if (id) return id;
  if (body.source === "entered" && body.provider === "hetzner" && (body.token.length < 16 || body.token.length > 256))
    return "That is not a whole API token. Copy it again from the Hetzner Console.";
  if (body.source === "entered" && body.provider === "digitalocean") {
    if (body.token.length < 16 || body.token.length > 256) return "That is not a whole API token. Copy it again from DigitalOcean.";
    if (!body.spaces_access_key !== !body.spaces_secret_key) return "A Spaces key needs both its access key and its secret key.";
  }
  if (body.source === "entered" && body.provider === "cloudflare") {
    if (!/^[0-9a-f]{32}$/i.test(body.project)) return "A Cloudflare account ID is 32 letters and digits, as the dashboard shows it.";
    if (body.token.length < 16 || body.token.length > 256) return "That is not a whole API token. Copy it again from Cloudflare.";
  }
  if (body.source === "entered" && body.provider === "proxmox") {
    if (!/^https:\/\/\S+$/i.test(body.endpoint)) return "Give the address as https://host or https://host:port.";
    if (!/^[\w.-]+@[\w.-]+![\w.-]+$/.test(body.token_id)) return "A token ID looks like user@realm!tokenname.";
    if (body.token.length < 16 || body.token.length > 256) return "That is not a whole token secret. Copy it again from Proxmox.";
  }
  if (body.source === "entered" && body.provider === "vsphere") {
    if (!/^https:\/\/\S+$/i.test(body.endpoint)) return "Give the address as https://host or https://host:port.";
    if (!body.password) return "Enter the password.";
  }
  if (body.source === "workload" || (body.provider !== "aws" && body.provider !== "oci")) return null;
  const { provider } = body;
  const bad = body.regions?.find(region => !REGION[provider].test(region));
  if (body.source === "entered" && !body.regions?.length) return `Add at least one region, e.g. ${provider === "aws" ? "us-east-1" : "us-ashburn-1"}.`;
  if (bad) return `${bad} is not an ${body.provider === "aws" ? "AWS" : "Oracle"} region name. Use names like ${body.provider === "aws" ? "us-east-1" : "us-ashburn-1"}.`;
  if (body.provider === "aws" && body.source === "entered" && (!body.access_key_id || !body.secret_access_key.trim())) return "Enter the access key ID and the secret access key.";
  return null;
}

export const SECRET_LABEL = { azure: "Client secret", aws: "Secret access key", gcp: "Service account key JSON", oci: "Private key (PEM)", hetzner: "API token", digitalocean: "Personal access token", cloudflare: "API token", proxmox: "Token secret", vsphere: "Password" };
export const TOKEN_HINT: Partial<Record<CloudProvider, string>> = {
  hetzner: "In the Hetzner Console, open the project, then Security, API tokens. A Read token is enough to scan. Applying changes needs Read & Write.",
  digitalocean: "In DigitalOcean, open API, then Tokens. Read scopes are enough to scan: droplet, block_storage, vpc, firewall, database, domain, load_balancer, certificate, kubernetes, ssh_key, reserved_ip and snapshot. Applying changes also needs create, update and delete for what they touch.",
  cloudflare: "In Cloudflare, open My Profile, API Tokens, then Create Token. Read access is enough to scan: Zone Read, DNS Read, SSL and Certificates Read, Workers R2 Storage Read, and Account Settings Read for drift. Applying changes needs Zone Edit, DNS Edit, SSL and Certificates Edit and Workers R2 Storage Edit.",
  proxmox: "In Proxmox, open Datacenter, Permissions, API Tokens. The role PVEAuditor on / is enough to scan. Applying changes needs more on what they touch, e.g. PVEAdmin. With privilege separation on, give the role to the token itself.",
  vsphere: "In the vSphere Client, give the user the Read-only role on the vCenter, with Propagate to children. That is enough to scan. Applying changes needs a role that may change what they touch, e.g. Administrator.",
};
const KEY_FILES = { gcp: ".json,application/json", oci: ".pem,.key" };
// A service-account JSON or a PEM key is a few KB; anything far larger isn't a key.
const MAX_KEY_BYTES = 64 * 1024;

export type LoadedKey = { name: string; bytes: number };

/**
 * A private key for Google Cloud or Oracle Cloud: read from a file (never drawn on screen), or
 * pasted into a field that stays masked until "Show key". The text lives only in the dialog's
 * state, which the dialog clears on submit, close and failure.
 */
export function KeyField({ provider, value, loaded, onKey }: {
  provider: "gcp" | "oci"; value: string; loaded: LoadedKey | null;
  onKey: (value: string, loaded: LoadedKey | null) => void;
}) {
  const id = useId();
  const [shown, setShown] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function choose(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    input.value = "";  // the browser forgets the file; only its text is kept, in state
    if (!file) return;
    if (file.size > MAX_KEY_BYTES) {
      setProblem("That file is too large to be a key. Choose the key file itself.");
      return;
    }
    setProblem(null);
    const text = await file.text();
    onKey(text, { name: file.name, bytes: text.length });
  }

  return <div className={s.field} role="group" aria-labelledby={`${id}-label`}>
    <span id={`${id}-label`}>{SECRET_LABEL[provider]}</span>
    {loaded ? <p className={s.keyLoaded}>
      <span>Key loaded from {loaded.name} ({loaded.bytes} bytes)</span>
      <button type="button" className={dialog.btn} onClick={() => onKey("", null)}>Remove</button>
    </p> : <>
      <label className={s.keyFile}>
        <input type="file" accept={KEY_FILES[provider]} aria-label="Choose key file" onChange={event => void choose(event)} />
      </label>
      {problem && <small className={s.warning}>{problem}</small>}
      <label className={s.field} htmlFor={`${id}-paste`}>Or paste the key</label>
      <div className={s.keyPaste}>
        <textarea id={`${id}-paste`} value={value} required autoComplete="off" spellCheck={false} rows={4}
          className={`${s.secret}${shown ? "" : ` ${s.masked}`}`} data-masked={shown ? "false" : "true"}
          onChange={event => onKey(event.currentTarget.value, null)} />
        <button type="button" className={dialog.btn} aria-pressed={shown} onClick={() => setShown(old => !old)}>
          {shown ? "Hide key" : "Show key"}
        </button>
      </div>
    </>}
  </div>;
}

export function ConnectAccountDialog({ logins, onClose, onConnected, initial = "azure" }: { logins: CliLogin[]; onClose: () => void; onConnected?: () => void; initial?: CloudProvider }) {
  const client = useQueryClient();
  const title = useId();
  const loginHint = useId();
  const first = useRef<HTMLSelectElement>(null);
  const [provider, setProvider] = useState<CloudProvider>(initial);
  const [pickedSource, setSource] = useState<Source>(() => logins.some(login => login.provider === initial && login.state === "found") ? "cli" : "entered");
  const [secret, setSecret] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [loadedKey, setLoadedKey] = useState<LoadedKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const login = logins.find(item => item.provider === provider);
  const cliAvailable = login?.state === "found";
  const source = cliAvailable ? pickedSource : "entered";
  const meta = CLOUD_PROVIDERS[provider];
  const unavailable = !cliAvailable && (login?.state === "unreadable" ? loginWords(login) : `No ${meta.cli} login is available to OmniKrux. Enter credentials instead.`);

  function clearSecrets() {
    setSecret("");
    setPassphrase("");
    setLoadedKey(null);
  }

  function close() {
    clearSecrets();
    onClose();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const body = accountInput(provider, source, new FormData(event.currentTarget), secret, passphrase);
    const problem = inputProblem(body);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    try {
      await connectAccount(client, body);
      onConnected?.();
      close();
    } catch (err) {
      // A refusal (4xx) is the server saying what to fix: the typed secret stays in the form (in state only) so it is fixed, not retyped.
      if (!(err instanceof HttpError && err.status < 500)) clearSecrets();
      setError(err instanceof HttpError || err instanceof TypeError ? failure(err) : "Couldn't connect the account. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return createPortal(<DialogShell provider={meta.kube} role="dialog" busy={busy} onCancel={close}
    first={first} labelledBy={title} className={s.dialog}>
    <h2 className={dialog.title} id={title}>Connect a cloud account</h2>
    <form onSubmit={submit} autoComplete="off">
      <fieldset disabled={busy} className={s.fields}>
        <label className={s.field}>
          Provider
          <select ref={first} value={provider} onChange={event => {
            const next = event.currentTarget.value as CloudProvider;
            clearSecrets();
            setError(null);
            setSource(logins.some(login => login.provider === next && login.state === "found") ? "cli" : "entered");
            setProvider(next);
          }}>
            {Object.entries(CLOUD_PROVIDERS).map(([value, option]) => <option key={value} value={value}>{option.account}</option>)}
          </select>
        </label>
        {meta.cli && <fieldset className={s.source}>
          <legend>Sign in with</legend>
          <label>
            <input type="radio" name="source" checked={source === "cli"} disabled={!cliAvailable}
              aria-describedby={unavailable ? loginHint : undefined} onChange={() => { clearSecrets(); setError(null); setSource("cli"); }} />
            Use my {meta.cli} login
          </label>
          {unavailable && <p id={loginHint} className={login?.state === "unreadable" ? s.warning : s.muted}>{unavailable}</p>}
          <label>
            <input type="radio" name="source" checked={source === "entered"} onChange={() => { setError(null); setSource("entered"); }} />
            Enter credentials
          </label>
        </fieldset>}
        {source === "entered" && <HowToGet key={provider} id={`cloud-${provider}`} steps={CLOUD_ACCOUNT[provider]} docs={GUIDE + "cloud"} />}
        <AccountFields key={`${provider}/${source}`} provider={provider} source={source} login={login} />
        {source === "entered" && <>
          {provider === "gcp" || provider === "oci"
            ? <KeyField key={provider} provider={provider} value={secret} loaded={loadedKey} onKey={(value, loaded) => {
              setSource("entered");
              setSecret(value);
              setLoadedKey(loaded);
            }} />
            : <label className={s.field}>
              {SECRET_LABEL[provider]}
              <input type="password" value={secret} onChange={event => { setSource("entered"); setSecret(event.currentTarget.value); }} required autoComplete="off" />
              {TOKEN_HINT[provider] && <small>{TOKEN_HINT[provider]}</small>}
            </label>}
          {provider === "aws" && <AwsRegions required />}
          {provider === "oci" && <label className={s.field}>
            Passphrase (optional)
            <input type="password" value={passphrase} onChange={event => { setSource("entered"); setPassphrase(event.currentTarget.value); }} autoComplete="off" />
          </label>}
          <p className={s.muted}>Stored encrypted with the console's key and never sent back to the browser.</p>
        </>}
      </fieldset>
      {error && <p className={dialog.error} role="alert">{error}{error.includes("OMNIKRUX_ONPREM_HOSTS") && <> <a href="https://omnikrux.com/docs/user/cloud" target="_blank" rel="noopener noreferrer">How to allow this address</a></>}</p>}
      <div className={dialog.actions}>
        <button type="button" className={dialog.btn} disabled={busy} onClick={close}>Cancel</button>
        <button type="submit" className={`${dialog.btn} ${dialog.go}`} disabled={busy}>{busy ? "Checking the login…" : "Connect"}</button>
      </div>
    </form>
  </DialogShell>, document.body);
}
