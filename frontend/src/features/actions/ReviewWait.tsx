/** What the person reads while the cluster checks a change: the check takes several seconds. */
export function ReviewWait({ className }: { className?: string }) {
  return <p className={className} role="status">Checking the change against the cluster. This can take several seconds.</p>;
}
