import type { Endpoint, Security } from "./api/hubAccounts";

/**
 * The named mail providers of Add an account, as plain data: adding one is one entry.
 * Every host, port and address below is from the provider's own help pages (checked 2026-12-02).
 */
export interface MailProvider {
  id: string;
  name: string;
  letter: string;
  example: string;
  /** Address domains that mean this provider. */
  domains: string[];
  /** Ends of MX host names that mean this provider (for a custom domain it hosts). */
  mx: string[];
  imap: Endpoint;
  smtp: Endpoint;
  caldav?: string;
  /** `local`: the sign-in name is the part before the @. */
  username?: "local";
  /** Proton Mail Bridge: the user's own machine, one self-signed certificate that is pinned. */
  bridge?: boolean;
  guide: {
    title: string;
    /** One line on why a token sign-in is not possible, so the password is not a surprise. */
    why: string;
    steps: string[];
    link: string;
    /** Where the user takes this app password away again. */
    revoke: { text: string; link: string };
    limits: string[];
  };
}

const ep = (host: string, port: number, security: Security = "tls"): Endpoint => ({ host, port, security });

export const PROVIDERS: MailProvider[] = [
  {
    id: "yahoo", name: "Yahoo", letter: "Y", example: "you@yahoo.com",
    domains: ["yahoo.com", "ymail.com", "rocketmail.com", "yahoo.co.uk", "yahoo.de", "yahoo.fr", "yahoo.ca"], mx: ["yahoodns.net"],
    imap: ep("imap.mail.yahoo.com", 993), smtp: ep("smtp.mail.yahoo.com", 465), caldav: "https://caldav.calendar.yahoo.com",
    guide: {
      title: "Yahoo needs an app password",
      why: "Yahoo does not let self-hosted apps sign in with a token.",
      steps: ["Open Yahoo Account Security and sign in.", "Choose Create app password (or Generate app password) and name it OmniKrux.", "Paste the code Yahoo shows into App password below."],
      link: "https://login.yahoo.com/account/security",
      revoke: { text: "Remove it later under App passwords in Yahoo Account Security.", link: "https://login.yahoo.com/account/security" },
      limits: ["Yahoo shows the app password option only on some accounts; if you do not see it, Yahoo has not made it available for yours.", "Calendar sync through CalDAV is not offered on every Yahoo account. If Test says the calendar fails, mail can still be connected."],
    },
  },
  {
    id: "aol", name: "AOL", letter: "A", example: "you@aol.com",
    domains: ["aol.com", "aim.com"], mx: ["aol.com"],
    imap: ep("imap.aol.com", 993), smtp: ep("smtp.aol.com", 465),
    guide: {
      title: "AOL needs an app password",
      why: "AOL does not let self-hosted apps sign in with a token.",
      steps: ["Turn on 2-step verification in AOL Account Security.", "Choose Generate app password and name it OmniKrux.", "Paste the code AOL shows into App password below."],
      link: "https://login.aol.com/account/security",
      revoke: { text: "Remove it later under App passwords in AOL Account Security.", link: "https://login.aol.com/account/security" },
      limits: ["Mail only: AOL has no calendar that can be connected here."],
    },
  },
  {
    id: "icloud", name: "iCloud", letter: "i", example: "you@icloud.com",
    domains: ["icloud.com", "me.com", "mac.com"], mx: ["mail.icloud.com", "icloud.com"],
    imap: ep("imap.mail.me.com", 993), smtp: ep("smtp.mail.me.com", 587, "starttls"), caldav: "https://caldav.icloud.com",
    guide: {
      title: "iCloud needs an app-specific password",
      why: "Apple only offers app-specific passwords to other apps.",
      steps: ["Turn on two-factor authentication for your Apple Account.", "At account.apple.com open Sign-In and Security, then App-Specific Passwords, and create one named OmniKrux.", "Paste it into App password below."],
      link: "https://account.apple.com/account/manage",
      revoke: { text: "Remove it later at account.apple.com, Sign-In and Security, App-Specific Passwords.", link: "https://account.apple.com/account/manage" },
      limits: ["Changing your Apple Account password cancels every app-specific password; create a new one then.", "Use your full iCloud address as the address."],
    },
  },
  {
    id: "proton", name: "Proton Mail", letter: "P", example: "you@proton.me",
    domains: ["proton.me", "protonmail.com", "pm.me", "protonmail.ch"], mx: ["protonmail.ch"],
    imap: ep("127.0.0.1", 1143, "starttls"), smtp: ep("127.0.0.1", 1025, "starttls"), bridge: true,
    guide: {
      title: "Proton Mail connects through Proton Mail Bridge",
      why: "Proton has no sign-in for other apps. Proton Mail Bridge is its only way in.",
      steps: ["Install Proton Mail Bridge on a computer the hub can reach and sign in to it.", "In Bridge open your account's Mailbox details and copy the Bridge password. It is not your Proton password.", "Enter Bridge's address and ports below, check the certificate fingerprint, and paste the Bridge password."],
      link: "https://proton.me/support/bridge",
      revoke: { text: "Remove it later by signing the account out in Proton Mail Bridge.", link: "https://proton.me/support/bridge" },
      limits: ["A free Proton plan cannot connect: Bridge needs a paid plan.", "Proton calendars cannot be connected, only mail.", "Bridge uses its own certificate. Confirm the fingerprint once; if it ever changes, OmniKrux refuses to connect until you confirm it again."],
    },
  },
  {
    id: "fastmail", name: "Fastmail", letter: "F", example: "you@fastmail.com",
    domains: ["fastmail.com", "fastmail.fm"], mx: ["messagingengine.com"],
    imap: ep("imap.fastmail.com", 993), smtp: ep("smtp.fastmail.com", 465), caldav: "https://caldav.fastmail.com/",
    guide: {
      title: "Fastmail needs an app password",
      why: "Fastmail's token sign-in covers mail only and only on your own computer, so an app password is used.",
      steps: ["In Fastmail open Settings, Privacy & Security, Connected apps & API tokens, then Manage app passwords and access.", "Choose New app password, keep Mail, Contacts & Calendars, and generate it.", "Paste it into App password below."],
      link: "https://app.fastmail.com/settings/security/integrations",
      revoke: { text: "Remove it later under Manage app passwords and access in Fastmail settings.", link: "https://app.fastmail.com/settings/security/integrations" },
      limits: ["A Basic Fastmail plan cannot create app passwords or use IMAP."],
    },
  },
  {
    id: "zoho", name: "Zoho Mail", letter: "Z", example: "you@zoho.com",
    domains: ["zoho.com", "zohomail.com"], mx: ["zoho.com"],
    imap: ep("imap.zoho.com", 993), smtp: ep("smtp.zoho.com", 465), caldav: "https://calendar.zoho.com/",
    guide: {
      title: "Zoho needs IMAP turned on and an app password",
      why: "Zoho's token sign-in does not cover IMAP, so an app password is used.",
      steps: ["In Zoho Mail open Settings, Mail Accounts, IMAP Access and turn it on.", "In your Zoho account open Security, App Passwords and generate one named OmniKrux.", "Paste it into App password below, without spaces."],
      link: "https://accounts.zoho.com/home#security/app_password",
      revoke: { text: "Remove it later under App Passwords in your Zoho account's Security page.", link: "https://accounts.zoho.com/home#security/app_password" },
      limits: ["IMAP is not available on Zoho's free plan.", "These servers are for zoho.com accounts. Accounts in another Zoho region (zoho.eu, zoho.in) or on your own domain need Other (IMAP and SMTP).", "Only the main Zoho calendar is found."],
    },
  },
  {
    id: "gmx", name: "GMX", letter: "G", example: "you@gmx.com",
    domains: ["gmx.com", "gmx.us"], mx: [],
    imap: ep("imap.gmx.com", 993), smtp: ep("mail.gmx.com", 587, "starttls"),
    guide: {
      title: "GMX needs POP3 and IMAP turned on",
      why: "GMX does not let self-hosted apps sign in with a token.",
      steps: ["In GMX open Email, Settings, POP3 & IMAP and allow access from other programs.", "If GMX asks for an app password, create one in your GMX account settings.", "Enter your GMX password or app password below."],
      link: "https://support.gmx.com/pop-imap/toggle.html",
      revoke: { text: "Remove it later by turning off POP3 and IMAP access in GMX settings, or by changing your password.", link: "https://support.gmx.com/pop-imap/toggle.html" },
      limits: ["Mail only. GMX turns IMAP off again after a long time unused.", "These servers are for gmx.com addresses. A gmx.net or gmx.de address needs Other (IMAP and SMTP) with imap.gmx.net and mail.gmx.net."],
    },
  },
  {
    id: "maildotcom", name: "mail.com", letter: "m", example: "you@mail.com",
    domains: ["mail.com", "email.com", "usa.com"], mx: [],
    imap: ep("imap.mail.com", 993), smtp: ep("smtp.mail.com", 587, "starttls"),
    guide: {
      title: "mail.com needs IMAP turned on",
      why: "mail.com does not let self-hosted apps sign in with a token.",
      steps: ["In mail.com open Email, Settings, POP3 & IMAP and enable access.", "Enter your mail.com password below."],
      link: "https://support.mail.com/premium/imap/server.html",
      revoke: { text: "Remove it later by turning off IMAP access in mail.com settings, or by changing your password.", link: "https://support.mail.com/premium/imap/server.html" },
      limits: ["IMAP is only for mail.com Premium accounts.", "Mail only."],
    },
  },
  {
    id: "yandex", name: "Yandex", letter: "Я", example: "you@yandex.com",
    domains: ["yandex.com", "yandex.ru", "ya.ru"], mx: ["yandex.net", "yandex.ru"],
    imap: ep("imap.yandex.com", 993), smtp: ep("smtp.yandex.com", 465), username: "local",
    guide: {
      title: "Yandex needs mail client access and an app password",
      why: "Yandex checks every app by hand before it can use a token, so a self-hosted install uses an app password.",
      steps: ["In Yandex Mail settings, Email clients, allow access from the imap.yandex.com server via IMAP and with app passwords.", "In your Yandex ID open App passwords, choose Mail and create one.", "Paste it into App password below. It is shown once."],
      link: "https://id.yandex.com/security/app-passwords",
      revoke: { text: "Remove it later under App passwords in your Yandex ID.", link: "https://id.yandex.com/security/app-passwords" },
      limits: ["Mail only."],
    },
  },
];

