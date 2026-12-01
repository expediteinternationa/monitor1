export function Checkbox({ checked, onCheckedChange, className = "", ...props }) {
  return <input type="checkbox" checked={Boolean(checked)} onChange={(event) => onCheckedChange?.(event.target.checked)} className={`h-4 w-4 rounded border-border accent-primary focus-visible:ring-2 focus-visible:ring-ring ${className}`} {...props} />;
}
