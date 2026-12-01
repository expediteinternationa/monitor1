export function DropdownMenu({ children }) { return <details className="group relative inline-block">{children}</details>; }
export const DropdownMenuTrigger = ({ children, ...props }) => <summary className="list-none" {...props}>{children}</summary>;
export const DropdownMenuContent = ({ align = "start", className = "", ...props }) => <div className={`absolute ${align === "end" ? "right-0" : "left-0"} top-full z-50 mt-1 hidden min-w-32 rounded-md border bg-popover p-1 text-popover-foreground shadow-md group-open:block ${className}`} {...props} />;
export const DropdownMenuItem = ({ inset, className = "", ...props }) => <button type="button" className={`flex w-full items-center rounded-sm px-2 py-1.5 text-sm hover:bg-accent ${inset ? "pl-8" : ""} ${className}`} {...props} />;
export const DropdownMenuCheckboxItem = ({ checked, children, ...props }) => <label className="flex items-center gap-2 px-2 py-1.5 text-sm"><input type="checkbox" checked={Boolean(checked)} readOnly />{children}</label>;
export const DropdownMenuRadioGroup = ({ children, ...props }) => <div role="group" {...props}>{children}</div>;
export const DropdownMenuRadioItem = ({ children, ...props }) => <label className="flex items-center gap-2 px-2 py-1.5 text-sm"><input type="radio" {...props} />{children}</label>;
export const DropdownMenuLabel = ({ inset, className = "", ...props }) => <div className={`px-2 py-1.5 text-sm font-semibold ${inset ? "pl-8" : ""} ${className}`} {...props} />;
export const DropdownMenuSeparator = (props) => <div role="separator" className="-mx-1 my-1 h-px bg-border" {...props} />;
export const DropdownMenuShortcut = ({ className = "", ...props }) => <span className={`ml-auto text-xs tracking-widest opacity-60 ${className}`} {...props} />;
export const DropdownMenuSub = ({ children }) => children;
export const DropdownMenuSubTrigger = ({ children, ...props }) => <button className="flex w-full items-center px-2 py-1.5 text-sm" {...props}>{children}</button>;
export const DropdownMenuSubContent = DropdownMenuContent;
export const DropdownMenuPortal = ({ children }) => children;
