import { Fragment, useEffect, useId, useLayoutEffect, useRef, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import s from "./ContextMenu.module.css";

export interface MenuAnchor {
  trigger: HTMLElement;
  x: number;
  y: number;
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
}

export function menuAnchor(trigger: HTMLElement, point?: { clientX: number; clientY: number }): MenuAnchor {
  const bounds = trigger.getBoundingClientRect();
  return { trigger, x: point?.clientX ?? bounds.left, y: point?.clientY ?? bounds.bottom };
}

export function isMenuKey(e: KeyboardEvent): boolean {
  return e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey);
}

export function ContextMenu({ anchor, label, items, onClose, returnTo }: {
  anchor: MenuAnchor;
  label: string;
  items: readonly MenuItem[];
  onClose(): void;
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

  useLayoutEffect(() => {
    const menu = ref.current!;
    // Beside the pointer (4px below and right of it); at an edge the menu flips to the other side of it.
    const at = (a: number, size: number, max: number) => Math.max(8, a + 12 + size > max ? a - 4 - size : a + 4);
    const left = at(anchor.x, menu.offsetWidth, window.innerWidth);
    const top = at(anchor.y, menu.offsetHeight, window.innerHeight);
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
    // With every item off, the menu itself takes focus so Esc still works.
    (menu.querySelector<HTMLButtonElement>("button:not(:disabled)") ?? menu).focus({ preventScroll: true });
  }, [anchor]);

  useEffect(() => {
    const outside = (e: PointerEvent) => {
      // The trigger toggles the menu itself: closing here would let its click reopen it.
      if (e.target instanceof Node && !ref.current?.contains(e.target)
        && !(anchor.trigger.hasAttribute("aria-haspopup") && anchor.trigger.contains(e.target))) onClose();
    };
    window.addEventListener("pointerdown", outside, true);
    // The menu sits where it opened, so a scroll elsewhere or a resize would leave it floating: close it.
    const moved = (e: Event) => { if (e.target instanceof Node && e.target.contains(anchor.trigger)) onClose(); };
    window.addEventListener("scroll", moved, true);
    window.addEventListener("resize", onClose);
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", moved, true);
      window.removeEventListener("resize", onClose);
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
    <div ref={ref} role="menu" aria-label={label} tabIndex={-1} className={s.menu} onKeyDown={onKeyDown}
      onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); }}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) onClose(); }}>
      {items.map((item) => (
        <Fragment key={item.id}>
          {item.heading && <div className={s.heading} data-divider={item.divider || undefined}>{item.heading}</div>}
          {item.note && <div id={`${uid}-${item.id}`} className={s.note} data-divider={item.divider || undefined}>{item.note}</div>}
          <button role="menuitem" type="button" disabled={item.disabled}
            aria-describedby={item.describedBy ? `${uid}-${item.describedBy}` : undefined}
            data-divider={item.divider || undefined} data-danger={item.danger || undefined}
            onClick={() => { close(item.restoreFocus !== false); item.onSelect(); }}>
            {item.label}
            {item.keys && <span className={s.keys} aria-hidden="true">{item.keys}</span>}
          </button>
        </Fragment>
      ))}
    </div>,
    document.body,
  );
}
