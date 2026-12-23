import type { MailAccount } from "./api";
import { clock } from "./when";
import s from "./EmailApp.module.css";

const PROVIDER = { microsoft: "Microsoft", google: "Google", imap: "IMAP" } as const;
export const isExpired = (a: MailAccount) => a.state === "sign_in_expired" || a.status.problem?.code === "sign_in_expired";
export const notGranted = (a: MailAccount) => a.missing.includes("mail.read") || a.status.problem?.code === "need_not_granted";
export const isDown = (a: MailAccount) => a.state === "unreachable" || a.status.problem?.code === "provider_unreachable";

/** How old an account's last update is, in the words under the account name. */
export function updatedText(a: MailAccount, now: Date): string | null {
  if (!a.status.updated_at) return null;
  const secs = Math.max(0, Math.floor((now.getTime() - new Date(a.status.updated_at).getTime()) / 1000));
  return secs < 60 ? "Updated just now" : `Updated ${howLong(Math.floor(secs / 60), true)} ago`;
}

/** A length of time in the largest whole unit: "5 min", "7 hours", "2 days" (long: "5 minutes"). */
export function howLong(minutes: number, short = false): string {
  const n = minutes < 60 ? minutes : minutes < 1440 ? Math.round(minutes / 60) : Math.round(minutes / 1440);
  const unit = minutes < 60 ? (short ? "min" : n === 1 ? "minute" : "minutes") : `${minutes < 1440 ? "hour" : "day"}${n === 1 ? "" : "s"}`;
  return `${n} ${unit}`;
}

/** What is wrong with each account, above the list; an account that works says nothing. */
/** How often /accounts is asked: fast only while an account is still on its first pass, else a slow fallback (every change refreshes it by hand). */
export const ACCOUNTS_FAST_MS = 5000;
export const ACCOUNTS_SLOW_MS = 120000;
export const accountsEvery = (accounts?: MailAccount[]) =>
  accounts?.some((a) => !isExpired(a) && !notGranted(a) && !a.status.updated_at && !a.status.problem) ? ACCOUNTS_FAST_MS : ACCOUNTS_SLOW_MS;

export function AccountAlerts({ accounts, now, onTry, onSettings }: {
  accounts: MailAccount[]; now: Date; onTry(id: string): void; onSettings(): void;
}) {
  return (
    <div className={s.alerts}>
      {accounts.map((a) => {
        const at = a.status.updated_at ? new Date(a.status.updated_at) : null;
        if (isExpired(a)) return (
          <div key={a.id} className={s.alert} role="alert">
            <strong>Sign-in expired for {a.address}</strong>
            <span>Mail from this {PROVIDER[a.provider]} account is paused. Last sync: {at ? clock(at) : "never"}.</span>
            <button type="button" className={s.ghost} onClick={onSettings}>Sign in again in Settings</button>
          </div>
        );
        if (notGranted(a)) return (
          <div key={a.id} className={s.alert} role="alert">
            <strong>{a.address}</strong>
            <span>Sign in again in Settings to let Email read mail from this account.</span>
            <button type="button" className={s.ghost} onClick={onSettings}>Sign in again in Settings</button>
          </div>
        );
        if (a.status.stale) {
          const minutes = at ? Math.max(1, Math.floor((now.getTime() - at.getTime()) / 60000)) : null;
          return (
            <div key={a.id} className={s.alert}>
              {/* the minute count changes every minute, so it stays out of the alert and is not announced */}
              <strong role="alert">No update from {a.address}: {a.status.problem?.message ?? "the server has not answered."}</strong>
              {minutes && <span role="status" aria-live="off">For {howLong(minutes)}.</span>}
              <button type="button" className={s.ghost} onClick={() => onTry(a.id)}>Try now</button>
            </div>
          );
        }
        if (isDown(a)) return (
          <div key={a.id} className={s.alert} role="alert">
            <strong>Could not reach the server for {a.address}</strong>
            <span>{a.status.problem?.message ?? "The mail server could not be reached."} Trying again.</span>
          </div>
        );
        if (a.status.problem) return (
          <div key={a.id} className={s.alert} role="alert">
            <strong>{a.address}</strong>
            <span>{a.status.problem.message} Last sync: {at ? clock(at) : "never"}.</span>
            {a.status.problem.code === "auth_failed" && <button type="button" className={s.ghost} onClick={onSettings}>Sign in again in Settings</button>}
          </div>
        );
        return null;
      })}
    </div>
  );
}
