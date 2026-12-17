import type { ComponentProps } from "react";

const variants = {
  neutral: "bg-surface-muted text-secondary",
  accent: "bg-accent-soft text-accent",
  success: "bg-success/10 text-success",
  warning: "bg-warning/10 text-warning",
  danger: "bg-danger/10 text-danger",
};

type BadgeProps = ComponentProps<"span"> & { variant?: keyof typeof variants };

export function Badge({ variant = "neutral", className = "", ...props }: BadgeProps) {
  return (
    <span
      {...props}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium ${variants[variant]} ${className}`}
    />
  );
}
