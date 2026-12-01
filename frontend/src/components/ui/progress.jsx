export function Progress({ value = 0, className = "", ...props }) {
  const percent = Math.max(0, Math.min(100, Number(value) || 0));
  return <div role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className={`relative h-2 w-full overflow-hidden rounded-full bg-secondary ${className}`} {...props}><div className="h-full bg-primary transition-all" style={{ width: `${percent}%` }} /></div>;
}
