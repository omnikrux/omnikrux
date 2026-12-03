const two = (n: number) => String(n).padStart(2, "0");

/** `HH:MM:SS` in the browser's time zone, from milliseconds since the epoch. */
export function clockText(ms: number): string {
  const d = new Date(ms);
  return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}
