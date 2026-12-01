export const Breadcrumb = (props) => <nav aria-label="breadcrumb" {...props} />;
export const BreadcrumbList = ({ className = "", ...props }) => <ol className={`flex flex-wrap items-center gap-1.5 break-words text-sm text-muted-foreground sm:gap-2.5 ${className}`} {...props} />;
export const BreadcrumbItem = ({ className = "", ...props }) => <li className={`inline-flex items-center gap-1.5 ${className}`} {...props} />;
export const BreadcrumbLink = ({ className = "", ...props }) => <a className={`transition-colors hover:text-foreground ${className}`} {...props} />;
export const BreadcrumbPage = ({ className = "", ...props }) => <span aria-current="page" aria-disabled="true" className={`font-normal text-foreground ${className}`} {...props} />;
export const BreadcrumbSeparator = ({ children = "/", className = "", ...props }) => <li role="presentation" aria-hidden="true" className={className} {...props}>{children}</li>;
export const BreadcrumbEllipsis = ({ className = "", ...props }) => <span role="presentation" aria-hidden="true" className={`flex h-9 w-9 items-center justify-center ${className}`} {...props}>…</span>;
