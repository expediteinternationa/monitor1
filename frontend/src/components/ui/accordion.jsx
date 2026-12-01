export const Accordion = ({ type = "single", collapsible, children, className = "", ...props }) => <div data-type={type} data-collapsible={collapsible || undefined} className={className} {...props}>{children}</div>;
export const AccordionItem = ({ className = "", ...props }) => <details className={`border-b ${className}`} {...props} />;
export const AccordionTrigger = ({ className = "", ...props }) => <summary className={`flex flex-1 cursor-pointer items-center justify-between py-4 font-medium ${className}`} {...props} />;
export const AccordionContent = ({ className = "", ...props }) => <div className={`pb-4 pt-0 ${className}`} {...props} />;
