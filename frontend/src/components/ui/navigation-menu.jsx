export const NavigationMenu = ({ className = "", ...props }) => <nav className={`relative z-10 flex max-w-max flex-1 items-center justify-center ${className}`} {...props} />;
export const NavigationMenuList = ({ className = "", ...props }) => <ul className={`group flex flex-1 list-none items-center justify-center space-x-1 ${className}`} {...props} />;
export const NavigationMenuItem = (props) => <li {...props} />;
export const NavigationMenuTrigger = ({ className = "", ...props }) => <button className={`group inline-flex h-10 items-center justify-center rounded-md bg-background px-4 py-2 text-sm font-medium hover:bg-accent ${className}`} {...props} />;
export const NavigationMenuContent = ({ className = "", ...props }) => <div className={`absolute left-0 top-full w-full rounded-md border bg-popover p-4 text-popover-foreground shadow-md md:w-auto ${className}`} {...props} />;
export const NavigationMenuLink = ({ className = "", ...props }) => <a className={`block select-none rounded-md p-3 leading-none no-underline outline-none transition-colors hover:bg-accent ${className}`} {...props} />;
export const NavigationMenuViewport = ({ className = "", ...props }) => <div className={`absolute left-0 top-full flex justify-center ${className}`} {...props} />;
export const NavigationMenuIndicator = ({ className = "", ...props }) => <div className={`top-full z-[1] flex h-1.5 items-end justify-center overflow-hidden ${className}`} {...props} />;
