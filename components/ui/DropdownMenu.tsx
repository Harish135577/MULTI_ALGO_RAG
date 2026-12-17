"use client";

import { Ellipsis } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "./Button";

export type MenuItem = {
  label: string;
  onSelect: () => void;
  variant?: "normal" | "danger";
};

export function DropdownMenu({
  items, label = "More actions",
}: { items: readonly MenuItem[]; label?: string }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const startAtEnd = useRef(false);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const list = menu.current;
    const initial = startAtEnd.current ? list?.lastElementChild : list?.firstElementChild;
    if (initial instanceof HTMLElement) initial.focus();

    function outside(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  return (
    <div
      ref={root}
      className="relative inline-flex"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          close();
        }
      }}
    >
      <Button
        ref={trigger}
        variant="ghost"
        size="icon"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        disabled={!items.length}
        onClick={() => {
          startAtEnd.current = false;
          setOpen(!open);
        }}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
          event.preventDefault();
          startAtEnd.current = event.key === "ArrowUp";
          setOpen(true);
        }}
      >
        <Ellipsis size={18} aria-hidden="true" />
      </Button>
      {open && (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={label}
          className="absolute right-0 top-full z-50 mt-1 min-w-44 rounded-lg border border-border bg-surface-elevated p-1 shadow-lg"
          onKeyDown={(event) => {
            const buttons = Array.from(event.currentTarget.querySelectorAll("button"));
            const current = buttons.findIndex((button) => button === event.target);
            const count = buttons.length;
            let next: number;
            switch (event.key) {
              case "ArrowDown": next = (current + 1) % count; break;
              case "ArrowUp": next = (current + count - 1) % count; break;
              case "Home": next = 0; break;
              case "End": next = count - 1; break;
              default: return;
            }
            event.preventDefault();
            buttons[next]?.focus();
          }}
        >
          {items.map((item) => (
            <button
              type="button"
              key={item.label}
              role="menuitem"
              tabIndex={-1}
              className={`block w-full rounded-md px-3 py-2 text-left text-sm hover:bg-surface-muted focus:bg-surface-muted ${item.variant === "danger" ? "text-danger" : "text-foreground"}`}
              onClick={() => {
                close();
                item.onSelect();
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
