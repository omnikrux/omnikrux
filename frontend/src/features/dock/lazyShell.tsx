import { Component, Suspense, lazy, type ComponentProps, type ReactNode } from "react";
import s from "./Dock.module.css";

export const TERMINAL_UNAVAILABLE = "Couldn't load the terminal. Reload the page.";

// The terminal is most of the page's code; it loads with the first shell, not with the page.
const loadShellPane = () => import("../shell/ShellPane");
const ShellPane = lazy(() => loadShellPane().then((m) => ({ default: m.ShellPane })));
// The log pane and the container question are also only needed once someone opens logs or a shell.
const LogPane = lazy(() => import("../logs/LogPane").then((m) => ({ default: m.LogPane })));
const ShellContainerDialog = lazy(() => import("./ShellContainerDialog").then((m) => ({ default: m.ShellContainerDialog })));

/**
 * Loads the terminal's code before something is made for it (a node-shell pod, a debug
 * container), so a failed load stops at the confirm instead of leaving that behind unused.
 */
export async function prefetchShellPane(): Promise<void> {
  try {
    await loadShellPane();
  } catch {
    throw new Error(TERMINAL_UNAVAILABLE);
  }
}

/** A failed load (most likely an old page after an upgrade) stays in its pane, in plain words. */
class TerminalBoundary extends Component<{ children: ReactNode; words?: string }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) return <p className={s.hint} role="alert">{this.props.words ?? TERMINAL_UNAVAILABLE}</p>;
    return this.props.children;
  }
}

/** The shell pane, loaded on first use. */
export function LazyShellPane(props: ComponentProps<typeof ShellPane>) {
  return (
    <TerminalBoundary>
      <Suspense fallback={<p className={s.hint} role="status">Loading the terminal…</p>}>
        <ShellPane {...props} />
      </Suspense>
    </TerminalBoundary>
  );
}

/** The log pane, loaded on first use. */
export function LazyLogPane(props: ComponentProps<typeof LogPane>) {
  return (
    <TerminalBoundary words="Couldn't load the logs. Reload the page.">
      <Suspense fallback={<p className={s.hint} role="status">Loading the logs…</p>}>
        <LogPane {...props} />
      </Suspense>
    </TerminalBoundary>
  );
}

/** The question about which container to open, loaded on first use; nothing shows while it loads. */
export function LazyShellContainerDialog(props: ComponentProps<typeof ShellContainerDialog>) {
  return (
    <TerminalBoundary words={TERMINAL_UNAVAILABLE}>
      <Suspense fallback={null}>
        <ShellContainerDialog {...props} />
      </Suspense>
    </TerminalBoundary>
  );
}
