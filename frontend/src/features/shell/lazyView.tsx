import { Component, Suspense, type ReactNode } from "react";
import s from "../dock/Dock.module.css";

export class ViewBoundary extends Component<{ label: string; children: ReactNode; /** An overlay: nothing shows while it loads, and a failure says so in `className` with a button to dismiss it. */ overlay?: { className: string; onClose: () => void } }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    const { label, children, overlay } = this.props;
    if (this.state.failed) {
      const text = `Couldn't load ${label}. Reload the page.`;
      return overlay
        ? <p className={overlay.className} role="alert">{text} <button type="button" onClick={overlay.onClose}>Dismiss</button></p>
        : <p className={s.hint} role="alert">{text}</p>;
    }
    return <Suspense fallback={overlay ? null : <p className={s.hint} role="status">Loading {label}…</p>}>{children}</Suspense>;
  }
}
