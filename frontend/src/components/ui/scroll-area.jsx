export function ScrollArea({ className = "", children, ...props }) { return <div className={`overflow-auto ${className}`} {...props}>{children}</div>; }
export const ScrollBar = ({ orientation = "vertical", className = "", ...props }) => <div aria-hidden="true" className={`${orientation === "vertical" ? "w-2" : "h-2"} ${className}`} {...props} />;
