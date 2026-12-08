import { useState } from "react";
import { CopyButton } from "../../features/inspector/CopyButton";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

const SHOWN = 50;
const isBranch = (v: unknown): v is object => typeof v === "object" && v !== null && Object.keys(v).length > 0;
const leaf = (v: unknown) => (v === null || v === undefined || v === "" || typeof v === "object" ? "none" : String(v));

/** One key of the document. A branch renders its children only while open, so long documents stay fast. */
function Node({ name, value, depth }: { name: string; value: unknown; depth: number }) {
  const [open, setOpen] = useState(depth < 1 && isBranch(value) && Object.keys(value).length <= 8);
  if (!isBranch(value)) {
    const text = leaf(value);
    return (
      <li className={styles.prop}>
        <span className={styles.key}>{name}</span>
        <span className={text === "none" ? styles.none : styles.val}>{text}</span>
        {text !== "none" && <CopyButton text={text} className={styles.copy} />}
      </li>
    );
  }
  const count = Object.keys(value).length;
  return (
    <li className={styles.branch}>
      <div className={styles.prop}>
        <button type="button" className={styles.fold} aria-expanded={open} onClick={() => setOpen(o => !o)}>{name}</button>
        <span className={styles.none}>{Array.isArray(value) ? `${count} in a list` : `${count} inside`}</span>
        <CopyButton text={JSON.stringify(value, null, 2)} className={styles.copy} />
      </div>
      {open && <Children value={value} depth={depth + 1} />}
    </li>
  );
}

function Children({ value, depth }: { value: object; depth: number }) {
  const [all, setAll] = useState(false);
  const entries = Object.entries(value);
  return (
    <ul className={styles.props}>
      {(all ? entries : entries.slice(0, SHOWN)).map(([k, v]) => <Node key={k} name={k} value={v} depth={depth} />)}
      {!all && entries.length > SHOWN && <li><button type="button" className={`${base.btn} ${base.btnSm}`} onClick={() => setAll(true)}>Show all {entries.length.toLocaleString()}</button></li>}
    </ul>
  );
}

export default function Properties({ document }: { document: unknown }) {
  return (
    <>
      <CopyButton text={JSON.stringify(document, null, 2)} label="Copy all properties" className={`${base.btn} ${base.btnSm}`} />
      <div className={styles.doc}>{isBranch(document) ? <Children value={document} depth={0} /> : <p className={base.hint}>The cloud gave no properties for this resource.</p>}</div>
    </>
  );
}
