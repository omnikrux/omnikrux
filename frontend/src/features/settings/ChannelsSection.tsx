import { useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { DialogShell } from "../dock/ConfirmDialog";
import c from "../dock/ConfirmDialog.module.css";
import { getChannels, removeChannel, setDefaultChannel, testChannel, words, type Channel, type ChannelResult } from "./api/hubAccounts";
import { ChannelForm, KIND_NAMES } from "./ChannelForm";
import { Drawer } from "./Drawer";
import settings from "./SettingsView.module.css";
import s from "./HubSettings.module.css";

export const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
export const channelName = (ch: Channel) => ch.builtin ? "OmniKrux (always on)" : ch.name;

function RemoveChannel({ channel, onClose, onRemoved, focusAfter }: { channel: Channel; onClose: () => void; onRemoved: () => void; focusAfter: React.RefObject<HTMLElement | null> }) {
  const back = useRef<HTMLElement | null>(null);
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function confirm() {
    setBusy(true); setError(null);
    try { await removeChannel(channel.id); back.current = focusAfter.current; onRemoved(); onClose(); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  return createPortal(<DialogShell provider="hub" busy={busy} onCancel={onClose} first={cancel} restoreFocusTo={back} labelledBy={`${id}-t`} describedBy={`${id}-b`}>
    <h2 className={c.title} id={`${id}-t`}>Remove {channel.name}?</h2>
    <div id={`${id}-b`}><p>Reminders and alerts stop going here.{channel.is_default && " It is the default channel, so the default moves back to OmniKrux."}</p></div>
    {error && <p className={c.error} role="alert">{error}</p>}
    <div className={c.actions}>
      <button type="button" className={c.btn} ref={cancel} disabled={busy} onClick={onClose}>Cancel</button>
      <button type="button" className={`${c.btn} ${c.go}`} disabled={busy} onClick={() => void confirm()}>{busy ? "Removing…" : "Remove channel"}</button>
    </div>
  </DialogShell>, document.body);
}

function LastTest({ ch, fresh }: { ch: Channel; fresh?: ChannelResult }) {
  const ok = fresh ? fresh.ok : ch.last_ok, message = fresh ? fresh.message : ch.last_message;
  const at = fresh?.sent_at ?? ch.last_sent_at;
  if (ok === null || ok === undefined) return <span className={s.chip}>Never tested</span>;
  return <><span className={`${s.chip} ${ok ? s.ok : s.bad}`}>{ok ? "Delivered" : "Failed"}</span> <span className={s.sm}>{at ? clock(at) : ""}{!ok && message ? ` ${message}` : ""}</span></>;
}

/** Settings, Channels: where reminders and alerts go. One is the default; each can be tested. */
export function ChannelsSection() {
  const hid = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["hub", "channels"], queryFn: getChannels, retry: false });
  const [panel, setPanel] = useState<{ edit?: Channel } | null>(null);
  const [removing, setRemoving] = useState<Channel | null>(null);
  const [fresh, setFresh] = useState<Record<string, ChannelResult>>({});
  const [testing, setTesting] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const refresh = () => client.invalidateQueries({ queryKey: ["hub", "channels"] });

  async function makeDefault(id: string) {
    setProblem(null);
    try { await setDefaultChannel(id); await refresh(); } catch (err) { setProblem(words(err)); }
  }
  async function test(ch: Channel) {
    setProblem(null); setTesting(ch.id);
    try { const r = await testChannel(ch.id); setFresh(old => ({ ...old, [ch.id]: r })); void refresh(); } catch (err) { setProblem(words(err)); } finally { setTesting(null); }
  }

  return <section className={settings.section} id="channels" aria-labelledby={`${hid}-h`}>
    <div className={s.head}>
      <div><h2 id={`${hid}-h`} ref={heading} tabIndex={-1}>Channels</h2><p className={settings.lede}>Where OmniKrux sends reminders and alerts. The default channel is used unless an app asks for another.</p></div>
      <button type="button" className={s.primary} onClick={() => setPanel({})}>Add a channel</button>
    </div>
    {problem && <p className={s.err} role="alert">{problem}</p>}
    {q.isPending && <p className={s.sm}>Loading channels…</p>}
    {q.isError && <p className={s.err} role="alert">{words(q.error)} <button type="button" className={s.btn} onClick={() => void q.refetch()}>Retry channels</button></p>}
    {q.data && <div className={s.tableWrap}><table className={s.table}>
      <caption className="sr-only" style={{ position: "absolute", left: -9999 }}>Channels</caption>
      <thead><tr><th scope="col">Default</th><th scope="col">Name</th><th scope="col">Kind</th><th scope="col">Last test</th><th scope="col"><span style={{ position: "absolute", left: -9999 }}>Actions</span></th></tr></thead>
      <tbody>{q.data.channels.map(ch => <tr key={ch.id}>
        <td><input type="radio" name="default-channel" checked={ch.id === q.data.default_id} aria-label={`Make ${channelName(ch)} the default`} onChange={() => void makeDefault(ch.id)} /></td>
        <td>{channelName(ch)}{ch.kind === "ntfy" && ch.settings.topic && <div className={s.sm}>{ch.settings.server}/{ch.settings.topic}</div>}</td>
        <td>{KIND_NAMES[ch.kind]}</td>
        <td><LastTest ch={ch} fresh={fresh[ch.id]} /></td>
        <td><div className={s.acts}>
          <button type="button" className={s.btn} disabled={testing === ch.id} aria-label={`Send test to ${channelName(ch)}`} onClick={() => void test(ch)}>{testing === ch.id ? "Sending…" : "Send test"}</button>
          {!ch.builtin && <>
            <button type="button" className={s.btn} aria-label={`Edit ${ch.name}`} onClick={() => setPanel({ edit: ch })}>Edit</button>
            <button type="button" className={s.btn} aria-label={`Remove ${ch.name}`} onClick={() => setRemoving(ch)}>Remove</button>
          </>}
        </div></td>
      </tr>)}</tbody>
    </table></div>}
    {panel && <Drawer title={panel.edit ? `Edit ${panel.edit.name}` : "Add a channel"} onClose={() => setPanel(null)}>
      <ChannelForm channel={panel.edit} onDone={() => { setPanel(null); void refresh(); }} />
    </Drawer>}
    {removing && <RemoveChannel channel={removing} onClose={() => setRemoving(null)} onRemoved={() => void refresh()} focusAfter={heading} />}
  </section>;
}
