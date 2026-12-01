import { cn } from "../../lib/utlis";
export function Alert({ className, variant = "default", ...props }) { return <div role="alert" className={cn("relative w-full rounded-lg border p-4", variant === "destructive" ? "border-destructive/50 text-destructive dark:border-destructive [&>svg]:text-destructive" : "bg-card text-card-foreground", className)} {...props} />; }
export const AlertTitle = ({ className = "", ...props }) => <h5 className={`mb-1 font-medium leading-none tracking-tight ${className}`} {...props} />;
export const AlertDescription = ({ className = "", ...props }) => <div className={`text-sm [&_p]:leading-relaxed ${className}`} {...props} />;
