import { createContext, useContext, useEffect, useState } from "react";
import { createPortal } from "react-dom";
const DialogContext = createContext(null);
export function Dialog({ open: controlled, defaultOpen = false, onOpenChange, children }) {
  const [uncontrolled, setUncontrolled] = useState(defaultOpen);
  const open = controlled ?? uncontrolled;
  const setOpen = (next) => { setUncontrolled(next); onOpenChange?.(next); };
  return <DialogContext.Provider value={{ open, setOpen }}>{children}</DialogContext.Provider>;
}
export function DialogTrigger({ asChild, children, ...props }) { const context = useContext(DialogContext); if (asChild && children) return <span onClick={() => context?.setOpen(true)}>{children}</span>; return <button type="button" onClick={() => context?.setOpen(true)} {...props}>{children}</button>; }
export const DialogPortal = ({ children }) => children;
export function DialogOverlay({ className = "", ...props }) { return <div className={`fixed inset-0 z-50 bg-black/70 backdrop-blur-sm ${className}`} {...props} />; }
export function DialogContent({ className = "", children, ...props }) {
  const context = useContext(DialogContext);
  useEffect(() => { if (!context?.open) return undefined; const onKey = (event) => { if (event.key === "Escape") context.setOpen(false); }; window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey); }, [context]);
  if (!context?.open) return null;
  const content = <div className="fixed inset-0 z-50 flex items-center justify-center p-4" onMouseDown={(event) => { if (event.target === event.currentTarget) context.setOpen(false); }}><div role="dialog" aria-modal="true" className={`relative z-50 grid w-full max-w-lg gap-4 rounded-lg border bg-background p-6 text-foreground shadow-lg ${className}`} {...props}>{children}<button type="button" aria-label="Close dialog" onClick={() => context.setOpen(false)} className="absolute right-4 top-4 rounded-sm text-muted-foreground hover:text-foreground">×</button></div></div>;
  return createPortal(content, document.body);
}
export const DialogHeader = ({ className = "", ...props }) => <div className={`flex flex-col space-y-1.5 text-center sm:text-left ${className}`} {...props} />;
export const DialogFooter = ({ className = "", ...props }) => <div className={`flex flex-col-reverse sm:flex-row sm:justify-end sm:space-x-2 ${className}`} {...props} />;
export const DialogTitle = ({ className = "", ...props }) => <h2 className={`text-lg font-semibold leading-none tracking-tight ${className}`} {...props} />;
export const DialogDescription = ({ className = "", ...props }) => <p className={`text-sm text-muted-foreground ${className}`} {...props} />;
export function DialogClose({ children, ...props }) { const context = useContext(DialogContext); return <button type="button" onClick={() => context?.setOpen(false)} {...props}>{children}</button>; }
