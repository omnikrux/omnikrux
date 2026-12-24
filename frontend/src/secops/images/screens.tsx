import { useQueryClient } from "@tanstack/react-query";
import { SiemSettings } from "../siem/SiemSettings";
import { useState } from "react";
import { isChanged, isGone, useLastSeen } from "../../api/Changed";
import { failure } from "../../api/http";
import { useOpenFix, useRepos } from "../api";
import { Empty } from "../parts";
import { ReviewSheet } from "../../features/shell/ReviewSheet";
import s from "../Secops.module.css";
import { CodePage } from "../code/CodePage";
import { ImagePage } from "./ImagePage";
import { ImagesPage } from "./ImagesPage";
import { RegistryForm, REGISTRY } from "./RegistryForm";
import { SigningSettings } from "./SigningSettings";
import { WherePage } from "./WherePage";
import {
  codeCut, codeGaps, gapNames, toCode, toImageDetail, toImages, toSearch, useAddRegistry, useChangeRegistry, useCode, useImage, useImages, useRegistries, useRemoveRegistry, useSaveSigning, useSearch, useSigning,
} from "./api";

const Loading = () => <p role="status" className={s.tiny}>Loading...</p>;
const Down = ({ e }: { e: unknown }) => <Empty title="Security did not answer">{failure(e)}</Empty>;
const go = (path: string) => { location.hash = `#/secops/${path}`; };

export function ImagesScreen() {
  const q = useImages();
  if (q.isPending) return <Loading />;
  if (q.error || !q.data) return <Down e={q.error} />;
  return <ImagesPage view={toImages(q.data)} onOpen={id => go(`image/${encodeURIComponent(id)}`)} onWhere={() => go("where")} onConnect={() => go("connections")} />;
}

export function ImageScreen({ id, operator }: { id: string; operator: boolean }) {
  const q = useImage(id);
  const fix = useOpenFix();
  if (q.isPending) return <Loading />;
  if (q.error || !q.data) return <Empty title="This image is not available">{failure(q.error)}</Empty>;
  return <ImagePage d={toImageDetail(q.data)} canFix={operator} busy={fix.isPending} error={fix.error ? failure(fix.error) : null}
    onBack={() => go("images")} onOpenFix={fix.mutate} onFind={() => go("where")} />;
}

export function CodeScreen({ operator }: { operator: boolean }) {
  const q = useCode();
  const repos = useRepos(false);
  const fix = useOpenFix();
  // a list that failed is pending again while it is re-read: keep the page then
  if (q.isPending || (repos.isPending && !repos.errorUpdateCount)) return <Loading />;
  const reposDown = <Down e={repos.error ?? "The repo list could not be read."} />;
  if (q.error || !q.data) return <Down e={q.error} />;
  const rows = toCode(q.data);
  if (!repos.data && !rows.length) return reposDown;
  return (
    <>
      {!repos.data && reposDown}
      {fix.error && <p className={s.err} role="alert">{failure(fix.error)}</p>}
      <CodePage rows={rows} gaps={codeGaps(q.data)} cut={codeCut(q.data)} reposRead={repos.data ? repos.data.filter(r => r.score !== null).length : null} canFix={operator} busy={fix.isPending}
        onOpen={id => go(`finding/${id}`)} onOpenFix={fix.mutate} />
    </>
  );
}

export function WhereScreen({ query }: { query: string }) {
  const q = useSearch(query);
  const imgs = useImages();
  const unknown = imgs.isPending || imgs.error ? ["image gaps could not be read"] : [];
  return <WherePage key={query} query={query} loading={q.isFetching} error={q.error ? failure(q.error) : null}
    result={q.data ? toSearch(q.data, [...unknown, ...gapNames(imgs.data?.not_checked ?? [])]) : null}
    onSearch={v => go(`where/${encodeURIComponent(v)}`)} onImage={id => go(`image/${encodeURIComponent(id)}`)} />;
}

