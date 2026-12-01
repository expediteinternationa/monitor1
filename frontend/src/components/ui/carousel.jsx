import { useRef } from "react";
export function Carousel({ orientation = "horizontal", className = "", children, ...props }) { const ref = useRef(null); return <div className={`relative ${className}`} data-orientation={orientation} ref={ref} {...props}>{children}</div>; }
export const CarouselContent = ({ className = "", ...props }) => <div className={`flex overflow-x-auto scroll-smooth [&>*]:min-w-0 [&>*]:shrink-0 ${className}`} {...props} />;
export const CarouselItem = ({ className = "", ...props }) => <div role="group" aria-roledescription="slide" className={`basis-full ${className}`} {...props} />;
export const CarouselPrevious = ({ className = "", ...props }) => <button type="button" aria-label="Previous slide" className={`absolute left-2 top-1/2 z-10 -translate-y-1/2 rounded-full border bg-background p-2 ${className}`} {...props}>‹</button>;
export const CarouselNext = ({ className = "", ...props }) => <button type="button" aria-label="Next slide" className={`absolute right-2 top-1/2 z-10 -translate-y-1/2 rounded-full border bg-background p-2 ${className}`} {...props}>›</button>;
