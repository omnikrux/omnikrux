import { useContext } from "react";
import { SignedIn, SignedInGrants } from "../../api/session";
import { canDoSomewhere } from "../../api/useCan";
import { barFor, capsOf, type KeyboardZone } from "./shortcuts";
import k from "./key.module.css";
import s from "./ShortcutBar.module.css";

export function Keys({ keys }: { keys: readonly string[] }) {
  return (
    <>
      {keys.map((key) => (
        <span key={key} className={k.k}>{key}</span>
      ))}
    </>
  );
}

/**
 * The key strip along the bottom and the "?" sheet, both for the kind on screen: `s` reads "shell"
 * on pods and "scale" on deployments, as the registry says.
 */
export function ShortcutBar({ kind, zone = "table", onOpen }: { kind?: string; zone?: KeyboardZone; onOpen: () => void }) {
  const user = useContext(SignedIn);
  const grants = useContext(SignedInGrants);
  const readOnly = user !== null && !canDoSomewhere(grants, "kubernetes", "operator");
  return (
    <nav className={s.keys} aria-label={`Keyboard shortcuts: ${zone}`} data-page-keys>
      <ul className={s.strip}>
        {barFor(kind, zone, undefined, readOnly).map((x) => (
          <li key={x.id} className={s.item}>
            <Keys keys={x.keys} /> {x.text}
          </li>
        ))}
      </ul>
      {/* Outside the scrolling strip, so it stays reachable when the keys overflow. */}
      <button type="button" className={s.more} aria-haspopup="dialog" onClick={onOpen}>
        <span className={k.k}>{capsOf("help")[0]}</span> all shortcuts
      </button>
    </nav>
  );
}
