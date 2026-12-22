import { failure } from "../../api/http";
import { useSettingsInfo } from "../../api/useCloud";
import s from "./CloudSettings.module.css";
import { SettingsCard, SettingsRow, SettingsSection } from "./page";

export function EncryptionSection() {
  const info = useSettingsInfo();
  const key = info.data?.encryption;

  return <SettingsSection id="encryption" title="Secret key" hint="Without it, stored credentials cannot be read. Back it up with the data volume.">
    {info.isPending && <p className={s.muted}>Loading encryption settings…</p>}
    {info.isError && <p className={s.warning} role="alert">{failure(info.error)} <button type="button" data-reads onClick={() => void info.refetch()}>Retry encryption settings</button></p>}
    {key && <SettingsCard padded={false}>
      <SettingsRow title={key.source === "environment"
        ? "Secrets are encrypted with the key from OMNIKRUX_SECRET_KEY."
        : `Secrets are encrypted with the key in ${key.path}, created on first start. Keep it with the data volume: without it, stored credentials can't be read.`}>
        <span className="okx-badge okx-badge--success">Key present</span>
      </SettingsRow>
    </SettingsCard>}
  </SettingsSection>;
}
