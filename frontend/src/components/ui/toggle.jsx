export function Toggle({ pressed, onPressedChange, className = "", children, ...props }) {
  return <button type="button" aria-pressed={Boolean(pressed)} onClick={() => onPressedChange?.(!pressed)} className={`inline-flex items-center justify-center rounded-md px-3 py-2 text-sm transition-colors hover:bg-accent hover:text-accent-foreground ${pressed ? "bg-accent text-accent-foreground" : ""} ${className}`} {...props}>{children}</button>;
}
