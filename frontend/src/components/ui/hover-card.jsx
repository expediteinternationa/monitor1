import { createContext, useContext, useState } from "react";
const HoverContext = createContext(false);
export function HoverCard({ children, openDelay = 200, closeDelay = 100 }) { const [open, setOpen] = useState(false); return <HoverContext.Provider value={open}><span className="group relative inline-flex" onMouseEnter={() => window.setTimeout(() => setOpen(true), openDelay)} onMouseLeave={() => window.setTimeout(() => setOpen(false), closeDelay)}>{children}</span></HoverContext.Provider>; }
export const HoverCardTrigger = ({ children, ...props }) => <span {...props}>{children}</span>;
export function HoverCardContent({ children, className = "", ...props }) { const open = useContext(HoverContext); return open ? <div className={`absolute left-0 top-full z-50 mt-2 w-64 rounded-md border bg-popover p-4 text-popover-foreground shadow-md ${className}`} {...props}>{children}</div> : null; }
