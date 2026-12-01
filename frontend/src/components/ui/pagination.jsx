export const Pagination = ({ className = "", ...props }) => <nav role="navigation" aria-label="pagination" className={`mx-auto flex w-full justify-center ${className}`} {...props} />;
export const PaginationContent = ({ className = "", ...props }) => <ul className={`flex flex-row items-center gap-1 ${className}`} {...props} />;
export const PaginationItem = (props) => <li {...props} />;
export const PaginationLink = ({ isActive, className = "", ...props }) => <a aria-current={isActive ? "page" : undefined} className={`inline-flex h-9 min-w-9 items-center justify-center rounded-md px-3 text-sm hover:bg-accent ${isActive ? "border border-input bg-background" : ""} ${className}`} {...props} />;
export const PaginationPrevious = (props) => <PaginationLink aria-label="Go to previous page" {...props}>Previous</PaginationLink>;
export const PaginationNext = (props) => <PaginationLink aria-label="Go to next page" {...props}>Next</PaginationLink>;
export const PaginationEllipsis = ({ className = "", ...props }) => <span aria-hidden="true" className={`flex h-9 w-9 items-center justify-center ${className}`} {...props}>…</span>;