export function SettingsScreen({ admin }: { admin: boolean }) {
  const q = useSigning(admin);
  const save = useSaveSigning();
  if (!admin) return <Empty title="Settings are for admins">An admin sets which signatures count as yours.</Empty>;
  const siem = <SiemSettings onGo={() => { location.hash = "#/secops/siem"; }} />;
  if (q.isPending) return <><Loading />{siem}</>;
  if (q.error || !q.data) return <><Down e={q.error} />{siem}</>;
  return <><SigningSettings value={q.data} canEdit busy={save.isPending} error={save.error && !isChanged(save.error) ? failure(save.error) : null} changed={save.error}
    onLoad={() => { save.reset(); void q.refetch(); }} onSave={(n, done) => save.mutate(n, { onSuccess: done })} />{siem}</>;
}

/** The registries under Setup, Connections. The token is never read back: only its kind and name show. */
export function Registries({ admin }: { admin: boolean }) {
  const [adding, setAdding] = useState(false);
  const qc = useQueryClient();
  const q = useRegistries();
  const add = useAddRegistry();
  const change = useChangeRegistry();
  const remove = useRemoveRegistry();
  const images = useImages();
  const [editing, setEditing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  // Deleted by someone else while its form is open: the form stays, with what was typed, and says so.
  const { seen: edited, gone: editedGone } = useLastSeen(q.data?.find(r => r.id === editing), editing !== null), gone = q.data?.find(r => r.id === removing);
  const regs = q.data ?? [];
  return (
    <>
      <div className={s.chips} style={{ justifyContent: "space-between", alignItems: "center" }}>
        <h3 className={s.h3}>Container registries</h3>
        {admin && <button className="okx-btn" onClick={() => setAdding(true)}>Connect a registry</button>}
      </div>
      {q.error ? <p className={s.err} role="alert">{failure(q.error)}</p> : regs.length === 0 ? <p className={s.tiny}>{q.isPending ? "Loading..." : "No registry connected. GHCR, Docker Hub, Harbor and Azure Container Registry can be read."}</p> : (
        <div className={s.cards3}>
          {regs.map(r => (
            <div className={s.card} key={r.id}>
              <b>{r.name}</b>
              <small className={s.tiny} style={{ margin: 0 }}>{REGISTRY[r.kind]}{r.base_url ? `, ${r.base_url}` : ""}, {r.mode === "all" ? "all images" : "chosen images"}</small>
              {(images.data?.not_checked ?? []).filter(g => g.connection_id === r.id).map(g => (
                <small key={`${g.field}${g.need}`} className={s.err} style={{ margin: 0 }}>Not checked: {g.need}</small>
              ))}
              {admin && <div className={s.chips}>
                <button className="okx-btn okx-btn--sm" aria-label={`Edit registry ${r.name}`} onClick={() => { change.reset(); setAdding(false); setEditing(r.id); }}>Edit</button>
                <button className="okx-btn okx-btn--sm" aria-label={`Remove registry ${r.name}`} onClick={() => { remove.reset(); setRemoving(r.id); }}>Remove</button>
              </div>}
            </div>
          ))}
        </div>
      )}
      {edited && admin && <RegistryForm key={edited.id} initial={edited} gone={editedGone || isGone(change.error)} reread={() => void qc.invalidateQueries({ queryKey: ["secops"] })} busy={change.isPending} error={change.error ? failure(change.error) : null}
        onCancel={() => setEditing(null)} onSave={b => change.mutate({ id: edited.id, ...b }, { onSuccess: () => setEditing(null) })} />}
      {gone && admin && (
        <ReviewSheet title={`Remove ${gone.name}?`} busy={remove.isPending} confirmLabel="Remove registry" danger error={remove.error && failure(remove.error)}
          onConfirm={() => remove.mutate(gone.id, { onSuccess: () => { setRemoving(null); setEditing(e => (e === gone.id ? null : e)); } })} onCancel={() => setRemoving(null)}
          facts={[
            ["What changes", "Its images and their scan results leave OmniKrux, and the stored token is deleted."],
            ["In the registry", "Nothing changes."],
            ["Can it be undone", "No. Connecting it again starts over."],
          ]} />
      )}
      {adding && admin && <RegistryForm busy={add.isPending} error={add.error ? failure(add.error) : null}
        onCancel={() => { add.reset(); setAdding(false); }} onSave={b => add.mutate(b, { onSuccess: () => setAdding(false) })} />}
    </>
  );
}