/** The way in while Sign in with Google is not set up. Not in PROVIDERS: Google addresses go to the sign-in. */
export const GMAIL: MailProvider = {
  id: "gmail", name: "Gmail", letter: "G", example: "you@gmail.com",
  domains: [], mx: [],
  imap: ep("imap.gmail.com", 993), smtp: ep("smtp.gmail.com", 465),
  guide: {
    title: "Gmail with an app password",
    why: "This connects your own mailbox without setting up Sign in with Google.",
    steps: ["Turn on 2-Step Verification in your Google Account.", "Open App passwords and create one named OmniKrux.", "Paste the code Google shows into App password below."],
    link: "https://myaccount.google.com/apppasswords",
    revoke: { text: "Remove it later under App passwords in your Google Account.", link: "https://myaccount.google.com/apppasswords" },
    limits: ["Mail only. Google Calendar needs Sign in with Google.", "A work or school account may have app passwords turned off. Then ask the person who runs OmniKrux."],
  },
};

/** The sign-in domains that have their own sign-in button instead of a form. */
export const SIGN_IN_DOMAINS: Record<"microsoft" | "google", string[]> = {
  microsoft: ["outlook.com", "hotmail.com", "live.com", "msn.com", "office365.com"],
  google: ["gmail.com", "googlemail.com"],
};
const SIGN_IN_MX: Record<"microsoft" | "google", string[]> = { microsoft: ["mail.protection.outlook.com"], google: ["google.com", "googlemail.com"] };

export type Guess = { kind: "sign-in"; provider: "microsoft" | "google" } | { kind: "provider"; provider: MailProvider } | null;

export const domainOf = (address: string) => /^[^@\s]+@([^@\s]+\.[A-Za-z]{2,})$/.exec(address.trim())?.[1].toLowerCase() ?? null;

/** What the address's domain alone says. */
export function guessByDomain(address: string): Guess {
  const d = domainOf(address);
  if (!d) return null;
  for (const p of ["microsoft", "google"] as const) if (SIGN_IN_DOMAINS[p].includes(d)) return { kind: "sign-in", provider: p };
  const found = PROVIDERS.find(p => p.domains.includes(d));
  return found ? { kind: "provider", provider: found } : null;
}

const hosted = (host: string, ends: string[]) => ends.some(e => host === e || host.endsWith(`.${e}`));
/** What the MX hosts of a custom domain say. */
export function guessByMx(hosts: string[]): Guess {
  for (const p of ["microsoft", "google"] as const) if (hosts.some(h => hosted(h, SIGN_IN_MX[p]))) return { kind: "sign-in", provider: p };
  const found = PROVIDERS.find(p => hosts.some(h => hosted(h, p.mx)));
  return found ? { kind: "provider", provider: found } : null;
}
