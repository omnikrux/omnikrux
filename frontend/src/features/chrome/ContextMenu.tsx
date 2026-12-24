import { Fragment, useEffect, useId, useLayoutEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import s from "./ContextMenu.module.css";

export interface MenuAnchor {
  trigger: HTMLElement;
  x: number;
  y: number;
  /** Open above the trigger, and line the menu's right edge up with the trigger's (menus at the bottom or right of a page). */
  above?: boolean;
  end?: boolean;
}

export interface MenuItem {
  id: string;
  label: string;
  onSelect(): void;
  disabled?: boolean;
  divider?: boolean;
  restoreFocus?: boolean;
  danger?: boolean;
  /** A group name shown above this item (sentence case). */
  heading?: string;
  /** The key that does the same, shown faint at the right. */
  keys?: string;
  /** A line shown above this item, right under the group's heading: why the items are off. */
  note?: string;
  /** The id of the item whose note says why this one is off. */
  describedBy?: string;
  /** A small icon before the label. */
  icon?: ReactNode;
  /** A smaller second line under the label. */
  detail?: string;
  /** Makes the item a choice: ticked or not (a radio when `radio`). */
  checked?: boolean;
  radio?: boolean;
}

const OPEN_TOGGLE = '[aria-haspopup="menu"][aria-expanded="true"]';

export function menuAnchor(trigger: HTMLElement, point?: { clientX: number; clientY: number }, place?: { above?: boolean; end?: boolean }): MenuAnchor {
  const bounds = trigger.getBoundingClientRect();
  return { trigger, x: point?.clientX ?? bounds.left, y: point?.clientY ?? bounds.bottom, ...place };
}

export function isMenuKey(e: KeyboardEvent): boolean {
  return e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey);
}

