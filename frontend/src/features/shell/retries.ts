/** What an app's screens do when the shell's Try again forgets a failed load (a failed page chunk is loaded afresh only then). */
const resets = new Set<() => void>();
export const onRetryLoad = (reset: () => void) => { resets.add(reset); };
export const runRetryLoads = () => resets.forEach((reset) => reset());
