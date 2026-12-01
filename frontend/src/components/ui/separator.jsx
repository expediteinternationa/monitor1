export function Separator({ orientation = "horizontal", decorative = true, className = "", ...props }) {
  return <div role={decorative ? "none" : "separator"} aria-orientation={decorative ? undefined : orientation} className={`${orientation === "horizontal" ? "h-px w-full" : "h-full w-px"} shrink-0 bg-border ${className}`} {...props} />;
}
