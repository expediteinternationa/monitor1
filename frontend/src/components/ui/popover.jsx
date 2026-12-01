import { createContext, useContext, useState } from "react";
const PopoverContext = createContext(null);
export function Popover({ open: controlled, onOpenChange, children }) { const [local, setLocal] = useState(false); const open = controlled ?? local; const setOpen = (next) => { setLocal(next); onOpenChange?.(next); }; return <PopoverContext.Provider value={{ open, setOpen }}><span className="relative inline-flex">{children}</span></PopoverContext.Provider>; }
export function PopoverTrigger({ children, asChild, ...props }) { const context = useContext(PopoverContext); return asChild ? <span onClick={() => context?.setOpen(!context.open)}>{children}</span> : <button type="button" onClick={() => context?.setOpen(!context.open)} {...props}>{children}</button>; }
export function PopoverContent({ children, className = "", ...props }) { const context = useContext(PopoverContext); return context?.open ? <div role="dialog" className={`absolute left-0 top-full z-50 mt-2 w-72 rounded-md border bg-popover p-4 text-popover-foreground shadow-md ${className}`} {...props}>{children}</div> : null; }
export const PopoverAnchor = ({ children, ...props }) => <span {...props}>{children}</span>;
