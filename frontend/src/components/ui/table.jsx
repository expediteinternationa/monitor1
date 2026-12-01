export const Table = (props) => <div className="relative w-full overflow-auto"><table className="w-full caption-bottom text-sm" {...props} /></div>;
export const TableHeader = (props) => <thead className="[&_tr]:border-b" {...props} />;
export const TableBody = (props) => <tbody className="[&_tr:last-child]:border-0" {...props} />;
export const TableFooter = (props) => <tfoot className="border-t bg-muted/50 font-medium [&>tr]:last:border-b-0" {...props} />;
export const TableRow = ({ className = "", ...props }) => <tr className={`border-b transition-colors hover:bg-muted/50 data-[state=selected]:bg-muted ${className}`} {...props} />;
export const TableHead = ({ className = "", ...props }) => <th className={`h-10 px-2 text-left align-middle font-medium text-muted-foreground [&:has([role=checkbox])]:pr-0 ${className}`} {...props} />;
export const TableCell = ({ className = "", ...props }) => <td className={`p-2 align-middle [&:has([role=checkbox])]:pr-0 ${className}`} {...props} />;
export const TableCaption = ({ className = "", ...props }) => <caption className={`mt-4 text-sm text-muted-foreground ${className}`} {...props} />;
