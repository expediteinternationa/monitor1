export function RadioGroup({ value, onValueChange, name, className = "", children, ...props }) {
  return <div role="radiogroup" className={className} {...props}>{children}</div>;
}
export function RadioGroupItem({ value, selected, onValueChange, name, className = "", ...props }) {
  return <input type="radio" name={name} value={value} checked={selected} onChange={() => onValueChange?.(value)} className={`h-4 w-4 accent-primary ${className}`} {...props} />;
}
