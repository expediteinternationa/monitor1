import { createContext, useContext } from "react";
const FormContext = createContext({});
export const Form = ({ children, ...props }) => <FormContext.Provider value={{}}><form {...props}>{children}</form></FormContext.Provider>;
export const FormField = ({ name, render, children }) => <FormContext.Provider value={{ name }}>{render ? render({ field: { name } }) : children}</FormContext.Provider>;
export const FormItem = ({ className = "", ...props }) => <div className={`space-y-2 ${className}`} {...props} />;
export const FormLabel = ({ className = "", ...props }) => <label className={`text-sm font-medium ${className}`} {...props} />;
export const FormControl = ({ children }) => children;
export const FormDescription = ({ className = "", ...props }) => <p className={`text-sm text-muted-foreground ${className}`} {...props} />;
export function FormMessage({ children, className = "", ...props }) { const { error } = useContext(FormContext); const message = error?.message || children; return message ? <p role="alert" className={`text-sm font-medium text-destructive ${className}`} {...props}>{message}</p> : null; }
