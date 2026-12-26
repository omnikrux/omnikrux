/** Fields the cluster fills in: two objects always differ in them, so they are left out of a comparison. */
const METADATA = /^ {2}(managedFields|uid|resourceVersion|generation|creationTimestamp):/;
const NOTES = /^ {4}(kubectl\.kubernetes\.io\/last-applied-configuration|deployment\.kubernetes\.io\/revision):/;

/**
 * The object's YAML without those fields. It reads the server's own dump only (block style, two
 * spaces, lists at their key's indent), so a key's value is every following line that is blank,
 * deeper, or a list item at the key's own indent.
 */
export function leaveOut(yaml: string): string {
  const out: string[] = [];
  let top = "";
  let meta = "";
  let skip = -1;
  for (const line of yaml.split("\n")) {
    const indent = line.length - line.trimStart().length;
    if (skip >= 0) {
      if (line.trim() === "" || indent > skip || (indent === skip && line.startsWith("- ", indent))) continue;
      skip = -1;
    }
    if (indent === 0 && !line.startsWith("-") && line !== "") top = line.split(":")[0];
    if (top === "metadata" && indent === 2 && !line.startsWith("- ", 2)) meta = line.trim().split(":")[0];
    if (/^status:/.test(line) || (top === "metadata" && (METADATA.test(line) || (meta === "annotations" && NOTES.test(line))))) {
      skip = indent;
      continue;
    }
    out.push(line);
  }
  // Annotations that held only the dropped one would otherwise differ from an object with none.
  return `${out.join("\n").replace(/^ {2}annotations:\n(?! {4}| {2}- )/m, "").trimEnd()}\n`;
}
