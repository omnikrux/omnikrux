const P = {
  plus: "M12 5v14M5 12h14", search: "M11 4a7 7 0 100 14 7 7 0 000-14zM21 21l-5-5", star: "M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 17l-5.2 2.7 1-5.9L3.5 9.7l5.9-.8z",
  more: "M6 12h.01M12 12h.01M18 12h.01", list: "M4 6h16M4 12h16M4 18h16", x: "M6 6l12 12M18 6L6 18", up: "M12 19V6M6 11l6-6 6 6", stop: "M7 7h10v10H7z",
  clip: "M20 11l-8.5 8.5a5 5 0 01-7-7L13 4a3.3 3.3 0 014.7 4.7L9.2 17.2a1.7 1.7 0 01-2.4-2.4L14 7.6", copy: "M9 9h10v10H9zM5 15V5h10",
  edit: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4", retry: "M4 12a8 8 0 0114-5l2 2M20 4v5h-5M20 12a8 8 0 01-14 5l-2-2M4 20v-5h5", fork: "M7 4v6a4 4 0 004 4h2a4 4 0 014 4M7 4a1.5 1.5 0 100 .01M17 18a1.5 1.5 0 100 .01",
  down: "M6 9l6 6 6-6", check: "M5 12.5l4.5 4.5L19 7.5", eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9.5a2.5 2.5 0 100 5 2.5 2.5 0 000-5z", chat: "M5 5.5h14a1.5 1.5 0 011.5 1.5v8.5A1.5 1.5 0 0119 17h-7l-4.5 3.5V17H5a1.5 1.5 0 01-1.5-1.5V7A1.5 1.5 0 015 5.5z",
  apps: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z", end: "M12 5v14M6 13l6 6 6-6", right: "M9 6l6 6-6 6", text: "M6 3h9l4 4v14H6zM9 12h7M9 16h7",
} as const;
export type IcName = keyof typeof P;
export const Ic = ({ n, size = 18, fill = false }: { n: IcName; size?: number; fill?: boolean }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={fill ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={P[n]} /></svg>
);
