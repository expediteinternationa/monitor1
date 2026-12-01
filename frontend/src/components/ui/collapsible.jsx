export const Collapsible = ({ open, defaultOpen, onOpenChange, children, ...props }) => <details open={open ?? defaultOpen} onToggle={(event) => onOpenChange?.(event.currentTarget.open)} {...props}>{children}</details>;
export const CollapsibleTrigger = ({ asChild, children, ...props }) => asChild ? children : <summary {...props}>{children}</summary>;
export const CollapsibleContent = ({ children, ...props }) => <div {...props}>{children}</div>;
