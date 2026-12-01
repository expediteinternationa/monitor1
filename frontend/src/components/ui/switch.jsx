export function Switch({ checked, onCheckedChange, className = "", ...props }) {
  return <button type="button" role="switch" aria-checked={Boolean(checked)} onClick={() => onCheckedChange?.(!checked)} className={`relative h-6 w-11 rounded-full transition-colors ${checked ? "bg-primary" : "bg-input"} ${className}`} {...props}><span className={`block h-5 w-5 translate-y-0.5 rounded-full bg-background shadow transition-transform ${checked ? "translate-x-5" : "translate-x-0.5"}`} /></button>;
}
