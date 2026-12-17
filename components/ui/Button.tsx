import type { ComponentProps } from "react";
import { LoaderCircle } from "lucide-react";

const variants = {
  primary: "bg-accent text-white hover:bg-accent-hover dark:text-background",
  secondary: "bg-surface-muted text-foreground hover:bg-border",
  ghost: "text-secondary hover:bg-surface-muted hover:text-foreground",
  danger: "bg-danger text-white hover:brightness-95 dark:text-background",
  outline: "border border-border-strong bg-surface text-foreground hover:bg-surface-muted",
};

const sizes = {
  sm: "h-8 px-3 text-xs",
  md: "h-10 px-4 text-sm",
  lg: "h-12 px-5 text-base",
  icon: "size-10",
};

export type ButtonProps = ComponentProps<"button"> & {
  variant?: keyof typeof variants;
  size?: keyof typeof sizes;
  loading?: boolean;
};

export function Button({
  variant = "primary", size = "md", loading, disabled, type = "button",
  className = "", children, ...props
}: ButtonProps) {
  return (
    <button
      {...props}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading}
      className={`inline-flex shrink-0 items-center justify-center gap-2 rounded-lg font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${variants[variant]} ${sizes[size]} ${className}`}
    >
      {loading && <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />}
      {loading && size === "icon" ? <span className="sr-only">{children}</span> : children}
    </button>
  );
}
