import { failure } from "../../api/http";
import { useSettingsInfo } from "../../api/useCloud";
import s from "./CloudSettings.module.css";
import settings from "./SettingsView.module.css";

export function EncryptionSection() {
  const info = useSettingsInfo();
  const key = info.data?.encryption;

  return <section className={settings.section} id="encryption" aria-labelledby="encryption-heading">
    <div className={settings.sh}><h2 id="encryption-heading">Secret key</h2></div>
    {info.isPending && <p className={s.muted}>Loading encryption settings…</p>}
    {info.isError && <p className={s.warning} role="alert">{failure(info.error)} <button type="button" data-reads onClick={() => void info.refetch()}>Retry encryption settings</button></p>}
    {key && <div className={settings.group}><div className={settings.line}>
      <span className={settings.lab}>{key.source === "environment"
        ? "Secrets are encrypted with the key from OMNIKRUX_SECRET_KEY."
        : `Secrets are encrypted with the key in ${key.path}, created on first start. Keep it with the data volume: without it, stored credentials can't be read.`}</span>
      <span className="okx-badge okx-badge--success">Key present</span>
    </div></div>}
  </section>;
}
