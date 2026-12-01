import { useState } from "react";
export function Avatar({ className = "", children, ...props }) { return <span className={`relative flex h-10 w-10 shrink-0 overflow-hidden rounded-full ${className}`} {...props}>{children}</span>; }
export function AvatarImage({ src, alt = "", className = "", ...props }) { const [failed, setFailed] = useState(false); return !failed && src ? <img src={src} alt={alt} onError={() => setFailed(true)} className={`aspect-square h-full w-full object-cover ${className}`} {...props} /> : null; }
export function AvatarFallback({ className = "", ...props }) { return <span className={`flex h-full w-full items-center justify-center rounded-full bg-muted ${className}`} {...props} />; }