export function ContextMenu({ anchor, label, items, onClose, returnTo, roomy }: {
  anchor: MenuAnchor;
  label: string;
  items: readonly MenuItem[];
  onClose(): void;
  /** The larger look (290px wide, 14.5px text) for menus that carry icons and second lines. */
  roomy?: boolean;
  /** Where the keyboard goes when the menu closes by Esc or a choice; the trigger otherwise. */
  returnTo?(): void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const uid = useId();
  const close = (restore: boolean) => {
    onClose();
    if (!restore) return;
    if (returnTo) returnTo();
    else if (anchor.trigger.isConnected) anchor.trigger.focus({ preventScroll: true });
  };

  const closeRef = useRef(close);
  closeRef.current = close;
  // True from the press on the trigger to its release: the press blurs the menu, which must not close it
  // before the click gets to toggle it.
  const pressing = useRef(false);

  useLayoutEffect(() => {
    const menu = ref.current!;
    // Beside the pointer (4px below and right of it); at an edge the menu flips to the other side of it.
    const at = (a: number, size: number, max: number) => Math.max(8, a + 12 + size > max ? a - 4 - size : a + 4);
    let left = at(anchor.x, menu.offsetWidth, window.innerWidth);
    let top = at(anchor.y, menu.offsetHeight, window.innerHeight);
    // Placed against its button: above it (never over it) and/or ending at its right edge, kept inside the window.
    const box = anchor.trigger.getBoundingClientRect();
    if (anchor.end) left = Math.max(8, Math.min(box.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8));
    if (anchor.above) top = Math.max(8, box.top - 6 - menu.offsetHeight);
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
    // With every item off, the menu itself takes focus so Esc still works.
    (menu.querySelector<HTMLButtonElement>("button:not(:disabled)") ?? menu).focus({ preventScroll: true });
  }, [anchor]);

  useEffect(() => {
    // The button of this menu: the one showing it open, or the anchor itself when it has aria-haspopup.
    const toggleOf = (target: EventTarget | null) => {
      if (!(target instanceof Element)) return null;
      return target.closest(OPEN_TOGGLE) ?? (anchor.trigger.hasAttribute("aria-haspopup") && anchor.trigger.contains(target) ? anchor.trigger : null);
    };
    const outside = (e: PointerEvent) => {
      if (!(e.target instanceof Node) || ref.current?.contains(e.target)) return;
      // The trigger toggles the menu itself: closing here would let its click reopen it.
      // (A tab is no toggle: pressing it selects it, so it closes the menu as before.)
      // Any open menu button counts, not only the anchor: a key can open the menu from a row whose "⋯" shows it open.
      const toggle = toggleOf(e.target);
      if (toggle && toggle.getAttribute("role") !== "tab" && e.button === 0) pressing.current = true;
      else onClose();
    };
    const released = (e: Event) => {
      // Pressed on the button but let go elsewhere: no click comes to toggle it, so close here.
      const toggle = toggleOf(e.target);
      if (pressing.current && e.type === "pointerup" && !toggle && !ref.current?.contains(e.target as Node)) onClose();
      pressing.current = false;
    };
    window.addEventListener("pointerup", released, true);
    window.addEventListener("pointercancel", released, true);
    window.addEventListener("pointerdown", outside, true);
    // The menu sits where it opened, so a scroll elsewhere or a resize would leave it floating: close it.
    const moved = (e: Event) => {
      if (e.target instanceof Node && e.target.contains(anchor.trigger)) closeRef.current(!!ref.current?.contains(document.activeElement));
    };
    const resized = () => closeRef.current(!!ref.current?.contains(document.activeElement));
    window.addEventListener("scroll", moved, true);
    window.addEventListener("resize", resized);
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", moved, true);
      window.removeEventListener("resize", resized);
      window.removeEventListener("pointerup", released, true);
      window.removeEventListener("pointercancel", released, true);
    };
  }, [onClose, anchor]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    e.stopPropagation();
    if (e.key === "Escape") {
      e.preventDefault();
      close(true);
      return;
    }
    if (e.key === "Tab") {
      close(true);
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const options = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"));
    if (!options.length) return;
    const at = options.indexOf(document.activeElement as HTMLButtonElement);
    const last = options.length - 1;
    const next = e.key === "Home" ? 0 : e.key === "End" ? last
      : e.key === "ArrowDown" ? (at + 1) % options.length
      : at <= 0 ? last : at - 1;
    options[next].focus();
  };

  return createPortal(
    <div ref={ref} role="menu" aria-label={label} tabIndex={-1} className={s.menu} data-roomy={roomy || undefined} onKeyDown={onKeyDown}
      onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); }}
      onBlur={(e) => { if (!pressing.current && !e.currentTarget.contains(e.relatedTarget)) onClose(); }}>
      {items.map((item) => (
        <Fragment key={item.id}>
          {item.heading && <div className={s.heading} data-divider={item.divider || undefined}>{item.heading}</div>}
          {item.note && <div id={`${uid}-${item.id}`} className={s.note} data-divider={item.divider || undefined}>{item.note}</div>}
          <button role={item.checked === undefined ? "menuitem" : item.radio ? "menuitemradio" : "menuitemcheckbox"} aria-checked={item.checked} type="button" disabled={item.disabled}
            aria-describedby={item.describedBy ? `${uid}-${item.describedBy}` : undefined}
            data-divider={item.divider || undefined} data-danger={item.danger || undefined}
            onClick={() => { close(item.restoreFocus !== false); item.onSelect(); }}>
            {item.icon && <span className={s.icon} aria-hidden="true">{item.icon}</span>}
            {item.detail ? <span className={s.text}>{item.label}<small>{item.detail}</small></span> : item.icon ? <span className={s.text}>{item.label}</span> : item.label}
            {item.checked && <span className={s.tick} aria-hidden="true">✓</span>}
            {item.keys && <span className={s.keys} aria-hidden="true">{item.keys}</span>}
          </button>
        </Fragment>
      ))}
    </div>,
    document.body,
  );
}
