"use client";

import { useId, type ComponentProps } from "react";
import { Search, X } from "lucide-react";

type InputProps = ComponentProps<"input"> & { label?: string };

export function Input({ label, id, className = "", ...props }: InputProps) {
  const fallback = useId();
  const inputId = id ?? fallback;
  return (
    <>
      {label && <label className="mb-1.5 block text-sm font-medium" htmlFor={inputId}>{label}</label>}
      <input
        {...props}
        id={inputId}
        className={`h-10 w-full rounded-lg border border-border-strong bg-surface px-3 text-sm text-foreground placeholder:text-muted disabled:opacity-50 aria-invalid:border-danger ${className}`}
      />
    </>
  );
}

type SearchInputProps = Omit<InputProps, "type"> & { onClear?: () => void };

export function SearchInput({
  label = "Search", onClear, className = "", ...props
}: SearchInputProps) {
  return (
    <div className="relative flex items-center">
      <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-3 text-muted" />
      <Input
        type="search"
        aria-label={label}
        {...props}
        className={`pl-9 pr-10 ${onClear ? "[&::-webkit-search-cancel-button]:hidden" : ""} ${className}`}
      />
      {onClear && props.value !== "" && (
        <button
          type="button"
          aria-label="Clear search"
          disabled={props.disabled || props.readOnly}
          className="absolute right-1 rounded-md p-2 text-secondary hover:bg-surface-muted"
          onClick={onClear}
        >
          <X size={16} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}
