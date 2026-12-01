export function Calendar({ mode = "single", selected, onSelect, className = "", ...props }) {
  const date = selected instanceof Date ? selected : selected ? new Date(selected) : undefined;
  return <input type="date" value={date && !Number.isNaN(date.valueOf()) ? date.toISOString().slice(0, 10) : ""} onChange={(event) => onSelect?.(event.target.value ? new Date(`${event.target.value}T00:00:00`) : undefined)} className={`rounded-md border border-input bg-background p-2 text-sm text-foreground ${className}`} aria-label={mode === "range" ? "Select date" : "Select date"} {...props} />;
}
