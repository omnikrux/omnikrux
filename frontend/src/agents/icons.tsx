import type { ReactNode } from "react";

const I = ({ children }: { children: ReactNode }) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
);
export const SplitRight = () => <I><rect x="2" y="3" width="12" height="10" rx="1.5" /><path d="M8 3v10" /></I>;
export const SplitDown = () => <I><rect x="2" y="3" width="12" height="10" rx="1.5" /><path d="M2 8h12" /></I>;
export const Find = () => <I><circle cx="7" cy="7" r="4" /><path d="M10 10l3.5 3.5" /></I>;
export const TextSize = () => <I><path d="M2 13l3-9 3 9M3 10h4" /><path d="M10 13l2-5 2 5M10.8 11.5h2.4" /></I>;
export const Keys = () => <I><rect x="1.5" y="4" width="13" height="8" rx="1.5" /><path d="M4 7h.01M7 7h.01M10 7h.01M12 7h.01M5 10h6" /></I>;
export const Window = () => <I><rect x="2" y="3" width="12" height="10" rx="1.5" /><path d="M2 6h12" /></I>;
export const Plus = () => <I><path d="M8 3v10M3 8h10" /></I>;
export const Caret = () => <I><path d="M4.5 6.5L8 10l3.5-3.5" /></I>;
export const Dots = () => <I><path d="M3.5 8h.01M8 8h.01M12.5 8h.01" /></I>;
