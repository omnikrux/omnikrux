import { useState } from "react";
import { renderSVG } from "uqr";
import s from "./signin.module.css";

export type Key = { totp_key: string; otpauth: string };

const group4 = (k: string) => k.replace(/\s+/g, "").replace(/(.{4})(?=.)/g, "$1 ");

/** An authenticator key as text, as a QR code and as a link, for the app to add. */
export function KeyBlock({ k }: { k: Key }) {
  const [copied, setCopied] = useState(false);
  return (
    <>
      <div className={s.key} aria-label="Authenticator key">{group4(k.totp_key)}</div>
      {/* The input is our own otpauth address, so the SVG string is safe to place as is. */}
      <div className={s.qr} role="img" aria-label="QR code for the authenticator app" dangerouslySetInnerHTML={{ __html: renderSVG(k.otpauth) }} />
      <div className={s.row}>
        <button type="button" className="okx-btn okx-btn--sm" onClick={() => navigator.clipboard?.writeText(k.totp_key).then(() => setCopied(true))}>{copied ? "Copied" : "Copy key"}</button>
        <a href={k.otpauth}>Open in an authenticator app</a>
      </div>
    </>
  );
}
