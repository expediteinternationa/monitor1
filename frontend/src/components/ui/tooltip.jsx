export const TooltipProvider = ({ children }) => children;
export const Tooltip = ({ children }) => <span className="group relative inline-flex">{children}</span>;
export const TooltipTrigger = ({ children, ...props }) => <span tabIndex={0} {...props}>{children}</span>;
export function TooltipContent({ children, className = "", ...props }) { return <span role="tooltip" className={`pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 -translate-x-1/2 whitespace-nowrap rounded-md bg-popover px-3 py-1.5 text-xs text-popover-foreground opacity-0 shadow-md transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 ${className}`} {...props}>{children}</span>; }
