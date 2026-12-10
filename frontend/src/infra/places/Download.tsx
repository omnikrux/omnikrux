import { useState } from "react";
import { failure } from "../../api/http";
import shared from "../Infra.module.css";
import { download } from "./api";

export default function Download({ url, fileName, label }: { url: string; fileName: string; label: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <>
      <button type="button" className={shared.btn} disabled={busy} onClick={() => {
        setBusy(true);
        setError("");
        download(url, fileName).catch(e => setError(failure(e))).finally(() => setBusy(false));
      }}>{label}</button>
      {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
    </>
  );
}
